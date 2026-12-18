#!/usr/bin/env python3
from common_tools import runner as common

REPEAT = 1
PANELS = None  # e.g. ['a']
RATIOS = None  # e.g. ['48:12']
SEGMENT_MIB = None  # e.g. [64]

ALL_RATIOS = ['6:54', '12:48', '20:40', '40:20', '48:12', '54:6']
ALL_SEGMENT_MIB = [8, 16, 32, 64, 128, 256, 512]
ALL_PANELS = ['a', 'b']


def build_parser():
    parser = common.argument_parser('fig13', 'Fig13 MixGraph: worker/distributor ratios and segment sizes')
    common.select(parser, '--panels', ALL_PANELS)
    common.select(parser, '--ratios', ALL_RATIOS)
    common.select(parser, '--segment-mib', ALL_SEGMENT_MIB, int)
    return parser


def plan(args):
    points = []
    for panel in common.selected(args, 'panels', ALL_PANELS, PANELS):
        values = (common.selected(args, 'ratios', ALL_RATIOS, RATIOS) if panel == 'a'
                  else common.selected(args, 'segment_mib', ALL_SEGMENT_MIB, SEGMENT_MIB))
        for value in values:
            workers, distributors = map(int, value.split(':')) if panel == 'a' else (48, 12)
            size = 64 if panel == 'a' else value
            points.append(common.point(dict(panel=panel, io_workers=workers,
                distributors=distributors, segment_mib=size),
                dict(workload='mixgraph', keys=100000000, cache_gib=8, segment_mib=size),
                workers=workers, distributors=distributors))
    return points


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.panels == ['a'] and args.segment_mib is not None:
        parser.error('--segment-mib requires panel b')
    if args.panels == ['b'] and args.ratios is not None:
        parser.error('--ratios requires panel a')
    return common.execute(args, plan(args), repeat=REPEAT)


if __name__ == '__main__':
    main()
