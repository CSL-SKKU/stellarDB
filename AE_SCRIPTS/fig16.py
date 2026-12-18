#!/usr/bin/env python3
from common_tools import runner as common

REPEAT = 1
DISTRIBUTIONS = None  # e.g. ['zipf']

ALL_DISTRIBUTIONS = ['zipf', 'unif']


def build_parser():
    parser = common.argument_parser('fig16', 'Fig16 YCSB-A and idle pruning, native timeseries')
    common.select(parser, '--distributions', ALL_DISTRIBUTIONS)
    return parser


def plan(args):
    return [common.point(dict(distribution=dist),
                dict(workload='A-' + dist, keys=100000000, requests=1000000000,
                     cache_gib=8, idle_seconds=120, timeseries=1, splitmix64=True),
                metrics=['throughput_rps', 'entries_total', 'entries_stale', 'pruning_successes'],
                kind='pruning')
            for dist in common.selected(args, 'distributions', ALL_DISTRIBUTIONS, DISTRIBUTIONS)]


def main(argv=None):
    args = build_parser().parse_args(argv)
    return common.execute(args, plan(args), repeat=REPEAT)


if __name__ == '__main__':
    main()
