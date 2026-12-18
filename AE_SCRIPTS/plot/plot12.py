#!/usr/bin/env python3
from _common import COLORS, np, plt, run, throughput, ticks


def draw(rows):
    metric, scale = throughput(rows)
    sizes = sorted({int(r['record_bytes']) for r in rows})
    fig, ax = plt.subplots(figsize=(7.07, 2.8))
    names = ['C-zipf', 'A-zipf', 'E-zipf', 'mixgraph', 'C-unif', 'A-unif', 'E-unif']
    for i, name in enumerate(names):
        values = {int(r['record_bytes']): float(r[metric])/scale for r in rows if r['workload'] == name}
        if not values:
            continue
        label = name.replace('-zipf', ' Zipfian').replace('-unif', ' Uniform').replace('mixgraph', 'Mixgraph')
        color = COLORS['rocksdb' if i<3 else 'stellardb' if i==3 else 'kvell']
        marker = {'A': '^', 'C': 'o', 'E': 's', 'm': 'x'}[name[0]]
        ax.plot(range(len(sizes)), [values.get(n, np.nan) for n in sizes], color=color,
                marker=marker, markersize=7, markerfacecolor='none',
                markeredgewidth=1.6, linewidth=1.65, linestyle='-.' if i>=4 else '-', label=label)
    ticks(ax, sizes, 12)
    ax.tick_params(direction='in', length=6, width=.5, labelsize=12)
    ax.grid(True, ls=(0, (.3, 2.5)), lw=.45, color='#aaa')
    ax.set_xlabel('Record Size (Bytes)', fontsize=13)
    ax.set_ylabel('Norm. Throughput' if metric == 'throughput_ratio' else 'kops/s', fontsize=13)
    if metric == 'throughput_ratio':
        ax.axhline(1, color='black', linewidth=1, linestyle=(0, (3, 3)))
    ax.margins(y=.2)
    ax.legend(loc='best', ncol=2, frameon=False, fontsize=9, markerfirst=False,
              columnspacing=1.1, handlelength=1.7, handletextpad=.6, labelspacing=.05)
    return fig


if __name__ == '__main__':
    run(12, draw)
