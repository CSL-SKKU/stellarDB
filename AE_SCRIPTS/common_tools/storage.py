"""Shared paths for the Figure drivers and SSD reset scripts."""
import subprocess
from pathlib import Path

DEVICE = '/dev/nvme1n1'
MOUNT = Path('/scratch0')

STELLARDB = MOUNT / 'stellar'
ROCKSDB = MOUNT / 'rocksdb'
SPLINTERDB = MOUNT / 'splinter.db'

# The supplied KVell and Fig14 binaries do not accept a database path.
KVELL = Path('/scratch0/kvell')
INDEX_ONLY = Path('/scratch0/stellar')


def check_mount():
    cmd = ['findmnt', '-n', '--source', DEVICE, '--mountpoint', MOUNT]
    if subprocess.run(cmd, stdout=subprocess.DEVNULL).returncode:
        raise SystemExit(f'Expected {DEVICE} to be mounted at {MOUNT}.')


def check_database(path, fixed=None):
    if fixed is not None and path != fixed:
        raise ValueError(f'This benchmark requires {fixed}.')
    if path.parent != MOUNT or path.name in ('..', 'swap.img') or path.is_symlink():
        raise ValueError(f'Choose a database directly under {MOUNT}, excluding swap.img and symlinks.')


def check_inputs(paths):
    for path in paths:
        resolved = path.resolve()
        if resolved == MOUNT or MOUNT in resolved.parents:
            raise ValueError(f'Keep input and result paths outside {MOUNT}: {path}')


if __name__ == '__main__':
    print(DEVICE, MOUNT)
