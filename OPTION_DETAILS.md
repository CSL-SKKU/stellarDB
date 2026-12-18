# StellarDB Option Reference

This document describes the command-line interface of `main`, workload
selection, and CSV reporting. See [Getting Started](README.md#getting-started)
for build and storage preparation, and the
[AE instructions](AE_SCRIPTS/AE_INSTRUCTIONS.md) for figure-specific settings.
Defaults below refer to a standard build with the repository's Makefile.

## Invocation

```text
./main [options] <nb_disks> <nb_workers> <nb_distributors>
```

| Argument | Meaning |
| --- | --- |
| `nb_disks` | Disk count; use `1` |
| `nb_workers` | Number of I/O workers |
| `nb_distributors` | Number of distributor threads |

For example, `1 48 12` selects 48 I/O workers and 12 distributors.

## Database, memory, and workload options

| Short option | Long option | Default | Meaning |
| --- | --- | --- | --- |
| `-D PATH` | `--directory PATH` | `/scratch0/stellar` | Directory containing segment files and recovery metadata |
| `-P BYTES` | `--page-cache-size BYTES` | `8589934592` (8 GiB) | Application page cache budget |
| `-a API` | `--api API` | `ycsb` | Workload implementation; see the API/benchmark table below |
| `-b BENCH` | `--bench BENCH` | `ycsb_c_zipfian` | Benchmark within the selected API |
| `-n N` | `--items N` | `100000000` | Initial number of records |
| `-q Q` | `--requests Q` | Workload-dependent | Number of measured workload requests |
| `-k BYTES` | `--kv-size BYTES` | `1024` | Record slot size, including record metadata, key, and value |
| `-m BYTES` | `--max-file-size BYTES` | `67108864` (64 MiB) | Segment data capacity; a metadata page is stored in addition |
| `-i MODE` | `--insert-mode MODE` | `random` | Initial load order: `ascend`, `descend`, or `random` |
| `-h` | `--help` | — | Print command-line help and exit |

All sizes are specified in bytes.
Supported slot sizes on the standard 64-bit build are 64, 128, 256, 512,
1024, 2048, and 4096 bytes.

StellarDB automatically recovers an existing database at startup.

Omitting `-q`, or specifying `-q 0`, selects 2M requests for YCSB E and 100M
for other workloads. Insert-only benchmarks require an explicit positive `-q`.
Load order (`-i`) and request key distribution (`-b`) are independent.

### Maintenance options

Rebalancing, reinsertion, and pruning are disabled unless explicitly enabled.

| Short option | Long option | Meaning |
| --- | --- | --- |
| `-R[X]` | `--with-rebal[=X]` | Enable rebalancing; omitted multiplier uses `5.0` |
| `-r[X]` | `--with-reins[=X]` | Enable hot-record reinsertion; omitted multiplier uses `1.0` |
| `-p R` | `--with-prune R` | Enable pruning; R must be in `[0, 1]` |
| `-M MS` | `--maintenance-period-ms MS` | Shared background maintenance period; default `500` ms |
| — | `--wait-for-pruning-s S` | Allow up to S seconds of post-workload cleanup; default `0`; requires `-p` |

Attach optional multipliers to their options:

```text
-R5          --with-rebal=5
-r0.75       --with-reins=0.75
```

Bare `-R` and `-r` enable their default multipliers. A separate token after
these options is interpreted as a positional argument. Multipliers must be
finite and nonnegative.

- **Rebalancing:** triggers when tree depth exceeds
  `X * ceil(log2(node_count + 1))`. Enabling `-R` also requests one rebalance
  after loading, before measured requests begin.
- **Reinsertion:** uses `ceil(X * log2(node_count + 1))` historical parent hops
  as its distance threshold. A copy also requires a previously hot page and an
  authoritative record that can move to a leaf.
- **Pruning:** for `R > 0`, active pruning attempts occur when the global stale
  ratio exceeds R, at most once per maintenance period. `-p 0` enables idle-only
  cleanup when combined with a positive `--wait-for-pruning-s`.
- **Idle cleanup:** performs pruning and migration after requests finish.

The figure scripts commonly use `-R5 -r0.75 -p 0.04 -M 500`. These values are
experiment settings; enabling maintenance with bare flags uses the defaults
listed above.

### Additional workload options

| Short option | Long option | Default | Scope |
| --- | --- | --- | --- |
| `-c N` | `--chunk N` | `1` | Range-shuffle chunk size for random initial loading with `bgwork` |
| `-e N` | `--epoch N` | `100000` | Increment the epoch every N iterations of distributor 0's loop. N must be positive. |
| `-o X` | `--old-percent X` | `10.0` | Legacy configuration field; currently has no workload effect |

## API and benchmark selection

Specify a compatible pair with `-a API -b BENCH`.

### YCSB (`-a ycsb`)

| Benchmark names | Request mix |
| --- | --- |
| `ycsb_a_uniform`, `ycsb_a_zipfian` | 50% reads, 50% updates |
| `ycsb_b_uniform`, `ycsb_b_zipfian` | 95% reads, 5% updates |
| `ycsb_c_uniform`, `ycsb_c_zipfian` | Reads only |
| `ycsb_e_uniform`, `ycsb_e_zipfian` | 95% scans, 5% updates; scan lengths are 1–99 records |
| `ycsb_d_latest` | 95% reads biased toward recent keys, 5% new-key inserts |

### MixGraph (`-a dbbench`)

| Benchmark | Key selection |
| --- | --- |
| `dbbench_prefix_dist` | Prefix/range model with a nonuniform within-range distribution |

### Other APIs

| API | Benchmarks | Purpose |
| --- | --- | --- |
| `latprobe` | `latprobe` | Uniform random reads with one injector and one outstanding request |
| `bgwork` | `ycsb_a_zipfian`, `ycsb_b_zipfian`, `ycsb_c_zipfian`, `ycsb_e_zipfian` | YCSB mixes using keys mapped through the saved load permutation |

## Reporting options

| Option | Default | Meaning |
| --- | --- | --- |
| `--report-out PATH` | Disabled | Write a native CSV report; `none` disables collection |
| `--config-report PATH` | All available metrics enabled | Select metrics from a configuration file |
| `--timeseries SECONDS` | Aggregate reporting | Write interval rows; supports fractional seconds |

The output CSV must be a new file, and its parent directory must exist.
An existing output file causes startup to fail. With reporting disabled,
`--config-report` is not read.

The valid `--timeseries` range is `0.000000001` to `31536000` seconds.
`--wait-for-pruning-s` accepts `0` to `31536000` seconds. Choose an interval
large enough that sampling overhead is acceptable; the scripts use one second
for time-series experiments.

### `report.config` syntax

Each nonempty line contains `name=value`. Blank lines are allowed. `#` starts
a comment, including after a setting. Whitespace around names and values is
ignored. Names and values are case-sensitive.

Accepted Boolean values are `true`, `false`, `1`, and `0`. Unknown metric names,
invalid values, and malformed lines cause startup to fail.

```ini
all=false
throughput_rps=true
latency_avg_ms=true
latency_p99_ms=true
nodes=true                 # Current tree node count
```

Settings are processed from top to bottom. `all=true` enables every metric
available in the build; `all=false` disables them all. Subsequent lines override
individual metrics. Put `all=false` first when selecting a small set of metrics;
otherwise unspecified metrics remain enabled. Duplicate settings use the last
value. `all=false` alone still produces the report's time column.

The repository's [report.config](report.config) is a ready-to-use selection.

### Metric names

| Metric | Unit / interpretation |
| --- | --- |
| `throughput_rps` | Completed workload requests per second |
| `latency_avg_ms` | Mean completed-request latency in milliseconds |
| `latency_p99_ms` | Approximate 99th-percentile latency in milliseconds |
| `entries_total` | Current entries across live segments, including stale entries |
| `entries_stale` | Current entries marked stale |
| `entries_live_tombstones` | Current non-stale tombstone entries; requires `STAT_TOMBSTONE=1` build |
| `entries_live_normal` | `entries_total - entries_stale - entries_live_tombstones`; requires `STAT_TOMBSTONE=1` build |
| `nodes` | Current center-tree node count |
| `max_depth` | Current maximum routing-tree depth |
| `rebalance_attempts` | Cumulative rebalancing calls during measured requests |
| `reinsertion_attempts` | Cumulative reinsertion copy attempts during measured requests |
| `pruning_successes` | Cumulative successful pruning operations during measured requests |
| `migration_successes` | Cumulative successful migration operations during measured requests |
| `moving_updates` | Moving-update counter increase since measured requests began |
| `pruning_stale_removed` | Stale slot reclamation accounted by successful ILI pruning, including abandoned slots and deferred migration debt |
| `recovery_history_seconds` | Startup time for headers, history/routing reconstruction, orphan cleanup, and local index rebuilding |
| `recovery_stale_mark_seconds` | Startup stale-marking phase time |
| `recovery_init_seconds` | Remaining startup initialization and cleanup time |
| `recovery_total_seconds` | Sum of the three startup phase times |


### Aggregate and interval rows

`time_s` is always present and measures elapsed seconds since the measured
workload began. Initial loading is outside the throughput/latency measurement.

Without `--timeseries`, one row summarizes measured requests. With
`--timeseries`, throughput and latency describe each sampling interval, and a
final row covers the remaining interval at workload completion. Maintenance
counters remain cumulative; entry counts, node count, and depth are snapshots.
Recovery times are fixed startup measurements repeated in each workload row.
An interval with no completed requests has zero throughput and empty latency
cells.

### Idle cleanup columns

A positive `--wait-for-pruning-s` adds a `phase` column and the fields below.
`phase=busy` identifies measured workload rows; `phase=idle` identifies subsequent
cleanup rows.

| Column | Meaning |
| --- | --- |
| `idle_elapsed_s` | Elapsed idle cleanup time in seconds |
| `idle_pruning_time_s` | Time spent in idle pruning attempts, in seconds |
| `idle_pruning_attempts` | Idle pruning attempt count |
| `idle_pruning_successes` | Idle successful pruning count |
| `idle_initial_stale_ratio` | Stale ratio at the start of idle cleanup |
| `idle_stale_ratio` | Current stale ratio |
| `idle_target_stale_ratio` | Empty when cleanup has no ratio target |
| `idle_status` | Cleanup progress or stopping status |
| `idle_last_prune_status` | Return code of the most recent pruning attempt |

Busy rows leave idle fields empty. Idle rows leave workload throughput and
latency empty; enabled `nodes`, `moving_updates`, and `pruning_stale_removed`
continue to report storage state. Idle columns are added automatically and
are not configurable metric names in `report.config`.
