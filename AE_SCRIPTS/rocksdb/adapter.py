from collections import Counter
import statistics
import time
import math
from pathlib import Path
import re
import shlex
import shutil

from common_tools import storage
from common_tools.backends import Backend
from . import ycsb


WORKLOAD_GROUPS = {
    'YCSB': [letter + '-' + dist for dist in ('zipf', 'unif') for letter in 'CABE'],
    'MixGraph': ['mixgraph'],
}


def add_arguments(parser):
    parser.add_argument('--rocksdb-archive', type=Path, help='Prebuilt YCSB RocksDB binding tar archive.')
    parser.add_argument('--java', help='Java executable (default: java).')


def parse_metrics(path, requests, require_histogram=True):
    values = {}
    for line in path.read_text(errors='replace').splitlines():
        match = re.match(r'\[([^]]+)\],\s*([^,]+),\s*([-+0-9.eE]+)\s*$', line)
        if match:
            values[match[1], match[2]] = float(match[3])
    ops = [op for op in ('READ', 'UPDATE', 'INSERT', 'SCAN', 'DELETE') if values.get((op, 'Operations'), 0) > 0]
    count = sum(values[op, 'Operations'] for op in ops)
    if count != requests:
        raise ValueError('YCSB completed operation count differs from the plan; inspect ' + str(path))
    for (operation, metric), value in values.items():
        if metric.startswith('Return=') and metric != 'Return=OK' and value:
            raise ValueError(f'YCSB reported failed operations: {operation} {metric} {value}')
    histogram = Counter()
    for (op, key), value in values.items():
        if op in ops and key.isdecimal():
            histogram[int(key)] += int(value)
    if histogram and sum(histogram.values()) != count:
        raise ValueError('Incomplete request histogram in ' + str(path))
    if not histogram and require_histogram:
        raise ValueError('Missing complete request histogram; enable measurement.histogram.verbose=true')
    rank = (99 * int(count) + 99) // 100
    cumulative = 0
    p99 = ''
    for latency, frequency in sorted(histogram.items()):
        cumulative += frequency
        if cumulative >= rank:
            p99 = latency / 1000
            break
    result = dict(throughput_rps=values['OVERALL', 'Throughput(ops/sec)'],
                  time_s=values['OVERALL', 'RunTime(ms)'] / 1000,
                  latency_avg_ms=sum(values[op, 'AverageLatency(us)'] * values[op, 'Operations'] for op in ops) / count / 1000,
                  latency_p99_ms=p99)
    if any(not math.isfinite(v) or v < 0 for v in result.values() if v != '') or result['throughput_rps'] <= 0:
        raise ValueError('Invalid YCSB measurement in ' + str(path))
    result['latency_method'] = ('paper_operation_weighted_mean_and_pooled_histogram_p99' if histogram else
                                'operation_weighted_mean; pooled_p99_unavailable_without_histogram')
    return result


