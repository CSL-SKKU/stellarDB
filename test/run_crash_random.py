#!/usr/bin/env python3
"""Check recovery after killing the engine with writes in flight."""
import argparse
from collections import Counter
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import random
import select
import shlex
import shutil
import signal
import struct
import subprocess
import sys
import time
import zlib

from check_recovery_layout import inspect_layout


ROOT = Path(__file__).resolve().parents[1]
VALUE_SIZE = 96
MAGIC = b"STLRCR01"
EVENT_NAMES = ("split_completed", "rebalance_completed", "prune_completed", "reinsertion_published")


def make_value(key, version, seed=1):
    header = struct.pack("<8sQQ", MAGIC, key, version)
    filler = hashlib.shake_256(struct.pack("<Q", seed) + header).digest(68)
    body = header + filler
    return body + struct.pack("<I", zlib.crc32(body))


def validate_value(key, value):
    if value is None:
        return
    if len(value) != VALUE_SIZE:
        raise AssertionError("invalid value length for key {}".format(key))
    magic, stored_key, version = struct.unpack("<8sQQ", value[:24])
    if magic != MAGIC or stored_key != key or not version:
        raise AssertionError("invalid value identity for key {}".format(key))
    if zlib.crc32(value[:-4]) != struct.unpack("<I", value[-4:])[0]:
        raise AssertionError("checksum mismatch for key {}".format(key))


class Oracle:
    def __init__(self):
        self.expected = {}
        self.pending = {}
        self.busy = {}

    def begin(self, request_id, key, value):
        if request_id in self.pending or key in self.busy:
            raise AssertionError("more than one unresolved mutation per key/id")
        validate_value(key, value)
        self.pending[request_id] = (key, value)
        self.busy[key] = request_id

    def ack(self, request_id):
        key, value = self.pending.pop(request_id)
        del self.busy[key]
        self.expected[key] = value

    def observe(self, key, value, reconcile=False):
        validate_value(key, value)
        allowed = [self.expected.get(key)]
        pending_id = self.busy.get(key)
        if reconcile and pending_id is not None:
            allowed.append(self.pending[pending_id][1])
        if value not in allowed:
            raise AssertionError("unexpected recovered state for key {}".format(key))
        if reconcile and pending_id is not None:
            del self.pending[pending_id]
            del self.busy[key]
            self.expected[key] = value


class Journal:
    # path=None disables the journal: every call becomes a no-op.
    def __init__(self, path):
        self.file = path.open("x", encoding="utf-8") if path is not None else None

    def append(self, event, sync=True, **fields):
        if self.file is None:
            return
        fields.update(event=event, monotonic_ns=time.monotonic_ns())
        self.file.write(json.dumps(fields, sort_keys=True) + "\n")
        self.file.flush()
        if sync:
            os.fsync(self.file.fileno())

    def sync(self):
        if self.file is None:
            return
        self.file.flush()
        os.fsync(self.file.fileno())

    def close(self):
        if self.file is not None:
            self.file.close()


