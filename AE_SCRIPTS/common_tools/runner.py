"""Shared execution and result management for selectable figure sweeps."""
import argparse
import contextlib
import csv
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import resource
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time

from common_tools import storage
from common_tools.figure_csv import figure_tables

AE_SCRIPTS = next(p for p in Path(__file__).resolve().parents if p.name == 'AE_SCRIPTS')
TMP_REPO = AE_SCRIPTS.parent
TMP_RESULT = AE_SCRIPTS / 'results'
TOOLS = AE_SCRIPTS / 'common_tools'
BENCHMARK_LOCK = Path('/tmp/stellardb-ae.lock')
PERF_METRIC = ['throughput_rps', 'latency_avg_ms', 'latency_p99_ms']
SELECTIONS = ('workloads', 'cache_gib', 'keys_millions', 'record_bytes', 'panels',
              'ratios', 'segment_mib', 'threads', 'rebalancing', 'distributions')


def positive(value):
    value = int(value)
    if value < 1:
        raise argparse.ArgumentTypeError('must be positive')
    return value


class DatabaseParser(argparse.ArgumentParser):
    def parse_known_args(self, args=None, namespace=None):
        from common_tools.backends import databases_for, default_database
        parsed, remaining = super().parse_known_args(args, namespace)
        # Keep omission distinguishable from an explicit --db when resuming.
        if parsed.db is None and not parsed.resume:
            parsed.db = default_database(parsed.figure)
        supported = databases_for(parsed.figure)
        if parsed.db == 'all' and len(supported) == 1:
            parsed.db = supported[0]
        return parsed, remaining


class WorkloadParser(DatabaseParser):
    def parse_known_args(self, args=None, namespace=None):
        from common_tools.backends import DATABASES, default_database, module
        selector = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
        selector.add_argument('--db', default=default_database(self.get_default('figure')))
        selector.add_argument('--legacy', action='store_true')
        selected_db, _ = selector.parse_known_args(args)
        db = 'rocksdb' if selected_db.db == 'all' else selected_db.db
        groups = getattr(module(db), 'WORKLOAD_GROUPS', {}) if selected_db.legacy and db in DATABASES else {}
        choices = list(groups) or self.default_workloads
        self.workload_option.choices = choices
        self.workload_option.help = 'Select workloads; default: ' + ', '.join(choices)
        return super().parse_known_args(args, namespace)


def argument_parser(figure, description, workloads=None):
    parser = (WorkloadParser if workloads is not None else DatabaseParser)(description=description)
    if workloads is not None:
        parser.default_workloads = workloads
        parser.workload_option = parser.add_argument('--workloads', nargs='+')
    from common_tools.backends import add_arguments
    parser.set_defaults(figure=figure)
    add_arguments(parser, figure)
    parser.add_argument('--repo', type=Path, help='DB source directory; default depends on --db.')
    parser.add_argument('--db-root', type=Path, help=f'DB path directly under {storage.MOUNT} (fixed for KVell and Fig14).')
    parser.add_argument('--node', help='NUMA node (default: 0).')
    parser.add_argument('--repeat', type=positive, help='Repetitions per point (default: 1).')
    parser.add_argument('--output-dir', type=Path, help='New session directory; must not already exist.')
    parser.add_argument('--resume', type=Path, help='Resume a saved session; omit selectors and --repeat.')
    parser.add_argument('--dry-run', action='store_true', help='Print commands without creating files or touching the SSD.')
    return parser


def select(parser, flag, choices, value_type=str):
    parser.add_argument(flag, nargs='+', choices=choices, type=value_type,
                        help='Select values in execution order; default: ' + ', '.join(map(str, choices)))


def selected(args, name, choices, default=None):
    values = getattr(args, name, None)
    if values is None:
        values = choices if default is None or args.resume else default
        if not values or any(v not in choices for v in values):
            raise ValueError(f'Select one or more {name.upper()} values from {choices}.')
    if len(values) != len(set(values)):
        raise ValueError('Duplicate selections; use --repeat for repetitions.')
    return values


def selected_workloads(args, choices, default=None):
    from common_tools.backends import module
    if not getattr(args, 'legacy', False):
        return selected(args, 'workloads', choices, default)
    if args.workloads is None and default is not None:
        return selected(args, 'workloads', choices, default)
    if args.db == 'all':
        groups = module('rocksdb').WORKLOAD_GROUPS
        names = selected(args, 'workloads', list(groups))
        return [w for w in choices if any(w in groups[name] for name in names)]
    groups = getattr(module(args.db or 'stellardb'), 'WORKLOAD_GROUPS', {})
    names = selected(args, 'workloads', list(groups) or choices)
    if not groups:
        return names
    return [workload for name in names for workload in groups[name] if workload in choices]


