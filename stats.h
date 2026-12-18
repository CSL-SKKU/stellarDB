#ifndef STATS_H
#define STATS_H
struct slab_callback;
#include "report.h"
/* Correctness observations are absent from the official benchmark build. */
#ifdef STELLAR_TESTING
/* Optional MAP_SHARED counters owned by the crash-test controller. Order is
 * part of its local protocol; observations survive process SIGKILL, not power loss. */
enum test_event { TEST_SPLIT, TEST_REBALANCE, TEST_PRUNE, TEST_REINSERT, TEST_EVENT_COUNT };
void test_set_event_counters(uint64_t *counters);
void test_event_inc(enum test_event event);
#define TEST_EVENT_INC(event) test_event_inc(event)
struct restructuring_stats {
  uint64_t worker_wakeups, prune_calls, prune_noop;
  uint64_t migration_calls, prune_stale_scans, prune_write_scans;
  uint64_t reins_or_seen, reins_or_deep, reins_examined, reins_issued, reins_published;
  uint64_t stale_queued, stale_processed, stale_skipped, stale_dropped;
};
extern struct restructuring_stats rstats;
#define TEST_STAT_ADD(field, n) __atomic_fetch_add(&rstats.field, (uint64_t)(n), __ATOMIC_RELAXED)
void reset_restructuring_stats(void);
#else
#define TEST_EVENT_INC(event) ((void)0)
#define TEST_STAT_ADD(field, n) ((void)0)
#endif
#define TEST_STAT_INC(field) TEST_STAT_ADD(field, 1)
#endif
