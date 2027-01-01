# StellarDB artifact evaluation

## 1. Setting up the host environment

> **Notice for AEC**  
> We have prepared a dedicated server for the artifact evaluation and sent the
> method and credentials on how to access our server through the HotCRP comment.
> Setting up the environment is therefore not needed, so step 1 can be skipped.
> We still provide minimal setup instructions so that the artifact can be run on
> different machines.

Use a Linux host with a dedicated NVMe SSD. The default configuration expects 64
logical CPUs on NUMA node 0.

First, install dependencies:
```bash
sudo apt install make clang autoconf libtool python3 numactl e2fsprogs util-linux build-essential
sudo apt install libaio-dev libxxhash-dev maven openjdk-21-jdk
sudo apt install python3-numpy python3-matplotlib fonts-liberation
```
Second, mount the dedicated SSD at `/scratch0`, if not done already:
```bash
sudo mkdir -p /scratch0
sudo mount /dev/nvme1n1 /scratch0 # the dedicated SSD device here is: /dev/nvme1n1
sudo mkdir -p /scratch0/stellar
sudo chown "$(id -u):$(id -g)" /scratch0/stellar
```
Then, raise the open file limit to the hard limit for your shell:
```bash
ulimit -n "$(ulimit -Hn)"
```
## 2. Building StellarDB
```bash
make -j$(nproc) main test/test_main test/test_crash_recovery
```

## 3. Building the comparison engines (RocksDB, SplinterDB, KVell)

The build scripts fetch pinned sources and apply the included patches.

```bash
cd AE_SCRIPTS
python3 kvell/build.py
python3 rocksdb/build.py
python3 splinterdb/build.py
```

> **Note**: Since SplinterDB needs trace files to run, allow 7.3 GiB of
> free disk space for the traces.

## 4. Running the experiments

These scripts are helpers to launch experiments and reproduce the results in
the paper.
> **Data loss warning (in case of running on different machines)**  
> All scripts listed below (except `fig14.py` and `recovery_*.py`) reformat
> the entire SSD configured in [storage.py](common_tools/storage.py). The
> defaults are `DEVICE=/dev/nvme1n1` and `MOUNT=/scratch0`. `fig14.py` only
> deletes and recreates `/scratch0/stellar`. Keep the repository, traces and
> results on another device. Run on a dedicated host because the scripts also
> change swap and clear the host page cache.

| Scripts (under `AE_SCRIPTS`) | Related Figures | Target DB | Outputs |
| --- | --- | --- | --- |
| `fig5_7_8.py` | Figure 5/7/8 | StellarDB, RocksDB, SplinterDB, KVell | YCSB/MixGraph throughput and latency with a 2/4/8/16/32/64 GB cache. |
| `fig9_10.py`  | Figure 9/10  | StellarDB, RocksDB, KVell | YCSB/MixGraph throughput and latency with a 4 GB cache and 8 GB memory limit |
| `fig11.py`    | Figure 11    | StellarDB, RocksDB, KVell | YCSB-A/C throughput at 20/40/60/80/100M keys with an 8 GB cache and 10 GB memory limit |
| `fig12.py`    | Figure 12    | StellarDB | Throughput across record sizes |
| `fig13.py`    | Figure 13    | StellarDB | MixGraph throughput across worker counts and segment sizes |
| `fig14.py`    | Figure 14    | StellarDB | Index-only throughputs |
| `fig15.py`    | Figure 15    | StellarDB | YCSB-D throughput over time with rebalancing on and off |
| `fig16.py`    | Figure 16    | StellarDB | Stale ratio and successful prunes during YCSB-A and the idle period |
| `recovery_correctness.py` | Recovery | StellarDB | Recovery correctness for 10M keys and 100 kills |
| `recovery_performance.py` | Recovery | StellarDB | Recovery time for 20/60/100M keys |
> **Note**: For recovery correctness, we used 128-byte record size and
> 128KB segment size (smaller than default 64MB segment size) to force
> more splits.

All scripts require `sudo` to run, and benchmark all targeted DB engines
described above. All scripts can be run by the following commands:
```bash
# run these under AE_SCRIPTS
sudo python3 fig5_7_8.py
sudo python3 fig9_10.py
sudo python3 fig11.py
sudo python3 fig12.py
sudo python3 fig13.py
sudo python3 fig14.py
sudo python3 fig15.py
sudo python3 fig16.py
sudo python3 recovery_correctness.py
sudo python3 recovery_performance.py
```

A uniquely-named directory is created under `AE_SCRIPTS/results/` after each
script's completion: 
```
AE_SCRIPTS/results/<figX-unique-ID>/
├ <db_name>/
│├ summary.csv
│└ <results per iteration>/
├ summary.csv
└ figN.csv
```
Open `summary.csv` for individual runs or `figN.csv` for the data used
to plot Figure N.

### Additional options (not mandatory)
* By specifying `--db <stellardb|rocksdb|splinterdb|kvell>`, only the
selected DB is executed. `all` by default.
```bash
sudo python3 fig5_7_8.py --db stellardb # run StellarDB only
```
* By specifying `--workloads <name> [<name> ...]`, only the selected workloads
are executed. For `fig5_7_8.py`, available names are `A-zipf`, `B-zipf`,
`C-zipf`, `E-zipf`, `A-unif`, `B-unif`, `C-unif`, `E-unif`, and `MixGraph`
for all supported DBs. Names are case-sensitive; `zipf` and `unif` denote
Zipfian and uniform distributions. Available workloads vary by figure;
use `--help` to see the choices.
```bash
sudo python3 fig5_7_8.py --db rocksdb --workloads A-zipf C-unif MixGraph
```
* By specifying `--cache-gib <size> [<size> ...]`, only the selected cache sizes
are tested in `fig5_7_8.py`. Available sizes are 2, 4, 8, 16, 32, and 64 GiB.
```bash
sudo python3 fig5_7_8.py --workloads MixGraph --cache-gib 2 8
```

* By specifying `--repeat N`, the experiment is repeated `N` times. 1 by default.
```bash
sudo python3 fig9_10.py --repeat 3 # repeat the Fig9/10 experiment three times
```

> **Note**: After the author response period, RocksDB's client thread counts were re-configured to
> achieve higher throughput for each workload and key distribution, to provide fairer comparison
> with KVell and StellarDB. To run RocksDB in 60 threads for all workloads (like in the original
> paper), add `--legacy` option.

## 5. Plotting the results
```bash
./plot/plot5.py
./plot/plot7.py
./plot/plot8.py
./plot/plot9.py
./plot/plot10.py
./plot/plot11.py
./plot/plot12.py
./plot/plot13.py
./plot/plot14.py
./plot/plot15.py
./plot/plot16.py
```

Each `plot/plotN.py` reads the latest `figN.csv` from the default results
directories and saves the PNG and PDF alongside it.
