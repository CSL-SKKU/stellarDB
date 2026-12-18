#!/usr/bin/env bash
set -euo pipefail

read -r device mount_dir < <(python3 "$(dirname -- "$0")/storage.py")
readonly swap_file="$mount_dir/swap.img"

if [[ $# -ne 0 || $EUID -ne 0 ]]; then
    echo 'Run with sudo and no arguments.' >&2
    exit 1
fi

exec 9>/run/lock/stellardb-ssd-reset.lock
flock -n 9
findmnt -n --source "$device" --mountpoint "$mount_dir" >/dev/null
if awk -v target="$swap_file" '$1 == target { found = 1 } END { exit !found }' /proc/swaps; then
    swapoff "$swap_file"
fi
umount -- "$mount_dir"
mkfs.ext4 -F -E lazy_itable_init=0,lazy_journal_init=0 "$device"
mount -- "$device" "$mount_dir"
mkdir -p "$mount_dir/stellar"
chown "${SUDO_UID:-0}:${SUDO_GID:-0}" "$mount_dir/stellar"

install -m 600 /dev/null "$swap_file"
dd if=/dev/zero of="$swap_file" bs=1M count=8192 conv=fsync status=progress
mkswap "$swap_file"
swapon --priority 32767 "$swap_file"
swapon --show
