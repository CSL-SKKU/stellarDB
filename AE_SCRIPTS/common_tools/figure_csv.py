"""Build the per-figure CSVs using only the standard library."""
import csv
import json
from pathlib import Path


def read(path):
    with path.open(newline='') as stream:
        return list(csv.DictReader(stream))


def collect(directory, config):
    combined, averages = [], []
    nested = config['db'] == 'all' or 'databases' in config
    for db in config.get('databases', [config['db']]):
        base = directory / db if nested else directory
        source = json.loads((base / 'config.json').read_text()) if nested else config
        points = {p['point_directory']: p for p in source['plan']}
        samples = read(base / 'summary.csv')
        if len(samples) != len(source['plan']):
            raise SystemExit(f'Incomplete {db} session. Resume the figure to finish collecting results.')
        capacity = {}
        for row in samples:
            path = Path(row['run_directory'])
            if row.get('cache_bytes'):
                capacity[path.parts[0]] = int(row['cache_bytes']) / 2**30
            if nested:
                combined.append(dict(row, db=db, run_directory=str(db / path)))
        for folder, point in points.items():
            average, = read(base / folder / 'avg.csv')
            row = dict(db=db, **average)
            cache = point['benchmark'].get('cache_gib')
            if cache is not None:
                row.setdefault('cache_gib', cache)
                row['actual_cache_gib'] = capacity.get(folder, cache)
            averages.append(row)
    return combined, averages


def normalize(number, rows):
    if number in (5, 7):
        reference = [r for r in rows if r['db'] == 'kvell' and int(r['cache_gib']) == 2]
    elif number == 9:
        reference = [r for r in rows if r['db'] == 'rocksdb']
    elif number == 12:
        reference = [r for r in rows if int(r['record_bytes']) == 1024]
    else:
        return
    rates = {r['workload']: float(r['throughput_rps']) for r in reference}
    if not all(rates.get(r['workload'], 0) > 0 for r in rows):
        return
    for row in rows:
        row['throughput_ratio'] = float(row['throughput_rps']) / rates[row['workload']]


def normalize_panels(rows):
    for panel in ('a', 'b'):
        subset = [r for r in rows if r['panel'] == panel]
        if panel == 'a':
            reference = [r for r in subset if (r['io_workers'], r['distributors']) == ('48', '12')]
        else:
            reference = [r for r in subset if r['segment_mib'] == '64']
        if reference:
            baseline = float(reference[0]['throughput_rps'])
            for row in subset:
                row['throughput_ratio'] = float(row['throughput_rps']) / baseline


def timeline(directory, figure):
    field, filename = ('distribution', 'pruning.csv') if figure == 'fig16' else ('rebalancing', 'run.csv')
    rows = []
    for sample in read(directory / 'summary.csv'):
        for row in read(directory / sample['run_directory'] / filename):
            row[field] = sample[field]
            row['repeat'] = sample['repeat']
            rows.append(row)
    return rows


def figure_tables(directory):
    config = json.loads((directory / 'config.json').read_text())
    figure = config['figure']
    if figure in ('fig15', 'fig16'):
        base = directory
        if 'databases' in config:
            db = config['db']
            base = directory / db
            yield 'summary', [dict(row, db=db, run_directory=str(Path(db) / row['run_directory']))
                              for row in read(base / 'summary.csv')]
        yield figure, timeline(base, figure)
        return

    combined, rows = collect(directory, config)
    if combined:
        yield 'summary', combined
    if figure in ('fig5_7_8', 'fig9_10'):
        latency = [dict(r) for r in rows if r['db'] != 'splinterdb'
                   and (r['workload'].endswith('-zipf') or r['workload'] == 'MixGraph')
                   and r.get('latency_avg_ms') and r.get('latency_p99_ms')
                   and (figure == 'fig9_10' or int(r['cache_gib']) == 8)]
        for row in latency:
            row['mean_us'] = float(row['latency_avg_ms']) * 1000
            row['p99_us'] = float(row['latency_p99_ms']) * 1000
        if figure == 'fig5_7_8':
            tables = {5: [r for r in rows if r['workload'] != 'MixGraph'],
                      7: [r for r in rows if r['workload'] == 'MixGraph'], 8: latency}
        else:
            tables = {9: rows, 10: latency}
    else:
        tables = {int(figure[3:]): rows}

    for number, data in tables.items():
        if not data:
            continue
        if number == 13:
            normalize_panels(data)
        else:
            normalize(number, data)
        yield f'fig{number}', data
