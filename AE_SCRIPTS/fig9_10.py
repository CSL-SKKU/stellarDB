#!/usr/bin/env python3
import argparse

from common_tools import runner as common

REPEAT = 1
WORKLOADS = None  # e.g. ['C-zipf']

ALL_WORKLOADS = ['A-zipf', 'B-zipf', 'C-zipf', 'E-zipf', 'mixgraph']


def build_parser():
    parser = common.argument_parser('fig9_10', 'Fig9/10: 4 GiB cache, 8 GiB memory limit', workloads=ALL_WORKLOADS)
    parser.add_argument('--legacy', action='store_true', default=None, help=argparse.SUPPRESS)
    return parser


def plan(args):
    points = []
    for name in common.selected_workloads(args, ALL_WORKLOADS, WORKLOADS):
        points.append(common.performance_point(dict(workload=name), name, cache_gib=4, memory_gib=8))
    return points


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    return common.execute(args, plan(args), repeat=REPEAT)


if __name__ == '__main__':
    main()
