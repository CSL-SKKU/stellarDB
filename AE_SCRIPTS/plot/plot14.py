#!/usr/bin/env python3
from _common import COLORS, STAR, np, plt, run, ticks
from matplotlib.ticker import MaxNLocator


def draw(rows):
    sizes = sorted({int(r['threads']) for r in rows})
    fig, ax = plt.subplots(figsize=(7.07, 2.55))
    names = ['C-zipf', 'C-unif', 'A-zipf', 'A-unif']
    for i, name in enumerate(names):
        values = {int(r['threads']): float(r['throughput_rps'])/1000 for r in rows if r['workload'] == name}
        if not values:
            continue
        label = name.replace('-zipf', ' Zipf').replace('-unif', ' Unif')
        color, marker = list(COLORS.values())[i], STAR if i<2 else 's'
        ax.plot(range(len(sizes)), [values.get(n, np.nan) for n in sizes], color=color,
                marker=marker, markersize=9, markerfacecolor='none',
                markeredgewidth=1.6, linewidth=1.65, linestyle='-', label=label)
    ticks(ax, sizes, 12)
    ax.tick_params(direction='in', length=6, width=.5, labelsize=12)
    ax.grid(True, ls=(0, (.3, 2.5)), lw=.45, color='#aaa')
    ax.set_xlabel('Number of Distributors', fontsize=13)
    ax.set_ylabel('kops/s', fontsize=13)
    ax.axhline(2400, color='black', ls=(0, (3, 4)), lw=1)
    ax.set_ylim(0, max(7000, ax.get_ylim()[1]))
    ax.yaxis.set_major_locator(MaxNLocator(7))
    ax.legend(loc='lower center', bbox_to_anchor=(.5, 1), ncol=4, frameon=False,
              markerfirst=False, fontsize=11, columnspacing=1, handlelength=2)
    return fig


if __name__ == '__main__':
    run(14, draw)
