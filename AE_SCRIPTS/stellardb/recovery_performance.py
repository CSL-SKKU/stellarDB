"""Recovery timing for one key count or a selected sweep; no SSD formatting."""
import argparse
import csv
import os
from pathlib import Path
import shutil
import sys
import tempfile

# Support the historical direct entry point as well as the common dispatcher.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common_tools import runner as common, storage
from stellardb.recovery_common import Campaign, RECOVERY_FIELDS

SCRIPT = Path(__file__).stem


def point_name(count):
    return f'keys-{count // 1000000}M' if count % 1000000 == 0 else f'keys-{count}'


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    sizes = parser.add_mutually_exclusive_group()
    sizes.add_argument('--keys', type=common.positive, help='Select one dataset, in keys.')
    sizes.add_argument('--keys-millions', nargs='+', type=common.positive,
                       help='Sweep in supplied order (default: 20 60 100).')
    parser.add_argument('--out', '--output-dir', dest='out', type=Path, help='New session directory; must not already exist.')
    parser.add_argument('--database', type=Path, help='New parent directory for the retained point/repetition databases.')
    parser.add_argument('--db-root', type=Path, default=storage.STELLARDB)
    parser.add_argument('--repo', type=Path, default=common.TMP_REPO)
    parser.add_argument('--cycles', type=common.positive, default=3)
    parser.add_argument('--repeat', type=common.positive, default=1,
                        help='Independent campaigns per key count; each contains --cycles crashes.')
    parser.add_argument('--requests', type=common.positive, default=100000000)
    parser.add_argument('--workers', type=common.positive, default=48)
    parser.add_argument('--distributors', type=common.positive, default=12)
    parser.add_argument('--page-cache-size', type=common.positive, default=8 * 1024**3)
    cache = parser.add_mutually_exclusive_group()
    cache.add_argument('--drop-caches', dest='drop_caches', action='store_true')
    cache.add_argument('--keep-caches', dest='drop_caches', action='store_false')
    parser.set_defaults(drop_caches=None)
    parser.add_argument('--min-kill-seconds', type=float, default=10)
    parser.add_argument('--max-kill-seconds', type=float, default=30)
    parser.add_argument('--timeout', type=float, default=14400)
    parser.add_argument('--seed', type=int, default=1)
    parser.add_argument('--dry-run', action='store_true')
    return parser


def plan(args):
    counts = [args.keys] if args.keys is not None else [n * 1000000 for n in (args.keys_millions or [20, 60, 100])]
    if len(counts) != len(set(counts)):
        raise ValueError('Do not repeat key counts; use --cycles for crash repetitions.')
    return counts


def run_one(args, record_rows):
    args.out.mkdir(parents=True)
    args.database.mkdir()
    common.result_permissions(args.out)
    print(f'Results: {args.out}\nDatabase: {args.database}', flush=True)
    settings = dict(keys=args.keys, keys_millions=args.keys / 1000000)
    completed = []
    try:
        for repeat in range(1, args.repeat + 1):
            child = argparse.Namespace(**vars(args))
            child.out = args.out / f'repeat_{repeat}'
            child.database = args.database / f'repeat_{repeat}'
            campaign = Campaign(child)
            status = None
            try:
                status = campaign.run()
            finally:
                if (child.out / 'run.csv').exists():
                    with (child.out / 'run.csv').open() as stream:
                        measured = [dict(row, **settings, repeat=repeat, run_directory=child.out.name)
                                    for row in csv.DictReader(stream)]
                    if status == 0:
                        completed.extend(measured)
                    record_rows(measured)
                common.write_averages(args.out / 'avg.csv', settings, completed, args.repeat, ('cycle',))
            if status:
                return status
        return 0
    finally:
        for path in args.out.rglob('*'):
            common.result_permissions(path)


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    args.repo = args.repo.resolve()
    args.db_root = args.db_root.absolute()
    args.binary = args.repo / 'main'
    counts = plan(args)
    if args.drop_caches is None:
        args.drop_caches = args.keys is None  # Preserve the previous selector-dependent cache policy.
    args.out = common.result_path(args.out)
    if not 0 < args.min_kill_seconds <= args.max_kill_seconds < args.timeout:
        parser.error('require 0 < min-kill-seconds <= max-kill-seconds < timeout')
    if args.dry_run:
        print('Official main; fresh retained DB per key count; no format or DB deletion.')
        print(f'Keys: {counts}; repetitions: {args.repeat}; cycles per repetition: {args.cycles}; drop caches: {args.drop_caches}')
        out = args.out or common.TMP_RESULT / (SCRIPT + '_<ID>')
        print(f'Results: {out}\nSummary: {out / "summary.csv"}')
        for count in counts:
            point = out / point_name(count)
            print('Point:', point, 'Average:', point / 'avg.csv')
            for repeat in range(1, args.repeat + 1):
                print('  Repetition:', point / f'repeat_{repeat}')
        return 0
    if args.drop_caches and not os.access('/proc/sys/vm/drop_caches', os.W_OK):
        parser.error('--drop-caches requires permission to write /proc/sys/vm/drop_caches')
    if not args.binary.is_file() or not os.access(args.binary, os.X_OK):
        parser.error('official main is missing or not executable')
    common.check_result_target(args.out)
    if args.database is not None and (args.database.exists() or args.database.is_symlink()):
        parser.error('the retained database path must be new')
    with common.experiment_lock():
        return run_selected(args, counts)


def run_selected(args, counts):
    root = (args.database or args.db_root).absolute()
    if root == storage.MOUNT or storage.MOUNT in root.parents:
        storage.check_mount()
    if args.out is None:
        common.TMP_RESULT.mkdir(parents=True, exist_ok=True)
        out = Path(tempfile.mkdtemp(prefix=SCRIPT + '_', dir=common.TMP_RESULT))
    else:
        out = args.out.absolute()
        common.check_result_target(out)
        out.mkdir(parents=True)
    database = root if args.database else root / out.name
    database.mkdir(parents=True, exist_ok=False)
    common.result_permissions(out)
    fields = ['keys', 'keys_millions', 'repeat', 'cycle', *RECOVERY_FIELDS, 'run_directory']
    rows = []
    common.write_csv(out / 'summary.csv', rows, fields)
    common.write_json(out / 'config.json', dict(keys=counts, cycles=args.cycles, repeat=args.repeat,
        drop_caches=args.drop_caches, database=str(database), binary=str(args.binary),
        binary_sha256=common.digest(args.binary)))
    shutil.copy2(common.AE_SCRIPTS / 'plot/plot_recovery.py', out / 'plot.py')
    print(f'Results: {out}\nDatabase: {database}', flush=True)
    try:
        for count in counts:
            label = point_name(count)
            child = argparse.Namespace(**vars(args))
            child.out, child.database, child.keys = out / label, database / label, count
            def record_rows(measured):
                rows.extend(dict(row, run_directory=str(Path(label) / row['run_directory']))
                            for row in measured)
                common.write_csv(out / 'summary.csv', rows)
            status = run_one(child, record_rows)
            if status:
                return status
    finally:
        for path in out.rglob('*'):
            common.result_permissions(path)
    print(f'Complete: {out}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
