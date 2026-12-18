#!/usr/bin/env python3
from common_tools import runner as common

REPEAT = 1
REBALANCING = None  # e.g. ['on']

ALL_REBALANCING = ['on', 'off']


def build_parser():
    parser = common.argument_parser('fig15', 'Fig15 YCSB-D: rebalancing on/off, native timeseries')
    common.select(parser, '--rebalancing', ALL_REBALANCING)
    return parser


def plan(args):
    return [common.point(dict(rebalancing=mode),
                dict(workload='D-latest', keys=100000000, requests=2000000000,
                     cache_gib=8, rebalancing=mode, timeseries=1),
                metrics=common.PERF_METRIC + ['max_depth', 'rebalance_attempts'], kind='timeseries')
            for mode in common.selected(args, 'rebalancing', ALL_REBALANCING, REBALANCING)]


def main(argv=None):
    args = build_parser().parse_args(argv)
    return common.execute(args, plan(args), repeat=REPEAT)


if __name__ == '__main__':
    main()
