import argparse
import gzip
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent
UPSTREAM = 'https://github.com/vmware/splinterdb.git'
REVISION = '1939a12a2502be0899158aa89f5e1da4d23bcd64'
LIBRARY = Path('build/release/lib/libsplinterdb.so')


def build_traces(tmp, traces):
    if traces.is_dir() and any(traces.iterdir()):
        return
    print('Generating SplinterDB traces (7.3 GiB)', flush=True)
    out = tmp / 'traces'
    out.mkdir()
    subprocess.run(['gcc', '-O2', '-ffp-contract=off', str(ROOT / 'ycsb.c'), '-lm',
                    '-o', str(tmp / 'ycsb')], check=True)
    with gzip.open(ROOT / 'my_mixgraph_small.gz') as src, (out / 'my_mixgraph_small').open('wb') as dst:
        shutil.copyfileobj(src, dst)
    (out / 'my_mixgraph_small.lc').write_text('5000000')
    subprocess.run([str(tmp / 'ycsb')], cwd=out, check=True)
    out.rename(traces)


def main():
    parser = argparse.ArgumentParser(description='Build SplinterDB and prepare the replay traces.')
    parser.add_argument('--source', type=Path, help='Local SplinterDB Git repository')
    args = parser.parse_args()
    source = str(args.source.resolve()) if args.source else UPSTREAM

    deps = ROOT / 'deps'
    deps.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=deps) as work:
        tmp = Path(work)
        src = tmp / 'src'
        subprocess.run(['git', 'init', '-q', str(src)], check=True)
        subprocess.run(['git', 'fetch', '-q', '--depth=1', '--', source, REVISION], cwd=src, check=True)
        subprocess.run(['git', 'checkout', '-q', '--detach', REVISION], cwd=src, check=True)
        subprocess.run(['git', 'apply', str(ROOT / 'splinterdb.patch')], cwd=src, check=True)
        subprocess.run(['make', '-j4', 'CC=gcc', 'LD=gcc', 'build/release/bin/driver_test'],
                       cwd=src, check=True)
        build_traces(tmp, deps / 'traces')
        (deps / LIBRARY).parent.mkdir(parents=True, exist_ok=True)
        (src / LIBRARY).replace(deps / LIBRARY)
        (src / 'build/release/bin/driver_test').replace(deps / 'driver_test')


if __name__ == '__main__':
    main()
