import csv
import errno
import hashlib
import json
import math
import os
from pathlib import Path
import pty
import random
import re
import select
import shlex
import signal
import statistics
import subprocess
import sys
import time

INIT = re.compile(r"\[\s*(\d+)ms\] Init found (\d+) elements")
RECOVERY_FIELDS = ("recovery_history_seconds", "recovery_stale_mark_seconds",
                   "recovery_init_seconds", "recovery_total_seconds")


def recovery_metrics(rows):
    if not rows:
        raise RuntimeError("missing official recovery report")
    try:
        values = {name: float(rows[0][name]) for name in RECOVERY_FIELDS}
        if any(not math.isfinite(v) or v < 0 for v in values.values()):
            raise ValueError("non-finite or negative time")
        if values["recovery_total_seconds"] <= 0:
            raise ValueError("missing total time")
        if abs(sum(values[name] for name in RECOVERY_FIELDS[:-1]) - values["recovery_total_seconds"]) > 1e-8:
            raise ValueError("history + stale + initialization does not equal total")
        if any(float(row[name]) != value for row in rows for name, value in values.items()):
            raise ValueError("startup times changed during workload")
    except (KeyError, TypeError, ValueError) as error:
        raise RuntimeError("invalid official recovery metrics; rebuild main with recovery reporting: " + str(error)) from error
    return values


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def database_size(directory):
    slabs = list(directory.glob("slab-*"))
    stats = [path.stat() for path in slabs]
    return dict(slab_files=len(slabs), logical_file_bytes=sum(s.st_size for s in stats),
                allocated_bytes=sum(s.st_blocks * 512 for s in stats))


