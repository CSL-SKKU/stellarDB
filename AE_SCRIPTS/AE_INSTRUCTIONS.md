# StellarDB artifact evaluation

Run one launcher per group of figures. Each launcher collects measurements
and writes CSV files. Run the scripts in [plot/](plot/) separately to generate
PNG and PDF files. The default engine is StellarDB.
Use `--db all` for the comparisons in Figures 5, 7–11.

> **Data loss warning**  
> Figures 5, 7–13, 15 and 16 repeatedly reformat the entire SSD configured in
> [storage.py](common_tools/storage.py). The defaults are `/dev/nvme1n1` and
> `/scratch0`. Figure 14 deletes and recreates `/scratch0/stellar`.
> Keep the repository, traces and results on another device. Run on a dedicated
> host because the scripts also change swap and clear the host page cache.

## 1. Prepare the host

Use a Linux host with a dedicated NVMe SSD. Each reset creates an 8 GiB swap
file on that SSD. The default configuration expects 64 logical CPUs on NUMA
node 0. KVell pins threads to even-numbered CPUs. Check the topology, mount
and available space before running.

```bash
sudo apt install build-essential clang autoconf libtool git python3 numactl e2fsprogs util-linux
numactl --hardware
lsblk -o NAME,SIZE,MODEL,MOUNTPOINT
findmnt --mountpoint /scratch0
swapon --show
```

Set `DEVICE` and `MOUNT` in [storage.py](common_tools/storage.py) to match the
dedicated device and its mount point. The device must already be mounted.
KVell and Figure 14 require `/scratch0`. Changing `--db-root` does not change
which device gets formatted. Figures 9–11 also require the memory cgroup controller.

From the repository root, build StellarDB. Create the results directory as
your regular user so the recovery correctness test can write to it.

```bash
make -j4 main test/test_main test/test_crash_recovery
cd AE_SCRIPTS
mkdir -p stellardb/results
```

For StellarDB only, skip step 2 and omit `--db all` from the commands in step 3.

## 2. Build the comparison engines once

Install GCC, Clang and Clang++, the libaio and xxHash development headers,
Maven, and JDK 21. Make sure `java` and `javac` select JDK 21.
The build scripts fetch pinned sources and apply the included patches.

```bash
sudo apt install libaio-dev libxxhash-dev maven openjdk-21-jdk
python3 kvell/build.py
python3 rocksdb/build.py
python3 splinterdb/build.py
```

Allow 7.3 GiB of free space for SplinterDB traces.

## 3. Preview and run

Preview the commands with `--dry-run` without starting a database or
resetting storage. Verify the device before running the experiment.

| Engines | Preview | Run |
| --- | --- | --- |
| StellarDB only | `./fig5_7_8.py --dry-run` | `sudo ./fig5_7_8.py` |
| All engines | `./fig5_7_8.py --db all --dry-run` | `sudo ./fig5_7_8.py --db all` |

The launcher runs the engines sequentially and prints the result directory.
For a smaller run, select a subset. These examples still reset the SSD.

```bash
sudo ./fig5_7_8.py --workloads C-zipf --cache-gib 8
sudo ./fig5_7_8.py --db all --workloads MixGraph --cache-gib 2 8
```

For Figures 5, 7–10, `--db all` and `--db rocksdb` accept the workload groups
`YCSB` and `MixGraph`. Omitting `--workloads` runs both groups. Use `--help`
with the chosen engine to see available selectors. Each configuration runs
once by default. Use `--repeat N` to run it N times.

> **Note**: After the author response period, RocksDB's client thread counts were re-configured to
> achieve higher throughput for each workload and key distribution, to provide fairer comparison
> with KVell and StellarDB. To run RocksDB in 60 threads for all workloads (like in the original
> paper), add `--legacy` option.

### Figure commands

| Run from `AE_SCRIPTS/` | Outputs |
| --- | --- |
| `sudo ./fig5_7_8.py --db all` | YCSB throughput, MixGraph throughput, mean and P99 latency at 8 GiB |
| `sudo ./fig9_10.py --db all` | Throughput and latency with a 4 GiB cache and an 8 GiB memory limit |
| `sudo ./fig11.py --db all` | Throughput and swap counters at 20, 40, 60, 80 and 100 million keys |
| `sudo ./fig12.py` | Throughput across record sizes |
| `sudo ./fig13.py` | MixGraph throughput across worker counts and segment sizes |
| `sudo ./fig14.py` | Index-only throughput from `test/test_main` |
| `sudo ./fig15.py` | YCSB-D throughput over time with rebalancing on and off |
| `sudo ./fig16.py` | Stale ratio and successful prunes during YCSB-A and the idle period |

## 4. Read the results

The launcher prints the session directory under `<db>/results/` or
`stellardb/results/` for `--db all`. Open `summary.csv` for individual runs
or `figN.csv` for the data used to plot Figure N.

## 5. Plot a figure

```bash
sudo apt install python3-numpy python3-matplotlib fonts-liberation
./plot/plot5.py
```

Each `plot/plotN.py` reads the latest `figN.csv` from the default results
directories and saves the PNG and PDF alongside it.

## Recovery

Measure recovery time:

```bash
sudo python3 recovery_performance.py --keys-millions 20 60 100 --cycles 3
```

Verify recovery correctness:

```bash
python3 recovery_correctness.py --keys 10000 --cycles 50
```

Both scripts save their results under `stellardb/results/`.
