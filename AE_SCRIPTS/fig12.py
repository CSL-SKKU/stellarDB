#!/usr/bin/env python3
from common_tools import runner as common

REPEAT = 1
WORKLOADS = None  # e.g. ['C-zipf']
RECORD_BYTES = None  # e.g. [1024]

ALL_WORKLOADS = ['A-zipf', 'C-zipf', 'E-zipf', 'A-unif', 'C-unif', 'E-unif', 'mixgraph']
ALL_RECORD_BYTES = [64, 128, 256, 512, 1024, 2048]


def build_parser():
    parser = common.argument_parser('fig12', 'Fig12: record size at a fixed 51,200,000,000-byte dataset')
    common.select(parser, '--workloads', ALL_WORKLOADS)
    common.select(parser, '--record-bytes', ALL_RECORD_BYTES, int)
    return parser


def plan(args):
    points = []
    for name in common.selected(args, 'workloads', ALL_WORKLOADS, WORKLOADS):
        for value in common.selected(args, 'record_bytes', ALL_RECORD_BYTES, RECORD_BYTES):
            points.append(common.performance_point(
                dict(workload=name, record_bytes=value), name, keys=51_200_000_000 // value,
                cache_gib=4, record_bytes=value))
    return points


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    return common.execute(args, plan(args), repeat=REPEAT)


if __name__ == '__main__':
    main()
