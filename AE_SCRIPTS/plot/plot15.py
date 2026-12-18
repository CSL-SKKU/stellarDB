#!/usr/bin/env python3
from _common import COLORS, plt, run, series


def draw(rows):
    fig, busy = plt.subplots(figsize=(7.07, 2.1))
    busy.set_xlabel('Time (s)', fontsize=13)
    busy.set_ylabel('Throughput (M reqs)')
    handles = {}
    samples = series(rows, 'rebalancing')
    for (mode, _), data in samples.items():
        color = COLORS['kvell' if mode == 'on' else 'rocksdb']
        label = 'Rebalancing '+mode.upper()
        t = [float(r['time_s']) for r in data]
        handles[label], = busy.plot(t, [float(r['throughput_rps'])/1e6 for r in data],
                                    color=color, lw=.8, label=label)
        if sum(key == mode for key, _ in samples) == 1:
            busy.text(t[-1], .19 if mode=='on' else .05, f"{mode.upper()} ends: {t[-1]:.1f} s",
                      transform=busy.get_xaxis_transform(), ha='right', fontsize=9, color=color)
        previous = 0
        for now, r in zip(t, data):
            count = int(r['rebalance_attempts'])
            if count > previous:
                handles['trigger'] = busy.axvline(now, color='#798a98', lw=.6, ls=':',
                                                  zorder=0, label='Rebalance trigger')
            previous = count
    busy.set_ylim(bottom=0)
    busy.grid(color='#9ba9b2', lw=.5, ls='-.')
    if 'trigger' in handles:
        handles['trigger'] = handles.pop('trigger')
    fig.legend(handles=list(handles.values()), loc='upper center', ncol=len(handles), frameon=False,
               fontsize=9, columnspacing=1, handletextpad=.4)
    fig.subplots_adjust(top=.8, bottom=.22, wspace=.15)
    return fig


if __name__ == '__main__':
    run(15, draw)