class Engine:
    def __init__(self, args, directory, mode, serial, journal, maintenance="off"):
        self.journal = journal
        self.serial = serial
        self.maintenance = maintenance
        self.timeout = args.timeout
        self.buffer = b""
        self.process = None
        self.log = (args.out / "engine-{:04d}.log".format(serial)).open("xb")
        self.events = (args.out / "events-{:04d}.bin".format(serial)).open("x+b")
        self.events.truncate(8 * len(EVENT_NAMES))
        self.startup_events = dict.fromkeys(EVENT_NAMES, 0)
        self.event_delta = dict.fromkeys(EVENT_NAMES, 0)
        self.reply_fd, child_reply_fd = os.pipe()
        command = [str(args.binary), "--mode", mode, "--directory", str(directory),
                   "--reply-fd", str(child_reply_fd), "--segment-size", str(args.segment_size),
                   "--workers", str(args.workers), "--distributors", str(args.distributors),
                   "--maintenance", maintenance, "--events-fd", str(self.events.fileno())]
        for name in ("rebalance_threshold", "prune_threshold", "reins_multiplier", "maintenance_ms"):
            if hasattr(args, name):
                command.extend(("--" + name.replace("_", "-"), str(getattr(args, name))))
        journal.append("start", serial=serial, maintenance=maintenance, command=command)
        started = time.monotonic()
        try:
            try:
                self.process = subprocess.Popen(
                    command, cwd=ROOT, stdin=subprocess.PIPE, bufsize=0,
                    stdout=self.log, stderr=subprocess.STDOUT,
                    pass_fds=(child_reply_fd, self.events.fileno()))
            finally:
                os.close(child_reply_fd)
            os.set_blocking(self.process.stdin.fileno(), False)
            os.set_blocking(self.reply_fd, False)
            ready = self.receive().split()
            if len(ready) != 4 or ready[:2] != ["READY", "1"]:
                raise AssertionError("invalid engine readiness response")
            self.open_seconds = time.monotonic() - started
            self.entries, self.nodes = map(int, ready[2:])
            self.startup_events = self.read_events()
            journal.append("ready", serial=serial, entries=self.entries,
                           nodes=self.nodes, open_seconds=self.open_seconds,
                           startup_events=self.startup_events)
        except BaseException:
            self.abort()
            raise

    def send(self, line):
        data = memoryview((line + "\n").encode("ascii"))
        fd = self.process.stdin.fileno()
        deadline = time.monotonic() + self.timeout
        while data:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([], [fd], [], remaining)[1]:
                raise TimeoutError("engine command pipe timeout")
            try:
                written = os.write(fd, data)
            except BlockingIOError:
                continue
            if written == 0:
                raise RuntimeError("engine command pipe made no write progress")
            data = data[written:]

    def receive(self, allow_eof=False):
        deadline = time.monotonic() + self.timeout
        while b"\n" not in self.buffer:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([self.reply_fd], [], [], remaining)[0]:
                raise TimeoutError("engine response timeout")
            try:
                chunk = os.read(self.reply_fd, 4096)
            except BlockingIOError:
                continue
            if not chunk:
                if allow_eof:
                    if self.buffer:
                        self.journal.append("truncated_response", data=self.buffer.hex())
                    self.buffer = b""
                    return None
                raise RuntimeError("engine reply pipe closed (exit status {}); see {}".format(
                    self.process.poll(), self.log.name))
            self.buffer += chunk
            if len(self.buffer) > 65536:
                raise RuntimeError("oversized engine response")
        line, self.buffer = self.buffer.split(b"\n", 1)
        return line.decode("ascii")

    def stop(self, request_id):
        self.send("STOP {}".format(request_id))
        if self.receive() != "BYE {}".format(request_id):
            raise AssertionError("invalid STOP response")
        status = self.process.wait(timeout=self.timeout)
        self.journal.append("orderly_exit", status=status)
        if status != 0:
            raise RuntimeError("engine failed during orderly exit")
        self.finish_events("orderly")
        self.close()

    def kill(self):
        if self.process.poll() is not None:
            raise RuntimeError("engine exited before the scheduled SIGKILL")
        # Do not wait for a journal fsync here: it would give outstanding I/O
        # time to finish before the requested crash. The controller survives.
        self.kill_requested_ns = time.monotonic_ns()
        self.process.kill()
        self.journal.append("kill_requested", pid=self.process.pid,
                            requested_ns=self.kill_requested_ns)
        status = self.process.wait(timeout=self.timeout)
        self.journal.append("killed", status=status)
        if status != -signal.SIGKILL:
            raise RuntimeError("engine did not terminate from the injected SIGKILL")
        # Even after death, complete ACK frames already in the pipe count.
        responses = []
        while True:
            line = self.receive(allow_eof=True)
            if line is None:
                break
            responses.append(line)
        self.finish_events("sigkill")
        self.close()
        return responses

    def read_events(self):
        return dict(zip(EVENT_NAMES, struct.unpack("=4Q", os.pread(self.events.fileno(), 32, 0))))

    def finish_events(self, exit_kind):
        final = self.read_events()
        self.event_delta = {name: final[name] - self.startup_events[name] for name in EVENT_NAMES}
        self.journal.append("engine_events", serial=self.serial, maintenance=self.maintenance,
                            exit_kind=exit_kind, startup=self.startup_events,
                            after_ready=self.event_delta, final=final)

    def close(self):
        if self.reply_fd is not None:
            os.close(self.reply_fd)
            self.reply_fd = None
        if self.process is not None and self.process.stdin is not None:
            self.process.stdin.close()
        self.log.close()
        self.events.close()

    def abort(self):
        if self.process is not None and self.process.poll() is None:
            self.process.kill()
            self.process.wait(timeout=self.timeout)
        self.close()


