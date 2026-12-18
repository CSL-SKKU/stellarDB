import os
from pathlib import Path
import re

from common_tools import storage
from common_tools.backends import Backend, AE_SCRIPTS


def add_arguments(parser):
    parser.add_argument('--binaries', type=Path, help='KVell Fig5/7/8 and Fig9/10 binaries directory.')
    parser.add_argument('--dataset-binaries', type=Path, help='KVell Fig11 binaries directory (compiled key counts).')


def parse_metrics(text, workload, requests):
    if workload == 'mixgraph':
        label = 'DB_BENCH - Prefix Dist'
    else:
        distribution = 'Zipf' if workload.endswith('-zipf') else '(?:Uniform|Unif)'
        label = f'YCSB {workload[0]} - {distribution}'
    matches = re.findall(r'\(run_workload,\d+\)\s*\[\s*(\d+)ms\]\s*' + label +
                         r' - (\d+) requests \(([\d.]+) req/s\)', text)
    if len(matches) != 1:
        raise ValueError('Expected exactly one throughput result for ' + workload)
    milliseconds, count, throughput = matches[0]
    if int(count) != requests:
        raise ValueError('Unexpected request count: ' + count)
    averages = re.findall(r'^#\s*AVG - (\d+) us\s*$', text, re.MULTILINE)
    percentiles = re.findall(r'^#\s*99p - (\d+) us\s*$', text, re.MULTILINE)
    if len(averages) != 1 or len(percentiles) != 1:
        raise ValueError('Expected exactly one latency mean and p99')
    return dict(throughput_rps=float(throughput), time_s=int(milliseconds) / 1000,
                latency_avg_ms=int(averages[0]) / 1000, latency_p99_ms=int(percentiles[0]) / 1000)


class Adapter(Backend):
    name = 'kvell'
    default_repo = Path(__file__).resolve().parent
    deps = default_repo / 'deps'
    default_database = storage.KVELL
    reset_script = AE_SCRIPTS / 'common_tools/ssd_reset_priority.sh'
    option_names = ('binaries', 'dataset_binaries')

    def fixed_database(self, figure):
        return self.default_database

    def configure(self):
        super().configure()
        a = self.args
        datasets = self.deps / 'fig11' if a.repo == self.default_repo else a.repo / 'bin/2.3'
        a.binaries = Path(a.binaries or self.deps / 'fig5_10').expanduser().resolve()
        a.dataset_binaries = Path(a.dataset_binaries or datasets).expanduser().resolve()

    def compile_point(self, point):
        p = super().compile_point(point)
        if p['benchmark'].get('record_bytes') is not None:
            raise ValueError('KVell record size is compiled into its binaries; Fig12 has no verified binary mapping.')
        return p

    def binary(self, point):
        b = point['benchmark']
        workload = b['workload']
        if workload == 'mixgraph':
            suffix = 'DBBENCH_12L'
        else:
            letter, distribution = workload.split('-')
            suffix = f'{letter}_{distribution.capitalize()}'
            if letter == 'E':
                suffix += '_12L'
        directory = self.args.dataset_binaries if 'keys_millions' in point['settings'] else self.args.binaries
        return directory / f'{b["cache_gib"]}G_{b["keys"] // 1000000}M_{suffix}'

    def input_paths(self, plan):
        return list(dict.fromkeys(self.binary(p) for p in plan))

    def validate(self, plan):
        super().validate(plan)
        for binary in self.input_paths(plan):
            if not os.access(binary, os.X_OK):
                raise ValueError('KVell binary is not executable: ' + str(binary))

    def prepare_run(self, point, out, session):
        self.args.db_root.mkdir(exist_ok=True)

    def steps(self, point, out, session):
        name = point['benchmark']['workload']
        workers = 48 if name.startswith('E-') or name == 'mixgraph' else 60
        return [dict(phase='run', argv=self.numa() + [str(self.binary(point)), '1', str(workers)])]

    def read_rows(self, out, point):
        b = point['benchmark']
        return [parse_metrics((out / 'run.log').read_text(), b['workload'], b['requests'])]
