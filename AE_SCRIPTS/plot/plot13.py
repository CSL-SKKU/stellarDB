#!/usr/bin/env python3
from _common import COLORS, plt, run
from matplotlib.ticker import FormatStrFormatter


def draw(rows):
    panels = list(dict.fromkeys(r['panel'] for r in rows))
    fig, axes = plt.subplots(1, len(panels), figsize=(3.6*len(panels), 2.5), squeeze=False)
    for ax, panel in zip(axes[0], panels):
        subset = [r for r in rows if r['panel']==panel]
        ratio = panel == 'a'
        labels = [r['io_workers']+':'+r['distributors'] if ratio else r['segment_mib'] for r in subset]
        if subset[0].get('throughput_ratio'):
            ys = [float(r['throughput_ratio']) for r in subset]
            low, high = (.45, 1.05) if ratio else (.9, 1.15)
            ax.set_ylim(min(low, min(ys)*.95), max(high, max(ys)*1.03))
            ax.yaxis.set_major_formatter(FormatStrFormatter('%.2f'))
            ax.set_ylabel('Norm. Throughput', fontsize=11)
        else:
            ys = [float(r['throughput_rps'])/1000 for r in subset]
            ax.set_ylabel('kops/s', fontsize=11)
        ax.bar(range(len(ys)), ys, width=.6, color=COLORS['rocksdb' if ratio else 'stellardb'],
               edgecolor='black', linewidth=.35, zorder=3)
        ax.set_xticks(range(len(ys)))
        ax.set_xticklabels(labels, rotation=30, ha='right', fontsize=10)
        ax.set_xlabel('I/O Worker to Distributor Ratio' if ratio else 'Size of a Segment (MB)')
        ax.tick_params(direction='in', width=.5)
        ax.grid(axis='y', linestyle=':', linewidth=.4)
        ax.text(.5, -.66, '(a) I/O Workers:Distributors' if ratio else '(b) Segment size',
                transform=ax.transAxes, ha='center', fontsize=11)
    fig.subplots_adjust(left=.11, right=.99, top=.98, bottom=.42, wspace=.48)
    return fig


if __name__ == '__main__':
    run(13, draw)