def point(settings, benchmark=None, *, metrics=None, workers=48, distributors=12,
          memory_gib=None, collect_swap=False, kind='performance'):
    return dict(settings=settings, benchmark=benchmark or {},
                metrics=PERF_METRIC if metrics is None else metrics,
                workers=workers, distributors=distributors, memory_gib=memory_gib,
                collect_swap=collect_swap, kind=kind)


def performance_point(settings, workload, *, keys=100000000, cache_gib=8,
                      record_bytes=None, **kwargs):
    benchmark = dict(workload=workload, keys=keys, cache_gib=cache_gib)
    if record_bytes is not None:
        benchmark['record_bytes'] = record_bytes
    return point(settings, benchmark, **kwargs)


def point_name(settings):
    """Readable, deterministic names for the selected figure parameters."""
    s = settings
    if s.get('panel') == 'a':
        return f'a_io-{s["io_workers"]}_distributors-{s["distributors"]}'
    if s.get('panel') == 'b':
        return f'b_segment-{s["segment_mib"]}MiB'
    parts = []
    formats = dict(workload='{}', cache_gib='cache-{}GiB', keys_millions='keys-{}M',
                   record_bytes='record-{}B', threads='threads-{}',
                   rebalancing='rebalancing-{}', distribution='distribution-{}')
    for key, value in s.items():
        parts.append(formats.get(key, key + '-{}').format(value))
    name = '_'.join(parts)
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', name):
        raise ValueError('Invalid point directory name: ' + name)
    return name


def result_path(output=None):
    """An explicit new session path, or None to allocate a unique ID."""
    return output.absolute() if output is not None else None


def check_result_target(path):
    if path is not None and (path.exists() or path.is_symlink()):
        raise ValueError(f'Result directory already exists: {path}. Use --resume or a new --output-dir.')


def prepare_plan(points, repetitions):
    names = [point_name(p['settings']) for p in points]
    if not names or len(set(names)) != len(names):
        raise ValueError('Selected points must have distinct parameter directory names.')
    plan = []
    for p, name in zip(points, names):
        directory = Path(name)
        for repeat in range(1, repetitions + 1):
            run = directory / f'repeat_{repeat}'
            plan.append(dict(p, repeat=repeat, point_directory=str(directory), run_directory=str(run)))
    return names, plan


def new_attempt(session, p, index):
    if 'run_directory' not in p:  # Historical saved plans retain their old paths.
        out = session / f'run_{index:03d}'
        retry = 0
        while out.exists():
            retry += 1
            out = session / f'run_{index:03d}_retry{retry}'
        out.mkdir()
    else:
        base = session / p['run_directory']
        out = base
        if base.exists():
            retry = 1
            out = base / f'retry_{retry}'
            while out.exists():
                retry += 1
                out = base / f'retry_{retry}'
        out.mkdir(parents=True)
        result_permissions(base.parent)
    result_permissions(out)
    return out


def result_permissions(path):
    if os.geteuid() == 0:
        os.chown(path, int(os.environ.get('SUDO_UID', os.getuid())),
                 int(os.environ.get('SUDO_GID', os.getgid())))
    path.chmod(0o755 if path.is_dir() else 0o644)


def write_json(path, value):
    temp = path.with_name(path.name + '.tmp')
    temp.write_text(json.dumps(value, indent=2) + '\n')
    temp.replace(path)
    result_permissions(path)


def write_csv(path, rows, fields=None):
    fields = fields or list(dict.fromkeys(k for row in rows for k in row))
    temp = path.with_name(path.name + '.tmp')
    with temp.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)
    temp.replace(path)
    result_permissions(path)


