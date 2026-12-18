"""Recovery correctness stress test, with a session and independent repetitions."""
import argparse
import csv
from pathlib import Path
import sys
import tempfile

# Support the historical direct entry point as well as the common dispatcher.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common_tools import runner as common

SCRIPT = Path(__file__).stem

def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--keys', type=int, default=10000)
    parser.add_argument('--cycles', type=int, default=50)
    parser.add_argument('--repeat', type=common.positive, default=1)
    parser.add_argument('--seed', type=int, default=1)
    parser.add_argument('--maintenance', choices=['off', 'rebal', 'prune', 'reins', 'all'], default='all')
    parser.add_argument('--repo', type=Path, default=common.TMP_REPO)
    parser.add_argument('--output-dir', type=Path)
    parser.add_argument('--dry-run', action='store_true')
    return parser

def main(argv=None):
    args = build_parser().parse_args(argv)
    name = f'keys-{args.keys}_maintenance-{args.maintenance}'
    out = common.result_path(args.output_dir)
    if args.dry_run:
        session = out or common.TMP_RESULT / (SCRIPT + '_<ID>')
        print(f'Results: {session}\nPoint: {session / name}\nAverage: {session / name / "avg.csv"}')
        for repeat in range(1, args.repeat + 1):
            print('Repetition:', session / name / f'repeat_{repeat}')
        return 0
    common.check_result_target(out)
    sys.path.insert(0, str(args.repo.resolve() / 'test'))
    import run_crash_random

    with common.experiment_lock():
        if out is None:
            common.TMP_RESULT.mkdir(parents=True, exist_ok=True)
            out = Path(tempfile.mkdtemp(prefix=SCRIPT + '_', dir=common.TMP_RESULT))
        else:
            common.check_result_target(out)
            out.mkdir(parents=True)
        point = out / name
        point.mkdir()
        common.result_permissions(out)
        common.result_permissions(point)
        settings = dict(keys=args.keys, maintenance=args.maintenance)
        common.write_json(out / 'config.json', dict(settings, repeat=args.repeat, cycles=args.cycles, seed=args.seed))
        common.write_json(out / 'launcher-command.json', [sys.executable, *sys.argv])
        common.write_csv(out / 'summary.csv', [], [*settings, 'repeat', 'cycle', 'run_directory'])
        rows, completed = [], []
        print(f'Results: {out}', flush=True)
        try:
            for repeat in range(1, args.repeat + 1):
                measurement = point / f'repeat_{repeat}'
                status = None
                try:
                    status = run_crash_random.main([
                        '--out', str(measurement), '--keys', str(args.keys),
                        '--cycles', str(args.cycles), '--seed', str(args.seed),
                        '--maintenance', args.maintenance,
                    ], save_scripts=False)
                finally:
                    if (measurement / 'run.csv').exists():
                        with (measurement / 'run.csv').open() as stream:
                            measured = [dict(row, **settings, repeat=repeat, run_directory=measurement.name)
                                        for row in csv.DictReader(stream)]
                        rows.extend(measured)
                        if status == 0:
                            completed.extend(measured)
                        common.write_csv(out / 'summary.csv', [
                            dict(row, run_directory=str(Path(name) / row['run_directory'])) for row in rows])
                    common.write_averages(point / 'avg.csv', settings, completed, args.repeat, ('cycle',))
                if status:
                    return status
        finally:
            for path in out.rglob('*'):
                common.result_permissions(path)
        print(f'Complete: {out}')
    return 0

if __name__ == '__main__':
    sys.exit(main())