class Adapter(Backend):
    name = 'rocksdb'
    default_repo = Path(__file__).resolve().parent
    default_database = storage.ROCKSDB
    reset_script = Path(__file__).with_name('reset.sh')
    plan_order = 'paper workload order; DB shared within each cache/repetition.'
    deps = default_repo / 'deps'
    mixgraph_library = deps / 'libMixGraph.so'
    option_names = ('rocksdb_archive', 'java')

    def configure(self):
        super().configure()
        a = self.args
        a.rocksdb_archive = Path(a.rocksdb_archive or self.deps / 'ycsb-rocksdb-binding-0.18.0-SNAPSHOT.tar.gz').expanduser().resolve()
        a.java = a.java or 'java'
        self.jars = ycsb.jar_directory(a.rocksdb_archive)

    def compile_point(self, point):
        p = super().compile_point(point)
        if 'record_bytes' in p['benchmark']:
            raise ValueError('RocksDB/YCSB uses ten 100-byte fields plus serialization; Fig12 has no verified mapping to raw record bytes.')
        return p

    def prepare_plan(self, figure, points, repetitions):
        from common_tools.runner import prepare_plan
        repetitions = repetitions or 1
        if figure == 'fig11':
            allowed = ['C-zipf', 'A-zipf']
            if any(p['benchmark']['workload'] not in allowed for p in points):
                raise ValueError('RocksDB Fig11 supports A-zipf and C-zipf.')
            names, plan = prepare_plan(points, repetitions)
            sizes = list(dict.fromkeys(p['benchmark']['keys'] for p in points))
            plan.sort(key=lambda p: (p['repeat'], sizes.index(p['benchmark']['keys']),
                                     allowed.index(p['benchmark']['workload'])))
            for p in plan:
                p.update(paper_figure=figure,
                         paper_new_database=True, paper_predecessors=[])
            self.plan_order = 'Fresh DB and load per dataset/workload/repetition; fixed 8 GiB cache.'
            return names, plan
        names, _ = prepare_plan(points, 1)
        if figure == 'fig9_10':
            sequences = [['C-zipf', 'A-zipf', 'B-zipf', 'E-zipf', 'mixgraph']]
        else:
            sequences = [[letter + '-' + dist for dist in ('zipf', 'unif') for letter in 'CABE'], ['mixgraph']]
        caches = list(dict.fromkeys(p['benchmark']['cache_gib'] for p in points))
        plan = []
        for sequence in sequences:
            for repeat in range(1, repetitions + 1):
                for cache in caches:
                    selected = {p['benchmark']['workload']: p for p in points
                                if p['benchmark']['cache_gib'] == cache and p['benchmark']['workload'] in sequence}
                    previous = -1
                    for position, workload in enumerate(sequence):
                        if workload not in selected:
                            continue
                        _, single = prepare_plan([selected[workload]], repeat)
                        p = single[-1]
                        p.update(paper_sequence=sequence, paper_position=position,
                                 paper_new_database=previous == -1,
                                 paper_predecessors=sequence[previous + 1:position], paper_figure=figure)
                        plan.append(p)
                        previous = position
        return names, plan

    def execution_point(self, point, restarting=False):
        if restarting and not point.get('paper_new_database', True):
            return dict(point, paper_new_database=True,
                        paper_predecessors=point['paper_sequence'][:point['paper_position']],
                        paper_resume_replay=True)
        return point

    def cache_bytes(self, point):
        label = point['benchmark']['cache_gib']
        return {32: 30, 64: 60}.get(label, label) * 2**30

    def source_paths(self):
        return super().source_paths() + [Path(ycsb.__file__)]

    def input_paths(self, plan):
        return [self.args.rocksdb_archive, self.mixgraph_library]

    def validate(self, plan):
        super().validate(plan)
        if not shutil.which(self.args.java):
            raise ValueError('Java executable missing: ' + self.args.java)

    def prepare_session(self, session):
        ycsb.prepare_jars(self.args.rocksdb_archive, self.jars)

    def reset_command(self, point):
        return ['bash', str(self.reset_script)] + (['--nodiscard'] if point.get('paper_figure') == 'fig11' else [])

    def reset_description(self, point):
        if not point.get('paper_new_database', True):
            return 'Reset: none; continue the paper workload sequence on the same DB.'
        return 'Reset: ' + shlex.join(self.reset_command(point))

    def reset(self, point, out):
        if not point.get('paper_new_database', True):
            return
        from common_tools.runner import run_logged, write_json
        argv = self.reset_command(point)
        write_json(out / 'reset-command.json', argv)
        return run_logged(argv, out / 'reset.log', self.args.repo)

    def native_command(self, histogram=True):
        base = self.numa() + [self.args.java, '-Djava.library.path=' + str(self.mixgraph_library.parent),
                       '-cp', str(self.jars / '*'),
                       'site.ycsb.Client', '-db', 'site.ycsb.db.rocksdb.RocksDBClient', '-s',
                       '-p', 'rocksdb.dir=' + str(self.args.db_root),
                       '-p', 'threadcount=60']
        if histogram:
            base += ['-p', 'measurement.histogram.verbose=true']
        return base

    def fig11_steps(self, point, out, session):
        stages = [('load', '-load'), ('run', '-t')]
        return [dict(phase=phase, workload=point['benchmark']['workload'],
                     argv=self.native_command(histogram=False) +
                          ['-P', str(out / (phase + '.properties')), flag],
                     env=dict(CAPACITY=str(self.cache_bytes(point))), unset_env=['ROCKSDB_DIRECT'],
                     pause_seconds=5 if phase == 'load' else 0,
                     cache_policy='drop_caches=3; wait 5s before load only; no added sync',
                     collect_swap=phase == 'run')
                for phase, flag in stages]

    def steps(self, point, out, session):
        if point.get('paper_figure') == 'fig11':
            return self.fig11_steps(point, out, session)
        b = point['benchmark']
        base = self.native_command()
        env = {'CAPACITY': str(self.cache_bytes(point))}
        stages = []
        if point.get('paper_new_database', True):
            stages.append(('load', 'mixgraph', '-load'))
        stages += [(f'prepare_{i}_{name}', name, '-t')
                   for i, name in enumerate(point.get('paper_predecessors', []))]
        stages.append(('run', b['workload'], '-t'))
        return [dict(phase=phase, workload=name,
                     argv=base + ['-P', str(out / (phase + '.properties')), flag], env=env,
                     cache_policy='drop_caches=3 then sleep 5; no added sync',
                     unset_env=['ROCKSDB_DIRECT'])
                for phase, name, flag in stages]

    def prepare_run(self, point, out, session):
        b = point['benchmark']
        steps = self.steps(point, out, session)
        for step in steps:
            name = step['workload']
            requests = 5000000 if name == 'mixgraph' else 2000000 if name.startswith('E-') else 100000000
            (out / (step['phase'] + '.properties')).write_text(ycsb.properties(
                dict(workload=name, items=b['keys'], requests=requests)))

    def before_step(self, point, step):
        Path('/proc/sys/vm/drop_caches').write_text('3\n')
        if step.get('pause_seconds', 5):
            time.sleep(step.get('pause_seconds', 5))

    def memory_group(self, out, point):
        if not hasattr(self, '_group'):
            self._group = super().memory_group(out, point)
        return self._group

    def release_memory_group(self, group):
        pass

    def finish_session(self):
        super().release_memory_group(getattr(self, '_group', None))

    def write_averages(self, path, settings, rows, requested):
        from common_tools.runner import write_csv
        if 'keys_millions' in settings:
            first = next(r for r in rows if int(r['repeat']) == 1)
            paper = {k: v for k, v in first.items() if k not in ('native_sha256', 'run_directory')}
            paper.update(aggregation='Fig11 paper comparison: repetition 1',
                         completed_repetitions=len(rows), requested_repetitions=requested)
            write_csv(path, [paper])
            return
        paper = dict(settings, completed_repetitions=len(rows), requested_repetitions=requested,
                     throughput_rps=statistics.mean(float(r['throughput_rps']) for r in rows),
                     latency_avg_ms=statistics.median(float(r['latency_avg_ms']) for r in rows),
                     latency_p99_ms=statistics.median(float(r['latency_p99_ms']) for r in rows),
                     aggregation='paper: throughput mean; latency medians')
        write_csv(path, [paper])

    def read_rows(self, out, point):
        return [dict(parse_metrics(out / 'run.log', point['benchmark']['requests'],
                                   require_histogram=point.get('paper_figure') != 'fig11'),
                     cache_bytes=self.cache_bytes(point))]
