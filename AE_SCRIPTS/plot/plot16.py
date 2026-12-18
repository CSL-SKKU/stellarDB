#!/usr/bin/env python3
from _common import COLORS, plt, run, series
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.ticker import PercentFormatter


def draw(rows):
    fig, (busy, idle) = plt.subplots(1, 2, figsize=(7.07, 2.1), gridspec_kw={'width_ratios': [7, 3]})
    idle.set_facecolor('#eaeaea')
    right = [busy.twinx(), idle.twinx()]
    busy.set_ylabel('Stale ratio')
    busy.set_xlabel('Completed requests (M)')
    idle.set_xlabel('Idle time (s)')
    right[1].set_ylabel('Successful prunes')
    handles = {}
    for (distribution, _), data in series(rows, 'distribution').items():
        color = COLORS['kvell' if distribution == 'zipf' else 'rocksdb']
        label = 'Zipfian' if distribution=='zipf' else 'Uniform'
        handles[label] = Patch(color=color, label=label)
        for ax, twin, phase, x, factor in [(busy, right[0], 'busy', 'completed_requests', 1e6),
                                            (idle, right[1], 'idle', 'idle_elapsed_s', 1)]:
            subset = [r for r in data if r['phase']==phase]
            xs = [float(r[x])/factor for r in subset]
            marker = 'o' if len(xs) == 1 else None
            ax.plot(xs, [float(r['stale_ratio']) for r in subset], '--', color=color, lw=1.4, marker=marker)
            twin.plot(xs, [int(r['pruning_successes']) for r in subset], color=color, lw=1.4, marker=marker)
    handles['ratio'] = Line2D([], [], ls='--', color='black', label='Stale ratio')
    handles['count'] = Line2D([], [], color='black', label='Successful prunes')
    for pair in ((busy, idle), right):
        top = max(a.get_ylim()[1] for a in pair)
        for ax in pair:
            ax.set_ylim(0, top)
    idle.tick_params(labelleft=False, left=False)
    right[0].tick_params(labelright=False, right=False)
    busy.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))
    for ax in (busy, idle):
        ax.margins(x=0)
        ax.grid(color='#9ba9b2', lw=.5, ls='-.')
    fig.legend(handles=list(handles.values()), loc='upper center', ncol=len(handles), frameon=False,
               fontsize=9, columnspacing=1, handletextpad=.4)
    fig.subplots_adjust(top=.8, bottom=.22, wspace=.15)
    return fig


if __name__ == '__main__':
    run(16, draw)