def git(*arguments):
    # Anonymous source archives have no Git metadata; never use a parent repo.
    if not (ROOT / ".git").exists():
        return "unavailable (source archive)" if arguments == ("rev-parse", "HEAD") else ""
    return subprocess.check_output(["git", *arguments], cwd=ROOT, text=True).strip()


def save_provenance(args, save_scripts=True):
    config = {key: str(value) if isinstance(value, Path) else value
              for key, value in vars(args).items()}
    config.update(slot_size=128, value_size=VALUE_SIZE, page_cache_size=33554432,
                  maintenance=args.maintenance, profile=args.profile,
                  build_command="make -B -j4 test/test_crash_recovery",
                  git_revision=git("rev-parse", "HEAD"), branch=git("branch", "--show-current"),
                  git_status=git("status", "--porcelain"),
                  binary_sha256=hashlib.sha256(args.binary.read_bytes()).hexdigest(),
                  python=sys.version, command=[sys.executable, *sys.argv])
    (args.out / "config.json").write_text(json.dumps(config, indent=2) + "\n")
    (args.out / "revision.txt").write_text(config["git_revision"] + "\n" + config["git_status"] + "\n")
    (args.out / "command.txt").write_text(shlex.join(config["command"]) + "\n")
    (args.out / "changes.patch").write_text(git("diff", "--binary") + "\n")
    (args.out / "report.config").write_text(
        "# Correctness test: benchmark reporting is unused.\nall=false\n")
    if save_scripts:
        source = args.out / "source"
        source.mkdir()
        for name in ("crash_recovery.c", "run_crash_random.py", "check_recovery_layout.py"):
            shutil.copy2(ROOT / "test" / name, source / name)


