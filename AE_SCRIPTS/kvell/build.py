"""Build the KVell binaries used by Fig5/7/8, Fig9/10 and Fig11."""
import argparse
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent
UPSTREAM = 'https://github.com/BLepers/KVell.git'
REVISION = 'af10b7a4d5edc6a72231ec9555430cd100525ede'
CACHES = (2, 4, 8, 16, 32, 64)


def build(src, dest, cache, workload, distribution='Zipf', keys=100, fig11=False):
    mixgraph = workload == 'DBBENCH'
    injectors = 12 if mixgraph or workload == 'E' else 4
    suffix = workload if mixgraph else f'{workload}_{distribution}'
    if injectors == 12:
        suffix += '_12L'
    name = f'{cache}G_{keys}M_{suffix}'
    dist = 'zipfian' if distribution == 'Zipf' else 'uniform'
    bench = 'dbbench_prefix_dist' if mixgraph else f'ycsb_{workload.lower()}_{dist}'
    options = [f'BENCH={bench}', f'CACHE_GIB={cache}', f'ITEMS={keys * 1000000}',
               f'INJECTORS={injectors}', 'API=DBBENCH' if mixgraph else 'API=YCSB',
               'WITH_DBBENCH=1' if injectors == 12 or cache == 64 or fig11 else 'WITH_DBBENCH=0',
               'FIG11=1' if fig11 else 'FIG11=']
    print(f'{dest.name}/{name}', flush=True)
    subprocess.run(['make', '-s', '-j4', 'main', *options], cwd=src, check=True)
    (src / 'main').replace(dest / name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', default=UPSTREAM, help='KVell Git URL or local repository')
    args = parser.parse_args()
    source = str(Path(args.source).resolve()) if Path(args.source).is_dir() else args.source

    deps = ROOT / 'deps'
    deps.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=deps) as tmp:
        src = Path(tmp) / 'src'
        subprocess.run(['git', 'init', '-q', str(src)], check=True)
        subprocess.run(['git', 'fetch', '-q', '--depth=1', '--', source, REVISION], cwd=src, check=True)
        subprocess.run(['git', 'checkout', '-q', '--detach', REVISION], cwd=src, check=True)
        subprocess.run(['git', 'apply', str(ROOT / 'kvell.patch')], cwd=src, check=True)

        figures = Path(tmp) / 'fig5_10'
        datasets = Path(tmp) / 'fig11'
        figures.mkdir()
        datasets.mkdir()

        # At 64 GiB the A/B/C builds switch to the DBBench workload API layout.
        for cache in CACHES:
            if cache == 64:
                subprocess.run(['make', '-s', 'clean'], cwd=src, check=True)
            for workload in 'ABC':
                for dist in ('Zipf', 'Unif'):
                    build(src, figures, cache, workload, dist)
        for cache in CACHES:
            for dist in ('Zipf', 'Unif'):
                build(src, figures, cache, 'E', dist)
            build(src, figures, cache, 'DBBENCH')
        for keys in (20, 40, 60, 80, 100):
            for workload in 'AC':
                build(src, datasets, 8, workload, keys=keys, fig11=True)

        for group in (figures, datasets):
            dest = deps / group.name
            dest.mkdir(exist_ok=True)
            for binary in group.iterdir():
                binary.replace(dest / binary.name)


if __name__ == '__main__':
    main()
