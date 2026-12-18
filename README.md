# StellarDB

StellarDB is a key-value storage engine for SSDs with an in-memory index and
persistent segment files.

StellarDB *naturally clusters* records by key range without sorting
them within a segment. When a segment fills up, two child segments split its
key range for future writes. Existing records stay in place, reducing write amplification.

## Getting Started

### 1. Compiling
To compile StellarDB, install the required dependencies and run `make`.
```bash
sudo apt install make clang autoconf libtool \
     python3 numactl e2fsprogs util-linux build-essential
make -j$(nproc) main test/test_main test/test_crash_recovery
```
Resulting binaries are:
 * `main`: YCSB, MixGraph, maintenance experiments, and recovery timing
 * `test/test_main`: Index-only throughput measurements
 * `test/test_crash_recovery`: Crash-recovery correctness testing

### 2. Preparing Storage
StellarDB stores its segments under `/scratch0/stellar` by default.
It tries to create the directory if it is missing.

First, mount the dedicated SSD at `/scratch0` and prepare the directory.
```bash
sudo mkdir -p /scratch0
sudo mount <ssd_device> /scratch0
sudo mkdir -p /scratch0/stellar
sudo chown "$(id -u):$(id -g)" /scratch0/stellar
```
> **Note** You can specify a different directory with `-D`. We recommend
> the default directory for artifact evaluation.

StellarDB opens many segment files at once. Raise the open file limit
to the hard limit for your shell.
```bash
ulimit -n "$(ulimit -Hn)"
```
### 3. Running StellarDB
Run StellarDB from the command line.
```
./main [options] <nb_disks> <nb_workers> <nb_distributors>
```
> **Note** StellarDB currently supports a single disk. Set `nb_disks` to `1`.

> **Note** On NUMA systems, use `numactl -N 0` to keep worker and distributor
> threads on node 0.

Common command-line options

```
  -D <path>                 Set the DB directory (default: /scratch0/stellar)
  -a <api>                  Select API (ycsb, dbbench, latprobe)
  -b <bench>                Select workload (e.g. ycsb_c_zipfian)
  -n <items>                Number of items in the database
  -q <requests>             Number of requests
  -P <cache_size>           Page cache size, in bytes
  -R<frac>                  Set the rebalancing threshold
  -r<frac>                  Set the reinsertion threshold
  -p <frac>                 Set the pruning threshold
  -M <period>               Background maintenance period in milliseconds
  --config-report <file>    Select metrics from a report configuration file
  --report-out <file>       Write metrics to a CSV file
  --timeseries <interval>   Report metrics at intervals specified in seconds
  -h                        Show the help message
```
This example runs YCSB-A with a Zipfian key distribution and an 8 GiB page cache.
```bash
# 100M keys, 100M requests
./main -D /scratch0/stellar \
  -a ycsb -b ycsb_a_zipfian \
  -n 100000000 -q 100000000 \
  -P 8589934592 \
  -R5 -r0.75 -p 0.04 -M 500 \
  --config-report report.config \
  --report-out output.csv \
  1 48 12
```
StellarDB writes the metrics selected in `report.config` to `output.csv`.
You can use the supplied configuration or customize it.

By default, one row summarizes the workload after the initial load.
Add `--timeseries 1` to report metrics every second.
> **Warning** Short sampling intervals can add noticeable overhead.

The first four columns of `output.csv` look like this:

```csv
time_s,throughput_rps,latency_avg_ms,latency_p99_ms
100.000000000,1000000.000000,0.250000000,1.048575000
```

For the full command-line option reference, API/benchmark combinations, and `report.config` syntax,
see [OPTION_DETAILS.md](OPTION_DETAILS.md).

## Artifact Evaluation

See [AE_INSTRUCTIONS.md](AE_SCRIPTS/AE_INSTRUCTIONS.md) for host setup,
figure commands, CSV files and plots. **The figure launchers can reformat the
experiment SSD**. Check the device before running them.

## Special Thanks
* Some parts of the StellarDB codebase were derived from KVell.

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE).
