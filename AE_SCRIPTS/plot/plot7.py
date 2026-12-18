#!/usr/bin/env python3
import math

from _common import bars, plt, run, throughput, ticks
from matplotlib.ticker import FormatStrFormatter


def draw(rows):
    metric, scale = throughput(rows)
    relative = metric == 'throughput_ratio'
    caches = sorted({str(r['cache_gib']) for r in rows}, key=int)
    fig = plt.figure(figsize=(814/72, 219/72))
    ax = fig.add_axes([.097, .156, .896, .82])
    bars(ax, rows, caches, 'cache_gib', metric, .2, scale)
    ticks(ax, [m+'G' for m in caches], 23)
    ax.tick_params(axis='y', labelsize=19, length=8, pad=9)
    ax.set_ylabel('Norm. Throughput' if relative else 'Throughput (kops/s)', fontsize=18)
    peak = max(float(r[metric])/scale for r in rows)
    left_peak = max(float(r[metric])/scale for r in rows
                    if str(r['cache_gib']) in caches[:math.ceil(len(caches)*.45)])
    ax.set_ylim(0, max(5.7 if relative else 0, peak*1.07, left_peak*1.38))
    if relative:
        if ax.get_ylim()[1] == 5.7:
            ax.set_yticks(range(6))
        ax.yaxis.set_major_formatter(FormatStrFormatter('%.1f'))
        ax.axhline(1, color='black', lw=.8, ls=(0, (2.5, 4)))
    ax.legend(loc='upper left', ncol=2, markerfirst=False, frameon=False, fontsize=18,
              labelspacing=.1, borderaxespad=.12, columnspacing=.65, handletextpad=.55)
    return fig


if __name__ == '__main__':
    run(7, draw)
