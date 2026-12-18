#!/usr/bin/env python3
from common_tools import runner as common

REPEAT = 1
WORKLOADS = None  # e.g. ['C-zipf']
THREADS = None  # e.g. [8]

ALL_WORKLOADS = ['A-zipf', 'C-zipf', 'A-unif', 'C-unif']
ALL_THREADS = [1, 2, 4, 8, 12, 16, 32, 64]


def build_parser():
    parser = common.argument_parser('fig14', 'Fig14: index-only throughput. Deletes and recreates /scratch0/stellar.')
    common.select(parser, '--workloads', ALL_WORKLOADS)
    common.select(parser, '--threads', ALL_THREADS, int)
    return parser


def plan(args):
    return [common.point(dict(workload=w, threads=t), metrics=['throughput_rps'],
                         kind='index_only')
            for w in common.selected(args, 'workloads', ALL_WORKLOADS, WORKLOADS)
            for t in common.selected(args, 'threads', ALL_THREADS, THREADS)]


def main(argv=None):
    args = build_parser().parse_args(argv)
    return common.execute(args, plan(args), repeat=REPEAT)


if __name__ == '__main__':
    main()
