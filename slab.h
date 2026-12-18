#ifndef SLAB_H
#define SLAB_H 1

#include "ioengine.h"
#define RW_LOCK

#ifdef RW_LOCK
#define INIT_LOCK(l, attr) pthread_rwlock_init(l, attr)
#define R_LOCK(l) pthread_rwlock_rdlock(l)
#define W_LOCK(l) pthread_rwlock_wrlock(l)
#define R_UNLOCK(l) pthread_rwlock_unlock(l)
#define W_UNLOCK(l) pthread_rwlock_unlock(l)
#define pthread_lock_t pthread_rwlock_t
#else
#define INIT_LOCK(l, attr) pthread_spin_init(l, attr)
#define R_LOCK(l) pthread_spin_lock(l)
#define W_LOCK(l) pthread_spin_lock(l)
#define R_UNLOCK(l) pthread_spin_unlock(l)
#define W_UNLOCK(l) pthread_spin_unlock(l)
#define pthread_lock_t pthread_spinlock_t
#endif

struct slab;
struct slab_callback;

#ifdef STELLAR_TESTING
typedef void (*slab_split_test_hook_t)(struct slab *parent);

/* Synchronization hooks are present only in correctness-test objects. */
void slab_set_split_midpoint_test_hook(slab_split_test_hook_t hook);
#endif

/* The last page of each slab stores its header.
 * Recovery rebuilds lu_parent from lu_child and reads the root ID from ROOT. */
#define SLAB_HEADER_MAGIC 0x3152414c4c455453ULL /* "STELLAR1" */
/* Header of a slab -- shouldn't contain any pointer as it is persisted on disk. */
struct slab_header {
  uint64_t magic;
  uint64_t id;
  uint64_t key;
  uint64_t level;       /* advisory */
  uint64_t lu_child[2]; /* 0 = none */
};

#define NUM_LOAD_BATCH 64

/* Published slab descriptors live for the process lifetime. */
struct slab {
  struct slab_context *ctx;

  uint64_t key;
  uint64_t min;
  uint64_t max;
  uint64_t seq;

  void *subtree;
  void *centree_node;
#if WITH_FILTER
  void *filter;
#endif
  _Atomic int full;
  pthread_lock_t tree_lock;

  size_t item_size;
  size_t nb_items;   // Number of non freed items
  size_t nb_max_items;
  _Atomic size_t last_item;  // Total number of items, including freed
  /* Client writes completed into this slab; the scheduler's mark gives the
   * writes since its last pass (the cold-leaf priority of the ILI pruner). */
  _Atomic uint64_t nb_writes, nb_writes_mark;

  // For Reinsertion
  _Atomic int queued;
  _Atomic size_t cur_ep;
  uint64_t *hot_bits;

  int fd;
  size_t size_on_disk;
  uint64_t update_ref;
  uint64_t read_ref;
  /* Set once when a retired slab's file is closed and unlinked. */
  _Atomic int released;
  /* Reload the node's slab pointer after migration. */
  _Atomic int superseded;

  unsigned char nb_batched;
  struct slab_callback **batched_callbacks;
};

/* This is the callback enqueued in the engine.
 * slab_callback->item = item looked for (that needs to be freed)
 * item = stored item, or NULL when a READ does not find the key
 */
typedef void(slab_cb_t)(struct slab_callback *, void *item);
enum slab_action {
  ADD,
  UPSERT,
  DELETE,
  READ,
  READ_NO_LOOKUP,
  ADD_NO_LOOKUP,
  UPSERT_NO_LOOKUP,
  FSST_NO_LOOKUP
};
struct slab_callback {
  slab_cb_t *cb;
  slab_cb_t *cb_cb;
  void *payload;
  void *item;

  // Private
  enum slab_action action;
  struct slab *slab;
  union {
    uint64_t slab_idx;
    uint64_t tmp_page_number;  // when we add a new item we don't always know
                               // it's idx directly, sometimes we just know
                               // which page it will be placed on
  };
  struct lru *lru_entry;
  io_cb_t *io_cb;

  struct slab *fsst_slab;
  union {
    uint64_t fsst_idx;
    uint64_t item_nums;
  };
  struct slab_context *ctx;
  uint32_t upward_len;  /* READ: levels walked from the leaf to find the record (1 = at leaf) */
  uint32_t page_was_hot; /* READ_NO_LOOKUP: the page's hot bit was already set */

};

/* The live range can only widen. Concurrent updates may change either bound. */
static inline void slab_widen_range(struct slab *s, uint64_t key) {
  uint64_t old = s->min;
  while (key < old && !__sync_bool_compare_and_swap(&s->min, old, key))
    old = s->min;
  old = s->max;
  while (key > old && !__sync_bool_compare_and_swap(&s->max, old, key))
    old = s->max;
}

void add_in_tree(struct slab_callback *cb, void *item);
void add_in_tree_for_upsert(struct slab_callback *cb, void *item);
/* Publish a shy copy only if its source is current and the destination key is absent. */
void add_in_tree_for_reinsertion(struct slab_callback *cb, void *item);

