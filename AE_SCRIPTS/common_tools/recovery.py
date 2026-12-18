"""Dispatch recovery to DB-specific procedures without translating their semantics."""
import argparse
import importlib

from common_tools.backends import DATABASES


def main(kind, argv=None):
    selector = argparse.ArgumentParser(add_help=False)
    selector.add_argument('--db', choices=DATABASES, default='stellardb')
    args, remaining = selector.parse_known_args(argv)
    if args.db != 'stellardb':
        selector.error(f'{args.db} has no recovery {kind} procedure; supported: stellardb')
    procedure = importlib.import_module(f'{args.db}.recovery_{kind}')
    parser = procedure.build_parser()
    parser.add_argument('--db', choices=DATABASES, default=args.db,
                        help='Database (recovery procedures currently available for stellardb).')
    parser.parse_args(remaining)  # Show the DB selector in --help as well.
    return procedure.main(remaining)
