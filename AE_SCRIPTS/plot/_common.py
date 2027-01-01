import argparse
import csv
import math
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.path import Path as MarkerPath
from matplotlib.ticker import LogLocator, NullFormatter

ENGINES = {'rocksdb': 'RocksDB', 'splinterdb': 'SplinterDB', 'kvell': 'KVell', 'stellardb': 'StellarDB'}
COLORS = dict(zip(ENGINES, ['#E05A47', '#E8A03C', '#3CA6A6', '#012E3F']))
ALT_COLORS = dict(zip(ENGINES, ['#DF6351', '#E8A03C', '#48A8A7', '#073847']))
STAR = MarkerPath([(-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, 1), (-1, 1), (1, -1)],
                  [MarkerPath.MOVETO, MarkerPath.LINETO]*4)
WORKLOADS = [letter + '-' + dist for dist in ('zipf', 'unif') for letter in 'ABCE'] + ['MixGraph']


def run(number, draw):
    filename = f'fig{number}.csv'
    parser = argparse.ArgumentParser(description=f'Plot Figure {number} from {filename}.')
    parser.add_argument('source', nargs='?', type=Path, help='Session directory or CSV file (default: latest matching CSV).')
    source = parser.parse_args().source
    if source is None:
        root = Path(__file__).resolve().parents[1]
        source = root / filename
        if not source.is_file():
            candidates = [*root.glob(f'results/*/{filename}'), *root.glob(f'*/results/*/{filename}')]
            source = max(candidates, key=lambda p: p.stat().st_mtime_ns, default=None)
    elif source.is_dir():
        source = source / filename
    if not source or not source.is_file():
        parser.error(f'Cannot find {filename}. Provide a completed session directory or CSV file.')
    print(f'Reading {source}')
    with source.open(newline='') as stream:
        rows = list(csv.DictReader(stream))
    for row in rows:
        if row.get('workload') == 'mixgraph':
            row['workload'] = 'MixGraph'
    if not rows:
        parser.error(f'No data in {source}')
    plt.rcParams.update({'font.family': 'sans-serif', 'pdf.fonttype': 42, 'ps.fonttype': 42,
                         'font.sans-serif': ['Nimbus Sans', 'Liberation Sans', 'Arial', 'DejaVu Sans'],
                         'axes.axisbelow': True, 'axes.linewidth': .6})
    fig = draw(rows)
    for ext in ('png', 'pdf'):
        path = source.parent / f'fig{number}.{ext}'
        fig.savefig(path, dpi=200, bbox_inches='tight', pad_inches=.04)
        print(path)
    plt.close(fig)


def throughput(rows):
    return ('throughput_ratio', 1) if rows[0].get('throughput_ratio') else ('throughput_rps', 1000)


def series(rows, field):
    groups = {}
    for row in rows:
        groups.setdefault((row[field], row['repeat']), []).append(row)
    return groups


def engines(rows):
    return [db for db in ENGINES if any(r['db'] == db for r in rows)]


def ticks(ax, labels, size):
    ax.set_xticks(range(len(labels)))
    ax.set_xticklabels(labels, fontsize=size)
    ax.tick_params(axis='x', length=0, pad=4)


def bars(ax, rows, keys, field, metric, width, divisor=1, palette=COLORS):
    dbs = engines(rows)
    for i, db in enumerate(dbs):
        lookup = {r[field]: float(r[metric])/divisor for r in rows if r['db'] == db}
        positions = np.arange(len(keys)) + (i - (len(dbs)-1)/2) * width
        ax.bar(positions, [lookup.get(k, np.nan) for k in keys], width=width,
               color=palette[db], edgecolor='#222222', linewidth=.5,
               label=ENGINES[db], zorder=3)
    ax.set_xlim(-.5, len(keys)-.5)
    ax.grid(axis='y', color='#BDBDBD', linewidth=.45, linestyle=(0, (1, 3)))


def latency(rows):
    names = [w for w in WORKLOADS if any(r['workload'] == w for r in rows)]
    labels = ['MixGraph' if w == 'MixGraph' else w[0]+' Zipfian' for w in names]
    dbs = engines(rows)
    fig, ax = plt.subplots(figsize=(7.07, 1.93))
    fig.subplots_adjust(left=.13, right=.995, top=.98, bottom=.29)
    centers = np.arange(len(names))*2.20
    heights = []
    for i, db in enumerate(dbs):
        group = {r['workload']: r for r in rows if r['db'] == db}
        for offset, field in [(-.49, 'mean_us'), (.49, 'p99_us')]:
            values = [float(group[name][field]) for name in names]
            heights.extend(values)
            ax.bar(centers+offset+(i-(len(dbs)-1)/2)*.24, values, width=.22,
                   color=ALT_COLORS[db], edgecolor='black', linewidth=.55,
                   label=ENGINES[db] if offset < 0 else None, zorder=3)
    ax.set_xticks([v + dx for v in centers for dx in (-.49, .49)])
    ax.set_xticklabels(['Mean', 'P99']*len(names), fontsize=10)
    ax.tick_params(axis='x', length=0, pad=3)
    for center, label in zip(centers, labels):
        ax.text(center, -.21, label, transform=ax.get_xaxis_transform(),
                ha='center', va='top', fontsize=13)
    positive = [v for v in heights if v > 0]
    if positive and min(heights) > 0:
        ax.set_yscale('log')
        low = 10**math.floor(math.log10(min(positive)))
        high = 10**math.ceil(math.log10(max(positive)*3))
        ax.set_ylim(low/10 if min(positive) == low else low, high)
        ax.yaxis.set_major_locator(LogLocator(base=10, numticks=12))
        ax.yaxis.set_minor_locator(LogLocator(base=10, subs=np.arange(2, 10)*.1, numticks=100))
        ax.yaxis.set_minor_formatter(NullFormatter())
        ax.grid(axis='y', which='minor', ls=':', color='#D9DCDE', lw=.4)
    else:
        ax.set_ylim(0, max(heights)*1.45 or 1)
    ax.set_ylabel('Latency (us)', fontsize=14)
    ax.margins(x=.025)
    ax.tick_params(axis='y', labelsize=12)
    ax.grid(axis='y', which='major', ls=':', color='#AEB4B8', lw=.6)
    ax.legend(loc='upper left', bbox_to_anchor=(.01, 1), ncol=len(dbs), frameon=False,
              markerfirst=False, borderaxespad=0, columnspacing=1.1, handlelength=2.1,
              handletextpad=.45, fontsize=12 if len(dbs)<4 else 10.5)
    return fig