def write_averages(path, settings, rows, requested, group_by=()):
    """Arithmetic means of completed repetitions, with identifiers kept separate."""
    groups = {}
    for row in rows:
        groups.setdefault(tuple(str(row[k]) for k in group_by), []).append(row)
    averages = []
    excluded = set(settings) | set(group_by) | {
        'repeat', 'run_directory', 'native_sha256', 'prior_exit_status', 'exit_status'}
    for group in groups.values():
        averaged = dict(settings, **{k: group[0][k] for k in group_by},
                        completed_repetitions=len({r['repeat'] for r in group}),
                        requested_repetitions=requested)
        for key in dict.fromkeys(k for row in group for k in row):
            if key in excluded:
                continue
            try:
                values = [float(row[key]) for row in group]
            except (KeyError, TypeError, ValueError):
                continue  # Descriptions, paths and unavailable measurements are not averages.
            if not all(math.isfinite(value) for value in values):
                raise ValueError('Cannot average non-finite metric: ' + key)
            averaged[key] = math.fsum(values) / len(values)
        averages.append(averaged)
    write_csv(path, averages, None if averages else [
        *settings, *group_by, 'completed_repetitions', 'requested_repetitions'])


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def memory_group(out, gib):
    root = Path('/sys/fs/cgroup')
    unified = (root / 'cgroup.controllers').exists()
    if unified:
        (root / 'cgroup.subtree_control').write_text('+memory')
    group = (root if unified else root / 'memory') / ('stellar_' + out.parent.name + '_' + out.name)
    group.mkdir()
    try:
        (group / ('memory.max' if unified else 'memory.limit_in_bytes')).write_text(str(gib * 2**30))
    except BaseException:
        group.rmdir()
        raise
    return group


def swap_counts():
    values = dict(line.split() for line in Path('/proc/vmstat').read_text().splitlines())
    return [int(values['pswpin']), int(values['pswpout'])]


def run_logged(argv, log, cwd, group=None, env=None):
    def join():
        (group / 'cgroup.procs').write_text(str(os.getpid()))
    with log.open('w') as stream:
        result_permissions(log)
        proc = subprocess.Popen(argv, cwd=cwd, stdout=stream, stderr=subprocess.STDOUT,
                                start_new_session=True, preexec_fn=join if group else None, env=env)
        began = time.monotonic()
        try:
            while True:
                try:
                    status = proc.wait(timeout=30)
                    break
                except subprocess.TimeoutExpired:
                    print(f'  {log}: {time.monotonic()-began:.0f}s elapsed', flush=True)
            if status:
                raise RuntimeError(f'Command exited {status}; see {log}')
        finally:
            if proc.poll() is None:
                handlers = {s: signal.signal(s, signal.SIG_IGN) for s in (signal.SIGINT, signal.SIGTERM)}
                try:
                    try:
                        os.killpg(proc.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                    try:
                        proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        os.killpg(proc.pid, signal.SIGKILL)
                        proc.wait()
                finally:
                    for sig, handler in handlers.items():
                        signal.signal(sig, handler)


@contextlib.contextmanager
def experiment_lock():
    with BENCHMARK_LOCK.open('r' if BENCHMARK_LOCK.exists() else 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def load_resume(session, config, figure, backend):
    args = backend.args
    if args.output_dir or args.repeat or any(getattr(args, n, None) is not None for n in SELECTIONS):
        raise ValueError('--resume uses its saved plan; omit output, repeat and selection options.')
    if config['figure'] != figure:
        raise ValueError('Resume directory belongs to a different figure.')
    if (str(args.repo), str(args.db_root), args.node) != (config['repo'], config['database'], config['node']):
        raise ValueError('Resume repo/database/node must match the saved configuration.')
    rows = []
    if (session / 'summary.csv').exists():
        with (session / 'summary.csv').open() as stream:
            rows = list(csv.DictReader(stream))
    if len(rows) > len(config['plan']):
        raise ValueError('Summary exceeds saved plan.')
    for p, row in zip(config['plan'], rows):
        if any(row.get(k) != str(v) for k, v in {**p['settings'], 'repeat': p['repeat']}.items()):
            raise ValueError('Summary is not a completed prefix of the saved plan.')
        run = session / row['run_directory']
        run.resolve().relative_to(session)
        saved = json.loads((run / 'result.json').read_text())
        if any(row.get(k) != str(v) for k, v in saved.items()):
            raise ValueError('Summary differs from the saved point result.')
        if digest(run / backend.native_file(p)) != saved['native_sha256']:
            raise RuntimeError('Native measurement changed since completion.')
        backend.read_rows(run, p)
    return rows


def pending_points(backend, plan, completed):
    for index in range(completed, len(plan)):
        restarting = bool(backend.args.resume) and index == completed
        yield index + 1, backend.execution_point(plan[index], restarting=restarting)


def preview_plan(backend, figure, target, plan, completed):
    print(f'{figure}: {len(plan)-completed} measurements remaining; {backend.plan_order}')
    print(f'Results: {target}\nSummary: {target / "summary.csv"}')
    if backend.args.output_dir and (target.exists() or target.is_symlink()):
        print('Existing sessions are not overwritten; use --resume or a new output path.')
    for index, p in pending_points(backend, plan, completed):
        print(f'{index}: {p["settings"]}, repetition {p["repeat"]}; memory limit={p["memory_gib"]} GiB')
        print(backend.reset_description(p))
        out = target / p.get('run_directory', f'run_{index:03d}')
        for step in backend.steps(p, out, target):
            env = ' '.join(k + '=' + shlex.quote(v) for k, v in step.get('env', {}).items())
            print((env + ' ' if env else '') + shlex.join(step['argv']))


def validate_run(backend, figure, plan, target):
    if os.geteuid() != 0:
        raise PermissionError('Run with sudo; --dry-run previews without executing.')
    backend.validate(plan)
    inputs = backend.input_paths(plan)
    storage.check_inputs([AE_SCRIPTS, backend.args.repo, target, *inputs])
    for name in ('numactl', 'bash', 'python3', 'git', 'flock', 'findmnt'):
        if not shutil.which(name):
            raise ValueError('Required command missing: ' + name)
    files = [*inputs, Path(__file__), AE_SCRIPTS / (figure + '.py'), TOOLS / 'backends.py', TOOLS / 'figure_csv.py',
             Path(storage.__file__), *backend.source_paths(), backend.reset_script]
    return {str(path): digest(path) for path in dict.fromkeys(files)}


def new_session(target, figure, explicit):
    if explicit:
        check_result_target(target)
        target.mkdir(parents=True)
        session = target
    else:
        target.mkdir(parents=True, exist_ok=True)
        session = Path(tempfile.mkdtemp(prefix=figure + '_', dir=target))
    result_permissions(session)
    return session


def prepare_session(backend, figure, plan, target, config, hashes):
    args = backend.args
    if config and hashes != config['sha256']:
        raise ValueError('Binary, launcher or reset files changed since the saved run.')
    os.umask(0o022)
    hard = resource.getrlimit(resource.RLIMIT_NOFILE)[1]
    soft = 500000 if hard == resource.RLIM_INFINITY else min(500000, hard)
    resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))
    if config:
        session = target
    else:
        session = new_session(target, figure, args.output_dir)
        write_json(session / 'config.json', dict(
            figure=figure, db=backend.name, repo=str(args.repo), database=str(args.db_root),
            node=args.node, plan=plan, sha256=hashes, backend_options=backend.configuration()))
        write_csv(session / 'summary.csv', [], [*plan[0]['settings'], 'repeat', 'run_directory'])
    backend.prepare_session(session)
    prefix = 'resume-' if config else ''
    revision = session / (prefix + 'git-revision.txt')
    revision.write_text(backend.git_revision())
    result_permissions(revision)
    write_json(session / (prefix + 'launcher-command.json'), [sys.executable, *sys.argv])
    print(f'Results: {session}', flush=True)
    return session