/* Only the pruner may freeze. Return reserved slots, -EBUSY on split or -ENOSPC on overflow. */
long slab_freeze(struct slab *s, size_t budget);

/* Drain an internal slab before copying it. A split can precede write completion. */
void slab_drain_updates(struct slab *s);

/* Mark the node removed before freeing its index. Keep the descriptor and hot_bits. */
void slab_retire(struct slab *s);

/* Keep filesystem cleanup and its path buffers off the live-slab path. */
void slab_release_retired_if_idle(struct slab *s) __attribute__((cold, noinline));

static inline void slab_release_if_idle(struct slab *s) {
  centree_node node = (centree_node)s->centree_node;
  if (node == NULL ||
      (!atomic_load_explicit(&node->removed, memory_order_acquire) &&
       !atomic_load_explicit(&s->superseded, memory_order_acquire)))
    return;
  slab_release_retired_if_idle(s);
}

/* Keep the existing full-barrier decrements. Only a transition to zero can
 * make a retired file releasable. slab_retire() also probes after publishing
 * retirement, covering references that drained while the slab was live. */
static inline void slab_read_unref(struct slab *s) {
  if (__sync_sub_and_fetch(&s->read_ref, 1) == 0)
    slab_release_if_idle(s);
}

static inline void slab_update_unref(struct slab *s) {
  if (__sync_sub_and_fetch(&s->update_ref, 1) == 0)
    slab_release_if_idle(s);
}
/* create_slab() with an explicit data size in pages (0 = cfg.max_file_size). */
struct slab *create_slab_sized(struct slab_context *ctx, uint64_t level,
                               uint64_t key, int rebuild, char *name,
                               size_t data_pages);

/*
 * A fresh slab file (header written, id assigned), or (rebuild != 0) a
 * descriptor over an existing one -- then the caller sets seq from the header
 * and no id is consumed.
 */
struct slab *create_slab(struct slab_context *ctx, uint64_t level, uint64_t key,
                         int rebuild, char *name);

/* Bytes of the file that hold slots; the header page sits after them. */
static inline size_t slab_data_size(const struct slab *s) {
  return s->size_on_disk - PAGE_SIZE;
}

/*
 * Write the header from the slab's in-memory state (its node's pivot, level and
 * history children). One aligned page write: the durable commit of a split
 * (parent names its children) or of a prune (D names N). Returns 0 or -errno.
 */
int slab_write_header(struct slab *s);
/* Same, from explicit values; used before the slab has a center-tree node. */
int slab_write_header_raw(struct slab *s, uint64_t key, uint64_t level,
                          uint64_t left_id, uint64_t right_id);
int slab_read_header(int fd, size_t size_on_disk, struct slab_header *out);
/* ROOT file: the history root's id. write = temp + rename. */
int slab_root_write(uint64_t id);
int slab_root_read(uint64_t *id);
void slab_set_create_sequence(uint64_t next);

/* Test-only: _exit() at a chosen point of a split or a prune. */
enum slab_crash_point {
  CRASH_NONE = 0,
  CRASH_SPLIT_BEFORE_COMMIT,  /* children created, parent header not written */
  CRASH_PRUNE_AFTER_N_HEADER, /* N complete and named, D not yet updated */
  CRASH_PRUNE_AFTER_COMMIT,   /* D (or ROOT) names N, old files still there */
};
#ifdef STELLAR_TESTING
void slab_set_crash_point(enum slab_crash_point point);
void slab_maybe_crash(enum slab_crash_point point);
#else
#define slab_maybe_crash(point) ((void)0)
#endif

struct slab *resize_slab(struct slab *s);

void *read_item(struct slab *s, size_t idx);
void read_item_async(struct slab_callback *callback);
void scan_item_async(struct slab_callback *callback);
void add_item_async(struct slab_callback *callback);
/* First stage of an append; reinsertion drives it with its own completion. */
void add_item_async_cb1(struct slab_callback *callback);
void upsert_item_async(struct slab_callback *callback);
void remove_item_async(struct slab_callback *callback);
void remove_and_add_item_async(struct slab_callback *callback);

off_t item_page_num(struct slab *s, size_t idx);
void mark_page_hot(struct slab *s, size_t page_idx);
/* Same, returning whether the bit was already set. */
int mark_page_hot_test(struct slab *s, size_t page_idx);
/* Reinsertion on read: decide and issue a copy for the record just read. */
void reins_on_read_consider(struct slab_callback *callback,
                            struct item_metadata *meta);

/*
 * Recovery: read every slab header, rebuild both trees, delete the files that
 * are not reachable from ROOT. Returns the number of live slabs, exposed
 * through slab_recovered() for the per-slab index scans.
 */
int rebuild_slabs(int filenum, struct dirent **file_list);
size_t slab_recovered(struct slab ***out);
int create_root_slab(void);
#endif