class Campaign:
    def __init__(self, args, save_scripts=True):
        self.args = args
        self.args.out.mkdir(parents=True, exist_ok=False)
        save_provenance(args, save_scripts=save_scripts)
        self.journal = Journal(args.out / "oracle.jsonl" if args.journal else None)
        self.oracle = Oracle()
        self.rng = random.Random(args.seed)
        self.engine = None
        self.serial = 0
        self.rid = 0
        self.acks = 0
        self.next_key = args.keys + 3
        self.mutable_keys = list(range(1, args.keys + 1))
        self.rows = []
        self.workload_counts = Counter()

    def start(self, mode, maintenance="off"):
        self.engine = Engine(self.args, self.args.out / "db", mode, self.serial, self.journal, maintenance)
        self.serial += 1

    def request_id(self):
        self.rid += 1
        return self.rid

    def dispatch(self, operations, phase):
        requests = {}
        keys = set()
        for op, key in operations:
            if key in keys:
                raise AssertionError("batch repeats a key")
            keys.add(key)
            rid = self.request_id()
            value = make_value(key, rid, self.args.seed) if op in ("ADD", "PUT") else None
            requests[rid] = (op, key, value)
            if op != "GET":
                self.oracle.begin(rid, key, value)
            self.journal.append("request" if op == "GET" else "intent", sync=False,
                                request_id=rid, operation=op, key=key, phase=phase,
                                value=None if value is None else value.hex())
            if phase == "workload":
                self.workload_counts[op] += 1
        # Every intent is in the external log before any batch request is sent.
        self.journal.sync()
        for rid, (op, key, value) in requests.items():
            command = "{} {} {}".format(op, rid, key)
            if value is not None:
                command += " " + value.hex()
            self.engine.send(command)
        self.last_dispatch_ns = time.monotonic_ns()
        return requests

    def consume(self, line, requests, phase, reconcile=False, outcomes=None):
        fields = line.split()
        if len(fields) < 2:
            raise AssertionError("invalid response: " + line)
        rid = int(fields[1])
        if rid not in requests:
            raise AssertionError("unexpected or duplicate response: " + line)
        op, key, expected_value = requests.pop(rid)
        if op != "GET":
            if fields != ["ACK", str(rid)]:
                raise AssertionError("invalid mutation response: " + line)
            self.journal.append("ack", sync=False, request_id=rid, phase=phase)
            self.oracle.ack(rid)
            self.acks += 1
            return
        if fields == ["NOT_FOUND", str(rid)]:
            actual = None
        elif len(fields) == 4 and fields[:3] == ["VALUE", str(rid), str(key)]:
            actual = bytes.fromhex(fields[3])
        else:
            raise AssertionError("invalid read response: " + line)
        self.journal.append("read_result", sync=False, request_id=rid, key=key,
                            phase=phase, value=None if actual is None else actual.hex())
        pending_id = self.oracle.busy.get(key)
        previous = self.oracle.expected.get(key)
        pending_value = self.oracle.pending[pending_id][1] if pending_id is not None else None
        self.oracle.observe(key, actual, reconcile=reconcile)
        if reconcile and pending_id is not None:
            outcome = ("unchanged" if previous == pending_value else
                       "previous" if actual == previous else "pending")
            outcomes[outcome] += 1
            self.journal.append("reconciled", sync=False, request_id=pending_id, key=key,
                                outcome=outcome, value=None if actual is None else actual.hex())

    def await_batch(self, requests, phase, reconcile=False, outcomes=None):
        while requests:
            self.consume(self.engine.receive(), requests, phase, reconcile, outcomes)
        # ACKs are synced before the next batch can change any of these keys.
        self.journal.sync()

    def verify(self, cycle, details):
        if self.engine.maintenance != "off":
            raise AssertionError("verification must not run maintenance")
        layout = inspect_layout(self.args.out / "db")
        if layout["reachable_slabs"] != self.engine.nodes:
            raise AssertionError("recovered node count differs from persisted history")
        (self.args.out / "layout-{:04d}.json".format(cycle)).write_text(json.dumps(layout, indent=2) + "\n")
        self.journal.append("layout_checked", cycle=cycle, **layout)
        began = time.monotonic()
        outcomes = Counter(previous=0, pending=0, unchanged=0)
        checked = 0
        for first in range(1, self.next_key, self.args.window):
            keys = range(first, min(first + self.args.window, self.next_key))
            requests = self.dispatch([("GET", key) for key in keys], "verify")
            checked += len(requests)
            self.await_batch(requests, "verify", reconcile=True, outcomes=outcomes)
        if self.oracle.pending:
            raise AssertionError("verification missed unresolved mutations")
        if sum(outcomes.values()) != details["unresolved_mutations"]:
            raise AssertionError("unresolved mutation accounting mismatch")
        row = dict(cycle=cycle, kind="orderly" if cycle == 0 else "random_pending_batch",
                   open_seconds=self.engine.open_seconds, verify_seconds=time.monotonic() - began,
                   keys_checked=checked, acknowledged_mutations=self.acks,
                   nodes_after_open=self.engine.nodes, violations=0, status="passed",
                   **details, recovered_previous=outcomes["previous"],
                   recovered_pending=outcomes["pending"], recovered_unchanged=outcomes["unchanged"])
        self.rows.append(row)
        self.journal.append("verified", **row)
        with (self.args.out / "run.csv").open("w", newline="") as output:
            writer = csv.DictWriter(output, fieldnames=list(row))
            writer.writeheader()
            writer.writerows(self.rows)
        print("cycle {}: {} keys checked; {} unresolved mutations reconciled; {} slabs".format(
            cycle, checked, details["unresolved_mutations"], self.engine.nodes), flush=True)

    def operations(self):
        operations, used = [], set()
        while len(operations) < self.args.window:
            choice = self.rng.randrange(100)
            if choice < 20:
                op, key = "ADD", self.next_key
                self.next_key += 1
                self.mutable_keys.append(key)
            else:
                op = "PUT" if choice < 60 else "DELETE" if choice < 80 else "GET"
                key = self.rng.choice(self.mutable_keys)
                if key in used:
                    continue
            used.add(key)
            operations.append((op, key))
        return operations

    def prepare_maintenance(self):
        # Leave a hot prefix behind in ancestors while overwriting the rest.
        # Tombstones and live values both participate in later structural work.
        hot = min(128, self.args.keys // 4)
        for _ in range(self.args.prepare_passes):
            for first in range(hot + 1, self.args.keys + 1, self.args.window):
                keys = range(first, min(first + self.args.window, self.args.keys + 1))
                operations = [("DELETE" if key % 10 == 0 else "PUT", key) for key in keys]
                self.await_batch(self.dispatch(operations, "prepare"), "prepare")
        for _ in range(self.args.hot_read_passes):
            for first in range(1, hot + 1, self.args.window):
                keys = range(first, min(first + self.args.window, hot + 1))
                self.await_batch(self.dispatch([("GET", key) for key in keys], "hot_reads"), "hot_reads")

    def run(self):
        try:
            self.start("create")
            initial_keys = list(range(1, self.args.keys + 1))
            self.rng.shuffle(initial_keys)
            for first in range(0, len(initial_keys), self.args.window):
                requests = self.dispatch([("ADD", key) for key in initial_keys[first:first + self.args.window]], "load")
                self.await_batch(requests, "load")
            self.engine.stop(self.request_id())
            self.engine = None
            # Keep each pre-recovery image only until its verification passes,
            # so a failure leaves exactly the image that reproduces it.
            snapshot = self.args.out / "before-orderly-reopen"
            shutil.copytree(self.args.out / "db", snapshot)
            self.start("open")
            self.verify(0, dict(batches_before_kill=0, issued_at_kill=0, mutations_at_kill=0,
                                acks_collected_after_kill=0, unresolved_mutations=0,
                                planned_delay_s=0, actual_delay_s=0, **dict.fromkeys(EVENT_NAMES, 0)))
            shutil.rmtree(snapshot)
            for cycle in range(1, self.args.cycles + 1):
                if self.args.maintenance != "off":
                    self.engine.stop(self.request_id())
                    self.engine = None
                    self.start("open", self.args.maintenance)
                    self.prepare_maintenance()
                batches = self.rng.randint(self.args.min_batches, self.args.max_batches)
                for _ in range(batches):
                    self.await_batch(self.dispatch(self.operations(), "workload"), "workload")
                # Half of the cycles kill immediately; the rest sample a delay.
                delay = 0 if cycle % 2 else self.rng.uniform(0, self.args.max_kill_delay_ms / 1000)
                requests = self.dispatch(self.operations(), "workload")
                issued = len(requests)
                mutations = len(self.oracle.pending)
                if delay:
                    time.sleep(delay)
                before_acks = self.acks
                responses = self.engine.kill()
                actual_delay = (self.engine.kill_requested_ns - self.last_dispatch_ns) / 1e9
                for line in responses:
                    self.consume(line, requests, "crash_tail")
                self.journal.append("crash_pending", cycle=cycle,
                                    request_ids=sorted(self.oracle.pending),
                                    unanswered_reads=sum(op == "GET" for op, _, _ in requests.values()))
                details = dict(batches_before_kill=batches, issued_at_kill=issued,
                               mutations_at_kill=mutations, acks_collected_after_kill=self.acks - before_acks,
                               unresolved_mutations=len(self.oracle.pending), planned_delay_s=delay,
                               actual_delay_s=actual_delay, **self.engine.event_delta)
                self.engine = None
                snapshot = self.args.out / "before-recovery-{:04d}".format(cycle)
                shutil.copytree(self.args.out / "db", snapshot)
                self.start("open")
                self.verify(cycle, details)
                shutil.rmtree(snapshot)
            self.engine.stop(self.request_id())
            self.engine = None
            pending_cycles = sum(row["unresolved_mutations"] > 0 for row in self.rows)
            events = {name: sum(row[name] for row in self.rows) for name in EVENT_NAMES}
            required = {"off": (), "rebal": ("rebalance_completed",),
                        "prune": ("prune_completed",), "reins": ("reinsertion_published",),
                        "all": EVENT_NAMES}[self.args.maintenance]
            missing = [name for name in required if events[name] == 0]
            summary = dict(status="passed" if pending_cycles and not missing else "inconclusive",
                           completed_crash_cycles=self.args.cycles,
                           cycles_with_unresolved_mutations=pending_cycles,
                           unresolved_mutations=sum(row["unresolved_mutations"] for row in self.rows),
                           acknowledged_mutations=self.acks, workload_operations=dict(self.workload_counts),
                           recovered_keys_checked=sum(row["keys_checked"] for row in self.rows),
                           recovered_previous=sum(row["recovered_previous"] for row in self.rows),
                           recovered_pending=sum(row["recovered_pending"] for row in self.rows),
                           recovered_unchanged=sum(row["recovered_unchanged"] for row in self.rows),
                           violations=0, maintenance=self.args.maintenance,
                           events_in_killed_workloads=events, missing_event_coverage=missing,
                           layout_checks=len(self.rows),
                           coverage="mixed operations; seeded crash batches/delays; full recovery readback and disk history checks")
            (self.args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
            self.journal.append("finished", **summary)
            if not pending_cycles or missing:
                print("INCONCLUSIVE: unresolved cycles={}, missing events={}".format(pending_cycles, missing),
                      file=sys.stderr)
                return 2
            return 0
        except BaseException as error:
            failure = dict(status="failed", error_type=type(error).__name__, error=str(error),
                           completed_crash_cycles=max(0, len(self.rows) - 1),
                           last_request_id=self.rid, acknowledged_mutations=self.acks,
                           unresolved_mutations=len(self.oracle.pending))
            (self.args.out / "failure.json").write_text(json.dumps(failure, indent=2) + "\n")
            self.journal.append("failure", **failure)
            print("STOPPED: {} (evidence: {})".format(error, self.args.out), file=sys.stderr)
            return 1
        finally:
            if self.engine is not None:
                self.engine.abort()
            self.journal.close()


def main(argv=None, save_scripts=True):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--binary", type=Path, default=ROOT / "test/test_crash_recovery")
    parser.add_argument("--keys", type=int, default=10000)
    parser.add_argument("--cycles", type=int, default=50)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--segment-size", type=int, default=128 * 1024)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--distributors", type=int, default=2)
    parser.add_argument("--timeout", type=float, default=60)
    parser.add_argument("--window", type=int, default=16)
    parser.add_argument("--min-batches", type=int, default=2)
    parser.add_argument("--max-batches", type=int, default=20)
    parser.add_argument("--max-kill-delay-ms", type=float, default=1)
    parser.add_argument("--maintenance", choices=("off", "rebal", "prune", "reins", "all"), default="off")
    parser.add_argument("--rebalance-threshold", type=float, default=0.5)
    parser.add_argument("--prune-threshold", type=float, default=0.01)
    parser.add_argument("--reins-multiplier", type=float, default=0)
    parser.add_argument("--maintenance-ms", type=int, default=10)
    parser.add_argument("--prepare-passes", type=int, default=2)
    parser.add_argument("--hot-read-passes", type=int, default=8)
    parser.add_argument("--journal", action="store_true",
                        help="write oracle.jsonl (about 0.4-0.5 KB per key per load or verify pass)")
    args = parser.parse_args(argv)
    args.out, args.binary = args.out.resolve(), args.binary.resolve()
    args.profile = "mixed-random-pending-batch" if args.maintenance == "off" else "maintenance-random-pending-batch"
    if not 1 <= args.window <= 64 or args.keys < args.window or args.cycles < 1:
        parser.error("require 1 <= window <= 64, keys >= window, cycles >= 1")
    if args.min_batches < 1 or args.max_batches < args.min_batches or args.max_kill_delay_ms < 0:
        parser.error("invalid batch count or kill delay")
    if args.timeout <= 0 or not 0 <= args.seed < 2**64 or not args.binary.is_file():
        parser.error("invalid timeout, seed or binary path")
    if (not all(math.isfinite(x) for x in (args.rebalance_threshold, args.prune_threshold, args.reins_multiplier))
            or args.rebalance_threshold < 0 or not 0 < args.prune_threshold < 1 or args.reins_multiplier < 0
            or args.maintenance_ms < 1 or args.prepare_passes < 0 or args.hot_read_passes < 0):
        parser.error("invalid maintenance configuration")
    return Campaign(args, save_scripts=save_scripts).run()


if __name__ == "__main__":
    sys.exit(main())
