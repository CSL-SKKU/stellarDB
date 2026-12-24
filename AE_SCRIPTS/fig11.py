#!/usr/bin/env python3
import argparse

from common_tools import runner as common

REPEAT = 1
WORKLOADS = ['A-zipf', 'C-zipf']
KEYS_MILLIONS = None  # e.g. [100]

ALL_WORKLOADS = ['A-zipf', 'B-zipf', 'C-zipf', 'E-zipf', 'mixgraph']
ALL_KEYS_MILLIONS = [20, 40, 60, 80, 100]


def build_parser():
    parser = common.argument_parser('fig11', 'Fig11: 8 GiB cache, 10 GiB memory limit')
    parser.add_argument('--legacy', action='store_true', default=None, help=argparse.SUPPRESS)
    common.select(parser, '--workloads', ALL_WORKLOADS)
    parser._option_string_actions['--workloads'].help = 'Select workloads (default: A-zipf C-zipf).'
    common.select(parser, '--keys-millions', ALL_KEYS_MILLIONS, int)
    return parser


def plan(args):
    points = []
    for name in common.selected(args, 'workloads', ALL_WORKLOADS, WORKLOADS):
        for value in common.selected(args, 'keys_millions', ALL_KEYS_MILLIONS, KEYS_MILLIONS):
            points.append(common.performance_point(
                dict(workload=name, keys_millions=value), name, keys=value * 1000000,
                memory_gib=10, collect_swap=True))
    return points


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    return common.execute(args, plan(args), repeat=REPEAT)


if __name__ == '__main__':
    main()
