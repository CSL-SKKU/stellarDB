#!/usr/bin/env python3
import argparse

from common_tools import runner as common

REPEAT = 1
WORKLOADS = None  # e.g. ['C-zipf']
CACHE_GIB = None  # e.g. [8]

ALL_WORKLOADS = ['A-zipf', 'B-zipf', 'C-zipf', 'E-zipf', 'A-unif', 'B-unif', 'C-unif', 'E-unif', 'mixgraph']
ALL_CACHE_GIB = [2, 4, 8, 16, 32, 64]


def build_parser():
    parser = common.argument_parser('fig5_7_8', 'Fig5/7/8 throughput and latency by workload and cache size',
                                   workloads=ALL_WORKLOADS)
    parser.add_argument('--legacy', action='store_true', default=None, help=argparse.SUPPRESS)
    common.select(parser, '--cache-gib', ALL_CACHE_GIB, int)
    return parser


def plan(args):
    points = []
    for name in common.selected_workloads(args, ALL_WORKLOADS, WORKLOADS):
        for value in common.selected(args, 'cache_gib', ALL_CACHE_GIB, CACHE_GIB):
            points.append(common.performance_point(
                dict(workload=name, cache_gib=value), name, cache_gib=value))
    return points


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    return common.execute(args, plan(args), repeat=REPEAT)


if __name__ == '__main__':
    main()