def run_step(backend, point, out, step, group):
    env = dict(os.environ, **step.get('env', {}))
    for key in step.get('unset_env', []):
        env.pop(key, None)
    success = False
    try:
        run_logged(step['argv'], out / (step['phase'] + '.log'), backend.args.repo, group, env)
        success = True
    finally:
        backend.after_step(point, out, step, success)


def run_benchmark(backend, point, out, session):
    steps = backend.steps(point, out, session)
    write_json(out / 'commands.json', steps)
    backend.reset(point, out)
    group = backend.memory_group(out, point)
    try:
        backend.prepare_run(point, out, session)
        measured = [i for i, step in enumerate(steps) if step.get('collect_swap')]
        first, last = (measured[0], measured[-1]) if measured else (0, len(steps) - 1)
        for i, step in enumerate(steps):
            backend.before_step(point, step)
            if point['collect_swap'] and i == first:
                before = swap_counts()
            run_step(backend, point, out, step, group)
            if point['collect_swap'] and i == last:
                after = swap_counts()
    finally:
        backend.release_memory_group(group)
    if point['collect_swap']:
        return dict(swap_in_pages=after[0]-before[0], swap_out_pages=after[1]-before[1])
    return {}


def save_result(backend, point, out, session, swap, rows, plan):
    settings = point['settings']
    native = backend.read_rows(out, point)
    native_file = out / backend.native_file(point)
    result_permissions(native_file)
    result = dict(settings, repeat=point['repeat'], run_directory=str(out.relative_to(session)),
                  **backend.export_rows(out, point, native))
    result['native_sha256'] = digest(native_file)
    if swap:
        result.update(swap)
        write_csv(out / 'swap.csv', [{**settings, **swap}])
    write_json(out / 'result.json', result)
    rows.append(result)
    write_csv(session / 'summary.csv', rows)
    point_dir = session / point.get('point_directory', '.')
    repeats = []
    for row in rows:
        if all(str(row.get(k)) == str(v) for k, v in settings.items()):
            relative = (session / row['run_directory']).relative_to(point_dir)
            repeats.append(dict(row, run_directory=str(relative)))
    requested = sum(p['settings'] == settings for p in plan)
    backend.write_averages(point_dir / 'avg.csv', settings, repeats, requested)


