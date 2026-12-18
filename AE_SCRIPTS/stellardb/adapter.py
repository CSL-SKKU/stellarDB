"""StellarDB command/report contract and maintenance experiments."""
import csv
import math
from pathlib import Path
import re
import shutil

from common_tools import storage
from common_tools.backends import Backend, AE_SCRIPTS

PERF_METRIC = ['throughput_rps', 'latency_avg_ms', 'latency_p99_ms']
MAINTENANCE = ['-R5', '-r0.75', '-p', '0.04', '-M', '500']


def add_arguments(parser):
    pass


def workload(name):
    if name == 'mixgraph':
        return 'dbbench', 'dbbench_prefix_dist', 100000000
    bench = 'ycsb_' + name.lower().replace('-zipf', '_zipfian').replace('-unif', '_uniform').replace('-latest', '_latest')
    return 'ycsb', bench, 2000000 if name.startswith('E-') else 100000000

def command(args, point, out):
    prefix = ['numactl', '-N', args.node, '-m', args.node]
    if point['kind'] == 'index_only':
        s = point['settings']
        letter, distribution = s['workload'].split('-')
        return prefix + [str(args.repo / 'test/test_main'), '100000000', '1', letter,
                         str(s['threads']), distribution]
    return prefix + [str(args.repo / 'main'), '-D', str(args.db_root), '-k', '1024',
                     '-m', '67108864', *point['options'], '--config-report', str(out / 'report.config'),
                     '--report-out', str(out / 'run.csv'), '1', str(point['workers']),
                     str(point['distributors'])]

def native_rows(out, p):
    if p['kind'] == 'index_only':
        match = re.findall(r'^Pre-rebalance Throughput: (\S+) ops/sec$',
                           (out / 'run.log').read_text(), re.MULTILINE)
        if len(match) != 1 or not math.isfinite(float(match[0])) or float(match[0]) <= 0:
            raise RuntimeError('Missing valid pre-rebalance index throughput.')
        return [dict(throughput_rps=match[0])]
    with (out / 'run.csv').open() as stream:
        rows = list(csv.DictReader(stream))
    if not rows or any(k not in rows[0] for k in ['time_s', *p['metrics']]):
        raise RuntimeError('Missing native report rows or metrics.')
    if p['kind'] == 'performance':
        expected = int(p['options'][p['options'].index('-q') + 1])
        seconds, rate = float(rows[0]['time_s']), float(rows[0]['throughput_rps'])
        if (len(rows) != 1 or not math.isfinite(seconds * rate) or seconds <= 0
                or rate <= 0 or abs(seconds * rate - expected) > 2):
            raise RuntimeError('Native report does not account for the requested operation count.')
    return rows

def export_rows(out, p, rows):
    """Preserve native CSVs; derive figure-specific files without editing engine output."""
    from common_tools.runner import write_csv
    if p['kind'] in ('performance', 'index_only'):
        labeled = [dict(p['settings'], **row) for row in rows]
        write_csv(out / 'throughput.csv', labeled, [*p['settings'], 'throughput_rps'])
        if p['kind'] == 'performance':
            write_csv(out / 'latency.csv', labeled, [*p['settings'], *PERF_METRIC[1:]])
        return dict(rows[0])
    if p['kind'] == 'pruning':
        previous = completed = 0.0
        busy_prunes = 0
        processed = []
        for source in rows:
            row = dict(source)
            now = float(row['time_s'])
            if row['phase'] == 'busy':
                completed += (now - previous) * float(row['throughput_rps'])
                total = int(row['entries_total'])
                ratio = int(row['entries_stale']) / total if total else 0.0
                busy_prunes = int(row['pruning_successes'])
                prunes = busy_prunes
            else:
                ratio = float(row['idle_stale_ratio'])
                prunes = busy_prunes + int(row['idle_pruning_successes'])
            row.update(time_s=now, completed_requests=completed, stale_ratio=ratio, pruning_successes=prunes)
            processed.append(row)
            previous = now
        write_csv(out / 'pruning.csv', processed,
                  ['phase', 'time_s', 'completed_requests', 'idle_elapsed_s', 'stale_ratio', 'pruning_successes'])
        return dict(time_s=processed[-1]['time_s'], completed_requests=completed,
                    stale_ratio=processed[-1]['stale_ratio'], pruning_successes=processed[-1]['pruning_successes'])
    write_csv(out / 'throughput.csv', rows, ['time_s', 'throughput_rps', 'max_depth', 'rebalance_attempts'])
    completed = previous = 0.0
    for row in rows:
        now = float(row['time_s'])
        completed += (now-previous) * float(row['throughput_rps'])
        previous = now
    return dict(time_s=previous, throughput_rps=completed/previous,
                max_depth=rows[-1]['max_depth'], rebalance_attempts=rows[-1]['rebalance_attempts'])


class Adapter(Backend):
    name = 'stellardb'
    default_repo = AE_SCRIPTS.parent
    default_database = storage.STELLARDB
    figures = (*Backend.figures, 'fig12', 'fig13', 'fig14', 'fig15', 'fig16')

    def fixed_database(self, figure):
        return storage.INDEX_ONLY if figure == 'fig14' else None

    def compile_point(self, point):
        if point['kind'] == 'index_only':
            return dict(point, options=[])
        p = super().compile_point(point)
        b = p['benchmark']
        api, bench, _ = workload(b['workload'])
        options = ['-a', api, '-b', bench, '-n', b['keys'], '-q', b['requests'],
                   '-P', b['cache_gib'] * 2**30]
        if 'record_bytes' in b:
            options += ['-k', b['record_bytes']]
        if 'segment_mib' in b:
            options += ['-m', b['segment_mib'] * 2**20]
        if p['kind'] == 'timeseries':
            options += (['-R5'] if b['rebalancing'] == 'on' else []) + ['-r1', '-p', '0.3', '-M', 500]
        else:
            options += MAINTENANCE
        if 'idle_seconds' in b:
            options += ['--wait-for-pruning-s', b['idle_seconds']]
        if 'timeseries' in b:
            options += ['--timeseries', b['timeseries']]
        if b.get('splitmix64'):
            options.append('--splitmix64')
        p['options'] = list(map(str, options))
        return p

    def input_paths(self, plan):
        return list(dict.fromkeys(self.args.repo / ('test/test_main' if p['kind'] == 'index_only' else 'main') for p in plan))

    def validate(self, plan):
        import os
        super().validate(plan)
        for path in self.input_paths(plan):
            if not os.access(path, os.X_OK):
                raise ValueError('Binary is not executable: ' + str(path))

    def prepare_run(self, point, out, session):
        (out / 'report.config').write_text('all=false\n' + ''.join(k + '=true\n' for k in point['metrics']))

    def reset_description(self, point):
        if point['kind'] == 'index_only':
            return 'Reset: fresh DB directory only (index-only test_main).'
        return super().reset_description(point)

    def reset(self, point, out):
        if point['kind'] != 'index_only':
            return super().reset(point, out)
        storage.check_mount()
        if self.args.db_root.exists():
            shutil.rmtree(self.args.db_root)
        self.args.db_root.mkdir()
        (out / 'reset.txt').write_text(f'Recreated {self.args.db_root} without formatting the SSD.\n')

    def steps(self, point, out, session):
        return [dict(phase='run', argv=command(self.args, point, out))]

    def native_file(self, point):
        return 'run.log' if point['kind'] == 'index_only' else 'run.csv'

    def read_rows(self, out, point):
        return native_rows(out, point)

    def export_rows(self, out, point, rows):
        return export_rows(out, point, rows)
