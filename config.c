// config.c
#include <string.h>
#include <stdlib.h>
#include <stdio.h>
#include "config.h"

// -- bench 문자열 매핑 테이블
static const struct { const char *name; bench_t b; } bench_table[] = {
    {"ycsb_a_uniform",      ycsb_a_uniform},
    {"ycsb_b_uniform",      ycsb_b_uniform},
    {"ycsb_c_uniform",      ycsb_c_uniform},
    {"ycsb_e_uniform",      ycsb_e_uniform},
    {"ycsb_a_zipfian",      ycsb_a_zipfian},
    {"ycsb_b_zipfian",      ycsb_b_zipfian},
    {"ycsb_c_zipfian",      ycsb_c_zipfian},
    {"ycsb_e_zipfian",      ycsb_e_zipfian},
    {"ycsb_d_latest",       ycsb_d_latest},
    {"ycsb_f_uniform",      ycsb_f_uniform},
    {"ycsb_f_zipfian",      ycsb_f_zipfian},
    {"ycsb_churn",          ycsb_churn},
    {"prod1",               prod1},
    {"prod2",               prod2},
    {"dbbench_all_random",  dbbench_all_random},
    {"dbbench_all_dist",    dbbench_all_dist},
    {"dbbench_prefix_random", dbbench_prefix_random},
    {"dbbench_prefix_dist", dbbench_prefix_dist},
    {"locality_random", locality_random},
    {"locality_temporal", locality_temporal},
    {"locality_keyspace", locality_keyspace},
    {"locality_both", locality_both},
    {"bgwork_reinsertion",  bgwork_reinsertion},
    {"latprobe",  latprobe},
    {"insert_increasing", insert_increasing},
    {"insert_random", insert_random},
    {NULL, 0}
};

int parse_insert_mode(const char *s) {
    if (strcasecmp(s, "ascend") == 0)   return ASCEND;
    if (strcasecmp(s, "descend") == 0)  return DESCEND;
    if (strcasecmp(s, "random") == 0)   return RANDOM;
    // 혹은 숫자로도 받으려면:
    if (strcmp(s, "1") == 0) return ASCEND;
    if (strcmp(s, "2") == 0) return DESCEND;
    if (strcmp(s, "3") == 0) return RANDOM;

    fprintf(stderr, "Unknown insert_mode '%s', using default (%s)\n",
            s,
            INSERT_MODE == ASCEND ? "ascend" :
            INSERT_MODE == DESCEND ? "descend" :
            "random");
    return INSERT_MODE;
}

bench_t parse_bench(const char *s) {
    for (int i = 0; bench_table[i].name; i++) {
        if (strcmp(s, bench_table[i].name) == 0)
            return bench_table[i].b;
    }
    fprintf(stderr, "Unknown bench '%s', using default\n", s);
    return SELECTED_BENCH;
}

// -- API 문자열 매핑
struct workload_api *parse_api(const char *s) {
    if (strcasecmp(s, "ycsb") == 0)      return &YCSB;
    if (strcasecmp(s, "dbbench") == 0)   return &DBBENCH;
    if (strcasecmp(s, "bgwork") == 0)    return &BGWORK;
    if (strcasecmp(s, "locality") == 0)    return &LOCALITY;
    if (strcasecmp(s, "latprobe") == 0)    return &LATPROBE;
    fprintf(stderr, "Unknown api '%s', using default YCSB\n", s);
    return &YCSB;
}

struct runtime_config cfg;

void init_default_config(struct runtime_config *cfg) {
    cfg->directory       = DEFAULT_DIRECTORY;
    cfg->page_cache_size = PAGE_CACHE_SIZE;
    cfg->bench           = SELECTED_BENCH;
    cfg->api             = &YCSB;  // 기본
    cfg->kv_size         = KV_SIZE;
    cfg->max_file_size   = MAX_FILE_SIZE;
    cfg->insert_mode     = INSERT_MODE;
    cfg->old_percent     = OLD_PERCENT;
    cfg->epoch           = EPOCH;
    cfg->with_reins      = 0;
    cfg->reins_multiplier = 1.0;
    cfg->with_rebal      = 0;
    cfg->rebalance_threshold = REBALANCE_THRESHOLD;
    cfg->report_out = NULL;
    cfg->config_report = NULL;
    cfg->timeseries_s = 0;
    cfg->wait_for_pruning_s = 0;
    cfg->churn_upd = 50; cfg->churn_ins = 25; cfg->churn_del = 25;
    cfg->reins_sample    = 1;
    cfg->with_prune      = 0;
    cfg->prune_stale_ratio = 0.3;
    cfg->maintenance_period_ms = 500;
    cfg->nb_items_in_db  = 100000000LU;  // 기존 기본값
    cfg->nb_requests     = 0;            // 런타임 결정
    cfg->chunk_for_shuffle = 1;
    cfg->use_splitmix64 = 0;
}

int validate_runtime_config(const struct runtime_config *cfg) {
    const size_t min_kv_size =
        sizeof(struct item_metadata) + 2 * sizeof(uint64_t);

    if ((cfg->bench == insert_increasing || cfg->bench == insert_random) &&
        (cfg->api != &YCSB || cfg->nb_items_in_db != 0 || cfg->nb_requests == 0)) {
        fprintf(stderr,
                "insert_increasing/insert_random requires --api ycsb --items 0 "
                "and a positive --requests count\n");
        return 0;
    }

    if (cfg->wait_for_pruning_s > 0 && !cfg->with_prune) {
        fprintf(stderr, "--wait-for-pruning-s requires -p/--with-prune\n");
        return 0;
    }
    if (cfg->kv_size < (int)min_kv_size ||
        cfg->kv_size > (int)PAGE_SIZE ||
        PAGE_SIZE % (size_t)cfg->kv_size != 0) {
        fprintf(stderr,
                "Invalid KV size %d: expected a slot size "
                "between %zu and %lu bytes that divides %lu exactly\n",
                cfg->kv_size, min_kv_size, PAGE_SIZE, PAGE_SIZE);
        return 0;
    }
    return 1;
}
