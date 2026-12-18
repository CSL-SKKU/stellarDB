#!/usr/bin/env python3
import math

from _common import ALT_COLORS, WORKLOADS, bars, engines, plt, run, throughput, ticks
from matplotlib.ticker import FormatStrFormatter, MaxNLocator, MultipleLocator


def draw(rows):
    metric, scale = throughput(rows)
    names = [w for w in WORKLOADS if any(r['workload'] == w for r in rows)]
    labels = ['MixGraph' if w == 'mixgraph' else w[0]+' Zipfian' for w in names]
    dbs = engines(rows)
    fig, ax = plt.subplots(figsize=(7.07, 1.93))
    fig.subplots_adjust(left=.13, right=.995, top=.98, bottom=.20)
    bars(ax, rows, names, 'workload', metric, .20, scale, ALT_COLORS)
    ticks(ax, labels, 13)
    relative = metric == 'throughput_ratio'
    ax.set_ylabel('Norm. Throughput' if relative else 'Throughput (kops/s)', fontsize=14)
    peak = max(float(r[metric])/scale for r in rows)
    if relative:
        top = max(13, 2*math.ceil(peak/2)+1, peak*1.25)
        ax.set_ylim(0, top)
        ax.yaxis.set_major_locator(MultipleLocator(2) if top <= 16 else MaxNLocator(6))
        ax.yaxis.set_major_formatter(FormatStrFormatter('%.1f'))
    else:
        ax.set_ylim(0, peak*1.4)
        ax.yaxis.set_major_locator(MaxNLocator(6))
    ax.tick_params(axis='y', labelsize=12)
    ax.grid(axis='y', which='major', ls=':', color='#AEB4B8', lw=.6)
    ax.legend(loc='upper left', bbox_to_anchor=(.01, 1), ncol=len(dbs), frameon=False,
              markerfirst=False, borderaxespad=0, columnspacing=1.1, handlelength=2.1,
              handletextpad=.45, fontsize=12 if len(dbs)<4 else 10.5)
    return fig


if __name__ == '__main__':
    run(9, draw)