class Campaign:
    def __init__(self, args):
        self.args = args
        self.process = None
        self.rows = []
        self.rng = random.Random(args.seed)
        args.out.mkdir(parents=True, exist_ok=False)
        args.database.mkdir(mode=0o700, parents=False, exist_ok=False)
        config = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()}
        config.update(oracle=False, kv_size=1024, segment_size=64 * 1024 * 1024,
                      maintenance="rebal=5,prune=0.3,reins=1,period_ms=500",
                      workload="YCSB A uniform; 50% reads, 50% updates; fixed key universe",
                      timing="official recovery_total_seconds around slab_workers_init",
                      recovery_timing_version=2,
                      history_timing="slab_workers_init entry through last local B-tree rebuild; includes headers, history/routing reconstruction, orphan cleanup and record scanning",
                      stale_timing="last index worker completion to last stale-mark worker completion; wall time, includes phase transition",
                      init_timing="last stale-mark completion through slab_workers_init return; repairs, cleanup and worker/page-cache initialization; entire initialization for a fresh DB",
                      timing_clock="recovery fields and controller: CLOCK_MONOTONIC; legacy Init log: gettimeofday",
                      startup_timing="process launch to observed START; includes Zipf initialization and post-load rebalance",
                      correctness_scope="recovered entry count and successful workload execution only; no value verification",
                      cache_policy="sync then drop_caches=3 before each post-SIGKILL reopen" if args.drop_caches else "no OS cache dropping",
                      kill_seed_scope="controller delays only; engine retains its normal random generator",
                      build_command="make -B -j4 main", command=[sys.executable, *sys.argv],
                      git_revision=self.git("rev-parse", "HEAD"), git_status=self.git("status", "--porcelain"),
                      binary_sha256=hashlib.sha256(args.binary.read_bytes()).hexdigest())
        write_json(args.out / "config.json", config)
        (args.out / "command.txt").write_text(shlex.join(config["command"]) + "\n")
        (args.out / "revision.txt").write_text(config["git_revision"] + "\n" + config["git_status"] + "\n")
        (args.out / "changes.patch").write_text(self.git("diff", "--binary") + "\n")
        (args.out / "report.config").write_text(
            "all=false\nthroughput_rps=true\nnodes=true\nrebalance_attempts=true\n"
            "reinsertion_attempts=true\npruning_successes=true\nmoving_updates=true\n" +
            "".join(name + "=true\n" for name in RECOVERY_FIELDS))
        self.journal = (args.out / "events.jsonl").open("x")

    def git(self, *args):
        if not (self.args.repo / ".git").exists():
            return "unavailable (source archive)" if args == ("rev-parse", "HEAD") else ""
        return subprocess.check_output(["git", *args], cwd=self.args.repo, text=True).strip()

    def event(self, kind, **fields):
        self.journal.write(json.dumps(dict(event=kind, monotonic_ns=time.monotonic_ns(), **fields)) + "\n")
        self.journal.flush()
        os.fsync(self.journal.fileno())

    def command(self, serial, load=False, final=False):
        a = self.args
        return [str(a.binary), "--directory", str(a.database), "--items", str(a.keys),
                "--kv-size", "1024", "--max-file-size", str(64 * 1024 * 1024),
                "--page-cache-size", str(a.page_cache_size), "--insert-mode", "random",
                "--bench", "ycsb_c_uniform" if load or final else "ycsb_a_uniform",
                "--requests", str(1 if load else 10000 if final else a.requests),
                "-R5", "-p", "0.3", "-r1", "--maintenance-period-ms", "500",
                "--config-report", str(a.out / "report.config"),
                "--report-out", str(a.out / "report-{:02d}.csv".format(serial)),
                "--timeseries", "1", "1", str(a.workers), str(a.distributors)]

    def drop_caches(self, serial):
        self.event("cache_drop_start", serial=serial)
        os.sync()
        Path("/proc/sys/vm/drop_caches").write_text("3\n")
        self.event("cache_drop_complete", serial=serial)

    def run_process(self, serial, load=False, final=False, after_crash=False):
        if not load and not (self.args.database / "ROOT").is_file():
            raise RuntimeError("existing DB lost ROOT; refusing automatic creation")
        before = database_size(self.args.database)
        command = self.command(serial, load, final)
        write_json(self.args.out / "command-{:02d}.json".format(serial), command)
        if after_crash and self.args.drop_caches:
            self.drop_caches(serial)
        self.event("start", serial=serial, command=command, database_before=before)
        master, slave = pty.openpty()
        began = time.monotonic()
        delay = self.rng.uniform(self.args.min_kill_seconds, self.args.max_kill_seconds)
        ready = recovery_ms = entries = None
        deadline = began + self.args.timeout
        buffer = b""
        killed = ended = False
        actual_delay = None
        try:
            try:
                self.process = subprocess.Popen(command, cwd=self.args.repo, stdin=subprocess.DEVNULL,
                                                stdout=slave, stderr=slave, close_fds=True)
            finally:
                os.close(slave)
            os.set_blocking(master, False)
            with (self.args.out / "engine-{:02d}.log".format(serial)).open("xb") as log:
                while True:
                    now = time.monotonic()
                    if now > deadline:
                        raise TimeoutError("official main exceeded process timeout")
                    if ready is not None and not (load or final or killed) and now - ready >= delay:
                        if self.process.poll() is not None:
                            raise RuntimeError("workload finished before requested SIGKILL")
                        actual_delay = time.monotonic() - ready
                        self.process.kill()
                        killed = True
                        self.event("kill_requested", serial=serial, pid=self.process.pid,
                                   planned_seconds=delay, actual_seconds=actual_delay)
                    if not select.select([master], [], [], 0.05)[0]:
                        continue
                    try:
                        data = os.read(master, 65536)
                    except OSError as error:
                        if error.errno != errno.EIO:
                            raise
                        data = b""
                    if not data:
                        break
                    log.write(data)
                    log.flush()
                    buffer += data
                    while b"\n" in buffer:
                        raw, buffer = buffer.split(b"\n", 1)
                        line = raw.decode(errors="replace").strip()
                        found = INIT.search(line)
                        if found:
                            recovery_ms, entries = map(int, found.groups())
                            if not load and entries != self.args.keys:
                                raise RuntimeError("recovered entry count {} != {}".format(entries, self.args.keys))
                            self.event("init_complete", serial=serial, milliseconds=recovery_ms, entries=entries)
                            print("process {}: engine recovery {} ms, {} entries".format(serial, recovery_ms, entries), flush=True)
                        if line == "START":
                            if recovery_ms is None or ready is not None:
                                raise RuntimeError("unexpected workload-start sequence")
                            ready = time.monotonic()
                            self.event("workload_start", serial=serial, startup_seconds=ready - began)
                            print("process {}: workload started".format(serial), flush=True)
                        if line == "END":
                            ended = True
            status = self.process.wait(timeout=30)
            expected = 0 if load or final else -signal.SIGKILL
            if status != expected or ready is None or ((load or final) and not ended):
                raise RuntimeError("unexpected exit {} (expected {}), START={}, END={}".format(status, expected, ready is not None, ended))
            if not (load or final) and not killed:
                raise RuntimeError("missing injected crash")
            report = self.args.out / "report-{:02d}.csv".format(serial)
            report_lines = report.read_text().splitlines(keepends=True)
            if report_lines and not report_lines[-1].endswith("\n"):
                self.event("truncated_report_row", serial=serial, data=report_lines.pop())
            report_rows = list(csv.DictReader(report_lines))
            if not report_rows or not any(float(r["throughput_rps"] or 0) > 0 for r in report_rows):
                raise RuntimeError("official report shows no completed workload requests")
            phases = recovery_metrics(report_rows)
            result = dict(serial=serial, recovery_seconds=phases["recovery_total_seconds"],
                          **phases, init_log_seconds=recovery_ms / 1000,
                          startup_seconds=ready - began, recovered_entries=entries, exit_status=status,
                          planned_workload_seconds=0 if load or final else delay,
                          actual_workload_seconds=actual_delay, database_before=before,
                          last_report=report_rows[-1])
            self.event("process_finished", **result)
            return result
        finally:
            if self.process is not None and self.process.poll() is None:
                self.process.kill()
                self.process.wait(timeout=30)
            self.process = None
            os.close(master)

    def run(self):
        try:
            self.run_process(0, load=True)
            previous = self.run_process(1)
            for cycle in range(1, self.args.cycles + 1):
                result = self.run_process(cycle + 1, final=cycle == self.args.cycles, after_crash=True)
                row = dict(cycle=cycle, recovery_seconds=result["recovery_seconds"],
                           **{field: result[field] for field in RECOVERY_FIELDS},
                           cache_dropped=self.args.drop_caches,
                           startup_seconds=result["startup_seconds"], recovered_entries=result["recovered_entries"],
                           prior_workload_seconds=previous["actual_workload_seconds"],
                           prior_exit_status=previous["exit_status"], **result["database_before"])
                self.rows.append(row)
                with (self.args.out / "run.csv").open("w", newline="") as stream:
                    writer = csv.DictWriter(stream, fieldnames=list(row))
                    writer.writeheader()
                    writer.writerows(self.rows)
                print("recovery cycle {}: {:.3f}s; {} entries".format(cycle, row["recovery_seconds"], row["recovered_entries"]), flush=True)
                previous = result
            times = [row["recovery_seconds"] for row in self.rows]
            summary = dict(status="completed", oracle=False, completed_crash_cycles=len(times),
                           recovery_timing_version=2,
                           cache_dropped_before_each_crash_recovery=self.args.drop_caches,
                           recovered_entry_count_matches=True, value_correctness="not checked",
                           recovery_seconds=dict(mean=statistics.mean(times), median=statistics.median(times),
                                                 minimum=min(times), maximum=max(times)),
                           final_database=database_size(self.args.database))
            for field in RECOVERY_FIELDS:
                values = [row[field] for row in self.rows]
                summary[field] = dict(mean=statistics.mean(values), median=statistics.median(values),
                                      minimum=min(values), maximum=max(values))
            write_json(self.args.out / "summary.json", summary)
            self.event("finished", **summary)
            print(json.dumps(summary, indent=2), flush=True)
            return 0
        except BaseException as error:
            failure = dict(status="failed", error_type=type(error).__name__, error=str(error),
                           completed_crash_cycles=len(self.rows))
            write_json(self.args.out / "failure.json", failure)
            self.event("failure", **failure)
            print("STOPPED: " + str(error), file=sys.stderr, flush=True)
            return 1
        finally:
            self.journal.close()
