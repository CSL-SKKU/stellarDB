#!/usr/bin/env bash
set -euo pipefail

read -r device mount_dir < <(python3 "$(dirname -- "$0")/../common_tools/storage.py")
readonly swap_file="$mount_dir/swap.img"
if [[ $EUID -ne 0 || $# -gt 1 || ( $# -eq 1 && $1 != --nodiscard ) ]]; then
    echo 'Usage: sudo bash reset.sh [--nodiscard]' >&2
    exit 1
fi
exec 9>/run/lock/stellardb-ssd-reset.lock
flock -n 9
findmnt -n --source "$device" --mountpoint "$mount_dir" >/dev/null
if awk -v target="$swap_file" '$1 == target { found = 1 } END { exit !found }' /proc/swaps; then
    swapoff "$swap_file"
fi
umount -- "$mount_dir"
format_options=lazy_itable_init=0,lazy_journal_init=0
if [[ ${1:-} == --nodiscard ]]; then
    format_options+=,nodiscard
fi
mkfs.ext4 -F -E "$format_options" "$device"
mount -- "$device" "$mount_dir"
install -m 600 /dev/null "$swap_file"
dd if=/dev/zero of="$swap_file" bs=1M count=8192 conv=fsync
mkswap "$swap_file"
swapon "$swap_file"
