import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent
UPSTREAM = 'https://github.com/brianfrankcooper/YCSB.git'
REVISION = 'ce3eb9ce51c84ee9e236998cdd2cefaeb96798a8'
ARCHIVE = 'ycsb-rocksdb-binding-0.18.0-SNAPSHOT.tar.gz'


def main():
    parser = argparse.ArgumentParser(description='Build the RocksDB YCSB binding and MixGraph JNI library.')
    parser.add_argument('--source', type=Path, help='Local YCSB Git repository')
    parser.add_argument('--offline', action='store_true', help='Use --source and cached Maven dependencies')
    args = parser.parse_args()
    if args.offline and not args.source:
        parser.error('--offline requires --source')
    source = str(args.source.resolve()) if args.source else UPSTREAM
    if os.environ.get('JAVA_HOME'):
        java = Path(os.environ['JAVA_HOME'])
    elif shutil.which('javac'):
        java = Path(shutil.which('javac')).resolve().parents[1]
    else:
        parser.error('Install a JDK or set JAVA_HOME')

    deps = ROOT / 'deps'
    deps.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=deps) as tmp:
        src = Path(tmp)
        subprocess.run(['git', 'init', '-q'], cwd=src, check=True)
        subprocess.run(['git', 'fetch', '-q', '--depth=1', '--', source, REVISION], cwd=src, check=True)
        subprocess.run(['git', 'checkout', '-q', '--detach', REVISION], cwd=src, check=True)
        subprocess.run(['git', 'apply', str(ROOT / 'ycsb.patch')], cwd=src, check=True)

        mvn = ['mvn', '-pl', 'site.ycsb:rocksdb-binding', '-am', '-Dmaven.test.skip=true',
               '-Dcheckstyle.skip=true', 'package']
        if args.offline:
            mvn.append('-o')
        subprocess.run(mvn, cwd=src, check=True, env=dict(os.environ, JAVA_HOME=str(java)))
        subprocess.run(['g++', '-fPIC', '-shared', '-I' + str(java / 'include'),
                        '-I' + str(java / 'include/linux'), './db_bench.cc', '-o', 'libMixGraph.so'],
                       cwd=src, check=True)
        for artifact in (src / 'rocksdb/target' / ARCHIVE, src / 'libMixGraph.so'):
            artifact.replace(deps / artifact.name)
            print(deps / artifact.name)


if __name__ == '__main__':
    main()
