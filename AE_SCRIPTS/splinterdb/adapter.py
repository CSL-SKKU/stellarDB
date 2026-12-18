import hashlib
import math
import os
from pathlib import Path
import resource

from common_tools import storage
from common_tools.backends import Backend, AE_SCRIPTS


def add_arguments(parser):
    parser.add_argument('--binary', type=Path, help='SplinterDB driver_test executable.')
    parser.add_argument('--traces', type=Path, help='SplinterDB trace directory with .lc counts.')


def trace_name(workload):
    if workload == 'mixgraph':
        return 'my_mixgraph_small'
    letter, distribution = workload.split('-')
    return 'my_ycsb_' + distribution + '_' + letter.lower()


def metrics(path, count):
    values = {}
    for line in path.read_text().splitlines():
        key, value = line.split(':', 1)
        values[key.strip()] = float(value.strip())
    if values['total_operations'] != count:
        raise ValueError('Unexpected operation count in ' + str(path))
    rate = values['mean_overall_throughput']
    seconds = values['wall_clock_time'] / 1e9
    if not math.isfinite(rate) or rate <= 0 or not math.isfinite(seconds) or seconds <= 0:
        raise ValueError('Invalid throughput/duration in ' + str(path))
    return rate, seconds


class Adapter(Backend):
    name = 'splinterdb'
    figures = ('fig5_7_8',)
    deps = Path(__file__).resolve().parent / 'deps'
    default_repo = deps
    default_database = storage.SPLINTERDB
    reset_script = AE_SCRIPTS / 'common_tools/ssd_reset_priority.sh'
    option_names = ('binary', 'traces')

    def configure(self):
        super().configure()
        a = self.args
        a.binary = Path(a.binary or self.deps / 'driver_test').expanduser().resolve()
        a.traces = Path(a.traces or self.deps / 'traces').expanduser().resolve()
        self.library = a.repo / 'build/release/lib/libsplinterdb.so'

    def input_paths(self, plan):
        return [self.args.binary, self.library]

    def trace_info(self, plan):
        counts = {'my_ycsb_load': 100000000}
        counts.update({trace_name(p['benchmark']['workload']): p['benchmark']['requests'] for p in plan})
        info = {}
        for name, expected in counts.items():
            path = self.args.traces / name
            storage.check_inputs([path, Path(str(path) + '.lc')])
            if not path.is_file() or path.stat().st_size == 0:
                raise ValueError('Missing or empty SplinterDB trace: ' + str(path))
            if int(Path(str(path) + '.lc').read_text()) != expected:
                raise ValueError('SplinterDB trace .lc count differs from the selected workload: ' + str(path))
            stat = path.stat()
            with path.open('rb') as stream:
                sample = hashlib.sha256(stream.read(65536)).hexdigest()
            info[name] = dict(path=str(path), operations=expected, bytes=stat.st_size,
                              mtime_ns=stat.st_mtime_ns, first_64KiB_sha256=sample)
        return info

    def validate(self, plan):
        super().validate(plan)
        if not os.access(self.args.binary, os.X_OK):
            raise ValueError('SplinterDB driver is not executable: ' + str(self.args.binary))
        self.traces = self.trace_info(plan)
        _, hard = resource.getrlimit(resource.RLIMIT_MEMLOCK)
        limit = hard if hard == resource.RLIM_INFINITY else max(hard, 5 * 2**30)
        resource.setrlimit(resource.RLIMIT_MEMLOCK, (limit, limit))

    def prepare_session(self, session):
        from common_tools.runner import write_json
        path = session / 'traces.json'
        if path.exists():
            import json
            if json.loads(path.read_text()) != self.traces:
                raise ValueError('SplinterDB traces changed since the saved run.')
        else:
            write_json(path, self.traces)

    def steps(self, point, out, session):
        b = point['benchmark']
        steps = []
        for phase in ('load', 'run'):
            count = b['keys'] if phase == 'load' else b['requests']
            trace = 'my_ycsb_load' if phase == 'load' else trace_name(b['workload'])
            argv = self.numa() + [str(self.args.binary), 'ycsb_test', str(out / phase),
                                 str(self.args.traces / trace), '60', str(count), str(b['cache_gib'] * 1024)]
            if phase == 'run':
                argv.append('-e')
            argv += ['--db-location', str(self.args.db_root), '--stats', '--set-O_DIRECT',
                     '--db-capacity-gib', '200', '--filter-remainder-size', '4',
                     '--key-size', '8', '--data-size', '1016']
            steps.append(dict(phase=phase, argv=argv))
        return steps

    def after_step(self, point, out, step, success):
        if success:
            count = 100000000 if step['phase'] == 'load' else point['benchmark']['requests']
            metrics(out / (step['phase'] + '.statistics'), count)

    def native_file(self, point):
        return 'run.statistics'

    def read_rows(self, out, point):
        rate, seconds = metrics(out / 'run.statistics', point['benchmark']['requests'])
        return [dict(throughput_rps=rate, time_s=seconds, latency_avg_ms='', latency_p99_ms='',
                     latency_method='not summarized; raw driver statistics preserved')]
