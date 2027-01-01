"""Dispatch recovery to DB-specific procedures without translating their semantics."""
import argparse
import importlib

from common_tools.backends import DATABASES


def main(kind, argv=None):
    selector = argparse.ArgumentParser(add_help=False)
    selector.add_argument('--db', choices=(*DATABASES, 'all'), default='stellardb')
    args, remaining = selector.parse_known_args(argv)
    if args.db == 'all':
        args.db = 'stellardb'
    if args.db != 'stellardb':
        selector.error(f'{args.db} has no recovery {kind} procedure; supported: stellardb')
    procedure = importlib.import_module(f'{args.db}.recovery_{kind}')
    parser = procedure.build_parser()
    parser.add_argument('--db', choices=(*DATABASES, 'all'), default=args.db,
                        help='Database (stellardb only; all is an alias for stellardb).')
    parser.parse_args(remaining)  # Show the DB selector in --help as well.
    return procedure.main(remaining)
