"""Small adapter contract: figures select points; each DB owns its execution."""
import importlib
import os
from pathlib import Path
import shlex
import subprocess

from common_tools import storage

AE_SCRIPTS = Path(__file__).resolve().parents[1]
DATABASES = ('stellardb', 'splinterdb', 'kvell', 'rocksdb')


def module(name):
    return importlib.import_module(name + '.adapter')


def databases_for(figure):
    return tuple(name for name in DATABASES if figure in module(name).Adapter.figures)


def default_database(figure):
    databases = databases_for(figure)
    return 'all' if len(databases) > 1 else databases[0]


def add_arguments(parser, figure):
    databases = databases_for(figure)
    choices = (*databases, 'all')
    parser.add_argument('--db', choices=choices,
                        help=f'Default: {default_database(figure)}; resume uses the saved session DB.')
    for name in databases:
        module(name).add_arguments(parser.add_argument_group(name + ' options'))


def get_backend(args, saved=None):
    name = args.db or (saved or {}).get('db', 'stellardb')
    if saved and name != saved.get('db', 'stellardb'):
        raise ValueError('--db differs from the saved session.')
    if args.node is None:
        args.node = (saved or {}).get('node', '0')
    backend = module(name).Adapter(args)
    for key, value in (saved or {}).get('backend_options', {}).items():
        if getattr(args, key, None) is None:
            setattr(args, key, value)
    if saved:
        args.repo = args.repo or Path(saved['repo'])
        args.db_root = args.db_root or Path(saved['database'])
    backend.configure()
    if saved and saved.get('backend_options', backend.configuration()) != backend.configuration():
        raise ValueError('DB-specific options differ from the saved session.')
    return backend


class Backend:
    figures = ('fig5_7_8', 'fig9_10', 'fig11')
    option_names = ()
    reset_script = AE_SCRIPTS / 'common_tools/ssd_reset.safe.sh'
    plan_order = 'selected order is preserved.'

    def prepare_plan(self, figure, points, repetitions):
        from common_tools.runner import prepare_plan
        return prepare_plan(points, repetitions or 1)

    def execution_point(self, point, restarting=False):
        return point

    def write_averages(self, path, settings, rows, requested):
        from common_tools.runner import write_averages
        write_averages(path, settings, rows, requested)

    def __init__(self, args):
        self.args = args

    def configure(self):
        a = self.args
        a.repo = Path(a.repo or self.default_repo).expanduser().resolve()
        a.db_root = Path(a.db_root or self.default_database).absolute()

    def check_figure(self, figure):
        if figure not in self.figures:
            raise ValueError(f'{self.name} does not support {figure}.')
        storage.check_database(self.args.db_root, self.fixed_database(figure))

    def fixed_database(self, figure):
        return None

    def compile_point(self, point):
        p = dict(point, benchmark=dict(point['benchmark']))
        b = p['benchmark']
        name = b['workload']
        b.setdefault('requests', 2000000 if name.startswith('E-') else
                     5000000 if name == 'MixGraph' and self.name in ('splinterdb', 'rocksdb') else 100000000)
        return p

    def configuration(self):
        return {key: str(getattr(self.args, key)) for key in self.option_names}

    def source_paths(self):
        return [Path(importlib.import_module(self.__module__).__file__)]

    def input_paths(self, plan):
        return []

    def validate(self, plan):
        for path in self.input_paths(plan):
            if not path.is_file():
                raise ValueError('Required DB input missing: ' + str(path))

    def prepare_session(self, session):
        pass

    def prepare_run(self, point, out, session):
        pass

    def reset_description(self, point):
        return 'Reset: ' + shlex.join(['bash', str(self.reset_script)])

    def reset(self, point, out):
        from common_tools.runner import run_logged, write_json
        argv = ['bash', str(self.reset_script)]
        write_json(out / 'reset-command.json', argv)
        run_logged(argv, out / 'reset.log', self.args.repo)

    def after_step(self, point, out, step, success):
        pass

    def before_step(self, point, step):
        if point['kind'] != 'index_only':
            os.sync()
            Path('/proc/sys/vm/drop_caches').write_text('3\n')

    def memory_group(self, out, point):
        from common_tools.runner import memory_group
        return memory_group(out, point['memory_gib']) if point['memory_gib'] else None

    def release_memory_group(self, group):
        if group:
            group.rmdir()

    def finish_session(self):
        pass

    def native_file(self, point):
        return 'run.log'

    def export_rows(self, out, point, rows):
        from common_tools.runner import write_csv
        labeled = [dict(point['settings'], **row) for row in rows]
        write_csv(out / 'run.csv', rows)
        write_csv(out / 'throughput.csv', labeled)
        write_csv(out / 'latency.csv', labeled)
        return dict(rows[0])

    def numa(self):
        return ['numactl', '-N', self.args.node, '-m', self.args.node]

    def git_revision(self):
        repo = self.args.repo
        if not (repo / '.git').exists() and AE_SCRIPTS in repo.parents:
            repo = AE_SCRIPTS.parent
        if not (repo / '.git').exists():
            return 'unavailable (source archive; see input hashes)\n'
        return subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=repo, text=True)
