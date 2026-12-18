#!/usr/bin/env python3
"""Validate the on-disk history tree while writes and maintenance are stopped."""
import argparse
import json
from pathlib import Path
import struct


PAGE = 4096
HEADER = struct.Struct("=6Q")
MAGIC = 0x3152414C4C455453


def inspect_layout(directory, allow_orphans=False):
    root_text = (directory / "ROOT").read_text(encoding="ascii").strip()
    if not root_text.isdecimal() or int(root_text) == 0:
        raise ValueError("invalid ROOT")
    root = int(root_text)
    headers, names, invalid = {}, {}, {}
    for path in sorted(directory.glob("slab-*")):
        if path.is_symlink() or not path.is_file():
            raise ValueError("slab candidate is not a regular file: " + path.name)
        size = path.stat().st_size
        if size < 2 * PAGE or size % PAGE:
            invalid[path.name] = "invalid size"
            continue
        with path.open("rb") as source:
            source.seek(size - PAGE)
            page = source.read(PAGE)
        if len(page) != PAGE:
            raise ValueError("short header read: " + path.name)
        magic, identity, pivot, level, left, right = HEADER.unpack_from(page)
        if magic != MAGIC or identity == 0:
            invalid[path.name] = "invalid header"
            continue
        if identity in headers:
            raise ValueError("duplicate slab ID {}".format(identity))
        headers[identity] = (pivot, left, right)
        names[identity] = path.name
    seen = set()
    history_depth = 0
    stack = [(root, 0)]
    while stack:
        identity, depth = stack.pop()
        if identity in seen:
            raise ValueError("cycle or multiply referenced slab {}".format(identity))
        if identity not in headers:
            raise ValueError("reachable slab {} has no valid header".format(identity))
        seen.add(identity)
        history_depth = max(history_depth, depth)
        _, left, right = headers[identity]
        if bool(left) != bool(right):
            raise ValueError("slab {} has exactly one child".format(identity))
        if left:
            stack.extend(((right, depth + 1), (left, depth + 1)))
    # Iterative traversal also supports deeply skewed histories.
    order, stack = [], [(root, False)]
    while stack:
        identity, emit = stack.pop()
        _, left, right = headers[identity]
        if emit:
            order.append(identity)
        else:
            if right:
                stack.append((right, False))
            stack.append((identity, True))
            if left:
                stack.append((left, False))
    pivots = []
    for position, identity in enumerate(order):
        pivot, left, _ = headers[identity]
        if bool(left) != bool(position % 2):
            raise ValueError("history in-order does not alternate leaves and internal nodes")
        if left:
            pivots.append(pivot)
    if any(a >= b for a, b in zip(pivots, pivots[1:])):
        raise ValueError("history pivots are not strictly increasing in-order")
    orphans = sorted(names[identity] for identity in headers if identity not in seen)
    if not allow_orphans and (orphans or invalid):
        raise ValueError("unreclaimed slab files: " + repr(dict(orphans=orphans, invalid=invalid)))
    return dict(status="passed", scope="persisted history metadata only", root=root,
                reachable_slabs=len(seen), internal_nodes=len(pivots),
                leaves=len(order) - len(pivots), history_depth=history_depth,
                orphan_files=orphans, invalid_files=invalid,
                reachable_ids=sorted(seen))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--allow-orphans", action="store_true", help="inspect a pre-recovery crash image")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = json.dumps(inspect_layout(args.directory, args.allow_orphans), indent=2) + "\n"
    if args.out:
        args.out.write_text(result)
    print(result, end="")
