#ifndef PAGE_CACHE_H
#define PAGE_CACHE_H 1

typedef struct index_entry pagecache_entry_t;

#if PAGECACHE_INDEX == RBTREE

#include "indexes/rbtree.h"
typedef rbtree hash_t;
#define tree_create() rbtree_create()
#define tree_lookup(h, hash) rbtree_lookup((h), (void *)(hash), pointer_cmp)
#define tree_delete(h, hash, old_entry) \
  rbtree_delete((h), (void *)(hash), pointer_cmp);
#define tree_insert(h, hash, old_entry, dst, lru_entry)            \
  do {                                                             \
    pagecache_entry_t new_entry = {.page = dst, .lru = lru_entry}; \
    rbtree_insert((h), (void *)(hash), &new_entry, pointer_cmp);   \
  } while (0)

#elif PAGECACHE_INDEX == BTREE

#include "indexes/btree.h"
typedef btree_t *hash_t;
#define tree_create() btree_create()
#define tree_lookup(h, hash)                                                 \
  ({                                                                         \
    int res =                                                                \
        btree_find((h), (unsigned char *)&(hash), sizeof(hash), &tmp_entry); \
    res ? &tmp_entry : NULL;                                                 \
  })
#define tree_delete(h, hash, old_entry)                        \
  do {                                                         \
    btree_delete((h), (unsigned char *)&(hash), sizeof(hash)); \
  } while (0);
#define tree_insert(h, hash, old_entry, dst, lru_entry)                    \
  do {                                                                     \
    pagecache_entry_t new_entry = {.page = dst, .lru = lru_entry};         \
    btree_insert((h), (unsigned char *)&(hash), sizeof(hash), &new_entry); \
  } while (0)

#endif

struct lru {
  struct lru *prev;
  struct lru *next;
  uint64_t hash;
  void *page;
  void *slab;
  /* One bit per record slot (at most 64). Owned by the page's I/O worker,
   * just like the page bytes; valid whenever contains_data is set. */
  uint64_t tombstones;
  int hot_page_checked;
  int contains_data;
  int dirty;
};

struct pagecache {
  char *cached_data;
  hash_t hash_to_page;
  struct lru *used_pages, *oldest_page, *newest_page;
  size_t used_page_size;
};

void page_cache_init(struct pagecache *p);
/* Decode persisted headers once on cache fill, before publishing contains_data. */
void page_cache_load_tombstones(struct lru *lru, size_t item_size);

static inline int page_cache_is_tombstone(const struct lru *lru, size_t slot) {
  assert(slot < 64);
  return (lru->tombstones & (UINT64_C(1) << slot)) != 0;
}

static inline void page_cache_set_tombstone(struct lru *lru, size_t slot,
                                           int tombstone) {
  assert(slot < 64);
  uint64_t bit = UINT64_C(1) << slot;
  if (tombstone)
    lru->tombstones |= bit;
  else
    lru->tombstones &= ~bit;
}
int get_page(struct pagecache *p, uint64_t hash, void **page, struct lru **lru);
int get_page_with_slab(struct pagecache *p, uint64_t hash, void **page,
                       struct lru **lru, struct slab *s);
int get_page_for_file(struct pagecache *p, uint64_t hash, uint64_t size,
                      void **page, struct lru **lru);
#endif