def run_plan(backend, session, plan, rows):
    def interrupted(sig, frame):
        raise KeyboardInterrupt(f'Signal {sig}')

    handlers = {s: signal.signal(s, interrupted) for s in (signal.SIGINT, signal.SIGTERM)}
    try:
        for index, point in pending_points(backend, plan, len(rows)):
            print(f'[{index}/{len(plan)}] {point["settings"]}, repetition {point["repeat"]}', flush=True)
            out = new_attempt(session, point, index)
            if point != plan[index - 1]:
                write_json(out / 'execution-point.json', point)
            swap = run_benchmark(backend, point, out, session)
            save_result(backend, point, out, session, swap, rows, plan)
            print(f'  Complete: {out}', flush=True)
    finally:
        for sig, handler in handlers.items():
            signal.signal(sig, handler)
        backend.finish_session()


def plan_database(args, figure, points, config):
    from common_tools.backends import get_backend
    backend = get_backend(args, config)
    backend.check_figure(figure)
    if config:
        return backend, config['plan'], load_resume(args.resume, config, figure, backend)
    compiled = [backend.compile_point(p) for p in points]
    _, plan = backend.prepare_plan(figure, compiled, args.repeat)
    return backend, plan, []


def execute(args, points, *, repeat=None):
    from common_tools.backends import databases_for
    figure = args.figure
    supported = databases_for(figure)
    if not args.resume and args.repeat is None and repeat is not None:
        args.repeat = positive(repeat)
    with contextlib.nullcontext() if args.dry_run else experiment_lock():
        session = args.resume.resolve() if args.resume else None
        manifest = json.loads((session / 'config.json').read_text()) if session else {}
        db = args.db or manifest.get('db', 'stellardb')
        if session and (manifest['figure'] != figure or manifest.get('db', 'stellardb') != db):
            raise ValueError('Resume directory belongs to a different figure or database.')
        multi = db == 'all'
        if multi and (args.repo or args.db_root):
            raise ValueError('--repo and --db-root apply to single-database runs only.')
        nested = not session or multi or 'databases' in manifest
        target = session or result_path(args.output_dir) or TMP_RESULT
        preview = target if session or args.output_dir else target / (figure + '_<ID>')
        databases = manifest.get('databases', supported if multi else [db])
        for name in databases:
            if name not in supported:
                raise ValueError(f'{name} does not support {figure}.')
        jobs = []
        for name in databases:
            child = argparse.Namespace(**vars(args))
            child.db = name
            child.resume = session / name if session and nested else session
            config = manifest or None
            if nested and child.resume:
                config = json.loads((child.resume / 'config.json').read_text())
            backend, plan, rows = plan_database(child, figure, points, config)
            if args.dry_run:
                print(f'[{name}]')
                preview_plan(backend, figure, preview / name if nested else preview, plan, len(rows))
            else:
                hashes = validate_run(backend, figure, plan, target) if len(rows) < len(plan) else None
                jobs.append((backend, plan, rows, config, hashes))
        if args.dry_run:
            print(f'CSV: {preview}')
            return session

        if not session:
            session = new_session(target, figure, args.output_dir)
        pending = []
        for backend, plan, rows, config, hashes in jobs:
            if hashes is None:
                continue
            if nested and not config:
                backend.args.output_dir = session / backend.name
            destination = session / backend.name if nested else target
            folder = prepare_session(backend, figure, plan, destination, config, hashes)
            pending.append((backend, folder, plan, rows))
            if not nested:
                session = folder
        if not args.resume:
            write_json(session / 'config.json', dict(figure=figure, db=db,
                       databases=[job[0].name for job in jobs]))
        for backend, folder, plan, rows in pending:
            print(f'[{backend.name}]', flush=True)
            run_plan(backend, folder, plan, rows)
        for table, rows in figure_tables(session):
            write_csv(session / f'{table}.csv', rows)
        print(f'Complete: {session}', flush=True)
        return session
