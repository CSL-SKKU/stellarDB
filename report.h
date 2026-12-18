#ifndef STELLAR_REPORT_H
#define STELLAR_REPORT_H
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

enum report_metric {
  REPORT_THROUGHPUT, REPORT_LATENCY_AVG, REPORT_LATENCY_P99,
  REPORT_ENTRIES_TOTAL, REPORT_ENTRIES_STALE, REPORT_ENTRIES_TOMBSTONES,
  REPORT_ENTRIES_NORMAL, REPORT_NODES, REPORT_DEPTH,
  REPORT_REBALANCE, REPORT_REINSERTION, REPORT_PRUNING, REPORT_MIGRATION,
  REPORT_MOVING_UPDATES, REPORT_PRUNING_STALE_REMOVED,
  REPORT_RECOVERY_HISTORY, REPORT_RECOVERY_STALE_MARK,
  REPORT_RECOVERY_INIT, REPORT_RECOVERY_TOTAL,
  REPORT_METRICS
};
/* Immutable after initialization, before recovery and worker startup. */
extern uint64_t report_mask;
static inline int report_enabled(enum report_metric metric) {
  return (report_mask & (UINT64_C(1) << metric)) != 0;
}
static inline int report_entry_classes(void) {
#ifdef STAT_TOMBSTONE
  return report_enabled(REPORT_ENTRIES_TOMBSTONES) ||
         report_enabled(REPORT_ENTRIES_NORMAL);
#else
  return 0;
#endif
}
static inline int report_marked_entries(void) {
  return report_enabled(REPORT_ENTRIES_STALE) || report_entry_classes();
}
uint64_t report_now_ns(void);
uint64_t report_request_start(void);
void report_request_complete(uint64_t start_ns);
/* Harness completion barrier; cumulative across load/runs, even with reports off. */
void report_completion_done(void);
uint64_t report_completed(void);
void report_event(enum report_metric metric);
/* Successful ILI prune only; includes abandoned slots and deferred migration debt.
 * Called by the maintenance worker, without acquiring any reporting lock. */
void report_pruning_stale_removed(uint64_t count);
/* Startup only, before report_begin(): immutable elapsed wall times, not counters. */
void report_recovery_time(enum report_metric metric, uint64_t elapsed_ns);
int report_init(const char *output, const char *config, double interval_s);
void report_begin(void);
void report_finish(void);
void report_close(void);
struct idle_pruning_result {
  uint64_t elapsed_ns, pruning_ns, attempts, successes;
  double initial_ratio, stale_ratio, target; /* target=0: no ratio target */
  const char *status;
  int last_prune_status;
};
/* Separate post-request rows; never touches the busy collectors or clock. */
void report_idle_pruning(const struct idle_pruning_result *result);
/* O(nodes), no disk I/O or entry scans. Locally consistent slab snapshots. */
void tnt_report_entries(uint64_t *total, uint64_t *stale, uint64_t *tombstones);

#ifdef __cplusplus
}
#endif
#endif
