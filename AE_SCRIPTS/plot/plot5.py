#!/usr/bin/env python3
import math

from _common import bars, plt, run, throughput, ticks
from matplotlib.ticker import FormatStrFormatter, MaxNLocator, MultipleLocator


def draw(rows):
    metric, scale = throughput(rows)
    relative = metric == 'throughput_ratio'
    caches = sorted({str(r['cache_gib']) for r in rows}, key=int)
    letters = [w for w in 'ABCE' if any(r['workload'][0] == w for r in rows)]
    dists = [d for d in ('zipf', 'unif') if any(r['workload'].endswith(d) for r in rows)]
    height, width = 144*len(letters) + 66, 657*len(dists) + 67
    fig = plt.figure(figsize=(width/72, height/72))
    limits = {'A': (2.3, 2.3), 'B': (2, 2.8), 'C': (2.2, 3), 'E': (3, 3.4)}
    for i, letter in enumerate(letters):
        for j, dist in enumerate(dists):
            subset = [r for r in rows if r['workload'] == letter+'-'+dist]
            if not subset:
                continue
            left, bottom = 105 + 657*j, height - 144*(i+1)
            ax = fig.add_axes([left/width, bottom/height, 612/width, 109/height])
            bars(ax, subset, caches, 'cache_gib', metric, .165, scale)
            ticks(ax, [m+' GB' for m in caches], 19)
            ax.tick_params(axis='y', length=0, pad=9, labelsize=15)
            if relative:
                top = limits[letter][int(dist == 'unif')]
                step = .4 if dist == 'unif' and letter != 'E' else .5
                if max(float(r[metric]) for r in subset) > top:
                    top = math.ceil(ax.get_ylim()[1]/step)*step
                ax.set_ylim(0, top)
                ax.yaxis.set_major_locator(MaxNLocator(6) if top > 8*step else MultipleLocator(step))
                ax.yaxis.set_major_formatter(FormatStrFormatter('%.1f'))
                ax.axhline(1, color='#333333', lw=.85, ls=(0, (2.5, 3.5)))
            else:
                ax.yaxis.set_major_locator(MaxNLocator(4))
            if j == 0:
                fig.text(44/width, (bottom+54)/height, letter, fontsize=21, fontweight='bold',
                         ha='center', va='center')
            if i == len(letters)-1:
                fig.text((left+306)/width, 18/height, 'Zipfian' if dist == 'zipf' else 'Uniform',
                         ha='center', va='center', fontsize=24)
    fig.text(10/width, .52, 'Normalized Throughput' if relative else 'Throughput (kops/s)',
             rotation=90, ha='center', va='center', fontsize=20 if len(letters)>1 else 12, fontweight='bold')
    handles, labels = fig.axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc='upper center', ncol=len(labels), markerfirst=False,
               frameon=False, fontsize=19 if len(dists)>1 else 15, borderaxespad=0,
               borderpad=0, columnspacing=1, handletextpad=.5, handlelength=2.5)
    return fig


if __name__ == '__main__':
    run(5, draw)
