#!/usr/bin/env python3
from _common import COLORS, ENGINES, STAR, WORKLOADS, engines, np, plt, run
from matplotlib.ticker import MaxNLocator


def draw(rows):
    names = [w for w in WORKLOADS if any(r['workload'] == w for r in rows)]
    fig, axes = plt.subplots(1, len(names), figsize=(5.2*len(names), 3.25), squeeze=False)
    for ax, name in zip(axes[0], names):
        subset = [r for r in rows if r['workload'] == name]
        sizes = sorted({int(r['keys_millions']) for r in subset})
        dbs = engines(subset)
        for db in dbs:
            values = {int(r['keys_millions']): float(r['throughput_rps'])/1000
                      for r in subset if r['db'] == db}
            ax.plot(sizes, [values.get(n, np.nan) for n in sizes], color=COLORS[db],
                    linewidth=2, solid_capstyle='butt', marker=STAR, markersize=12,
                    markeredgewidth=2, markerfacecolor='none', label=ENGINES[db], clip_on=False)
        ax.set_xlim(min(sizes)-10, max(sizes)+10)
        ax.set_ylim(0, max(1000 if name == 'A-zipf' else 2700, ax.get_ylim()[1]))
        ax.set_xticks(sizes)
        ax.yaxis.set_major_locator(MaxNLocator(nbins=6, integer=True))
        ax.tick_params(direction='in', length=8, width=.5, labelsize=16, pad=3)
        ax.grid(True, color='black', linewidth=.25, linestyle=(0, (.2, 2)))
        ax.set_xlabel('Number of KV Pairs (Millions)\nYCSB '+name[0], fontsize=16)
        ax.set_ylabel('kops/s', fontsize=17)
        ax.legend(loc='lower center', bbox_to_anchor=(.5, 1), ncol=len(dbs), frameon=False,
                  markerfirst=False, columnspacing=.8, handletextpad=.4, handlelength=2.1,
                  fontsize=11 if len(dbs)==4 else 13)
    fig.tight_layout(pad=.35)
    return fig


if __name__ == '__main__':
    run(11, draw)
