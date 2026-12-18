// config.h
#ifndef CONFIG_H
#define CONFIG_H

#include "options.h"
#include "workload-common.h"  // bench_t, YCSB, BGWORK, DBBENCH, PRODUCTION, ...

struct runtime_config {
    const char        *directory;
    unsigned long      page_cache_size;
    bench_t            bench;           // enum으로
    struct workload_api *api;           // 포인터로
    int                kv_size;
    unsigned long      max_file_size;
    int                insert_mode;
    double             old_percent;
    unsigned long      epoch;
    /* -r[<x>]: ceil(x * bit_length(nodes)) history hops for x <= 1;
     * ceil(x * log2(nodes+1)) for x > 1. */
    int                with_reins;
    double             reins_multiplier;
    int                with_rebal;
    /* -R[<x>]: rebalance when depth > ceil(log2(nodes+1)) * x. */
    double             rebalance_threshold;
    const char        *report_out;
    const char        *config_report;
    double             timeseries_s;
    /* Post-request pruning grace period; zero disables it. Requires -p. */
    double             wait_for_pruning_s;
    /* --churn-mix U/I/D: percentages of updates, inserts of new keys (top of
     * the key space) and deletes of the oldest live key; the rest are reads.
     * Inserts and deletes balance, so the live key count stays constant while
     * the key window slides upward. */
    int                churn_upd, churn_ins, churn_del;
    /* --reins-sample N: copy on one in N qualifying reads (1 = every one). A
     * key read deep N times is copied with high probability; a key read once
     * almost never is. Zero-memory stand-in for a per-record hit counter. */
    unsigned long      reins_sample;
    /* -p R>0: one active prune attempt per period above R, no migration.
     * R=0 skips active work. All R use target-free idle pruning/migration
     * when wait_for_pruning_s > 0. */
    int                with_prune;
    double             prune_stale_ratio;
    /* -M: shared background maintenance interval, in milliseconds. */
    unsigned long      maintenance_period_ms;
    uint64_t           nb_items_in_db;
    uint64_t           nb_requests;
    uint64_t           chunk_for_shuffle;
    int                use_splitmix64;
};

extern struct runtime_config cfg;
void init_default_config(struct runtime_config *cfg);
int validate_runtime_config(const struct runtime_config *cfg);

bench_t parse_bench(const char *s);
struct workload_api *parse_api(const char *s);
int parse_insert_mode(const char *s);

#endif // CONFIG_H
