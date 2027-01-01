#!/usr/bin/env python3
"""Plot recovery timing from a session directory."""
import argparse
import csv
from pathlib import Path
import statistics

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt


def read(path):
    with path.open(newline='') as stream:
        return list(csv.DictReader(stream))


def save(fig, directory, name):
    for ext in ('png', 'pdf'):
        fig.savefig(directory / f'{name}.{ext}', dpi=200, bbox_inches='tight', pad_inches=.04)
    plt.close(fig)
    print(directory / name, '(PNG, PDF)')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', nargs='?', type=Path, default=Path(__file__).resolve().parent)
    directory = parser.parse_args(argv).directory.resolve()
    if (directory / 'stellardb' / 'summary.csv').is_file():
        directory = directory / 'stellardb'
    plt.rcParams.update({'font.family': 'sans-serif', 'pdf.fonttype': 42, 'ps.fonttype': 42,
                         'font.sans-serif': ['Nimbus Sans', 'Liberation Sans', 'Arial', 'DejaVu Sans'],
                         'axes.axisbelow': True, 'axes.linewidth': .6})
    rows = read(directory / 'summary.csv')
    if not rows or 'recovery_total_seconds' not in rows[0]:
        raise SystemExit('No recovery timing measurements found.')
    many = len({r['keys_millions'] for r in rows}) > 1
    groups = {}
    for row in rows:
        groups.setdefault(float(row['keys_millions' if many else 'cycle']), []).append(float(row['recovery_total_seconds']))
    sizes = sorted(groups)
    fig, ax = plt.subplots(figsize=(8, 4))
    ax.plot(sizes, [statistics.mean(groups[n]) for n in sizes], marker='o')
    ax.set_xlabel('Keys (millions)' if many else 'Recovery cycle')
    ax.set_ylabel('Recovery time (s)')
    save(fig, directory, 'native_results')


if __name__ == '__main__':
    main()
