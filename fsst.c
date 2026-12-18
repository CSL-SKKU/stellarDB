#include "headers.h"
#include <errno.h>

static char *gc_buf;
static _Atomic int fsst_started, fsst_stop_requested, fsst_stopped;

void fsst_worker_request_stop(void) {
  atomic_store_explicit(&fsst_stop_requested, 1, memory_order_release);
}

int fsst_worker_stopped(void) {
  return !atomic_load_explicit(&fsst_started, memory_order_acquire) ||
         atomic_load_explicit(&fsst_stopped, memory_order_acquire);
}
int cur = 0;

void cb_gc(struct slab_callback *cb, void *item){
  free(cb->item);
  free(cb);
}

tree_entry_t *pick_garbage_node() { return tnt_traverse_use_seq(cur++); }

#define HOT_BATCH 128

static void *fsst_worker(void *pdata) {
  //tnt_rebalancing();

  while (1) {
    if (atomic_load_explicit(&fsst_stop_requested, memory_order_acquire)) break;
    if (bgq_is_empty(GC)) {
      goto fsst_sleep;
    }

  if (!bgq_is_empty(GC)) {
    for (int j = 0; j < HOT_BATCH; j++) {
      if (atomic_load_explicit(&fsst_stop_requested, memory_order_acquire)) goto stopped;
      struct slab *s = (struct slab*)bgq_dequeue(GC);

      if (!s) goto fsst_sleep;

      /* Slot pages only: the file's last page is the header. */
      size_t num_words = ((slab_data_size(s) / PAGE_SIZE) + 63) / 64;
      struct slab_callback *cb;
      centree_node node = (centree_node)s->centree_node;

      /* Pin a live, full source slab for the batch. */
      R_LOCK(&s->tree_lock);
      if (atomic_load_explicit(&node->removed, memory_order_acquire) ||
          atomic_load_explicit(&s->superseded, memory_order_acquire) ||
          !atomic_load_explicit(&s->full, memory_order_acquire)) {
        R_UNLOCK(&s->tree_lock);
        atomic_store_explicit(&s->queued, 0, memory_order_relaxed);
        continue;
      }
      __sync_fetch_and_add(&s->read_ref, 1);
      R_UNLOCK(&s->tree_lock);

      size_t nread = pread(s->fd, gc_buf, slab_data_size(s), 0);
      if (nread < 0) perror("pread GC");

      for (size_t w = 0; w < num_words; w++) {
        uint64_t word = __atomic_load_n(&s->hot_bits[w], __ATOMIC_RELAXED);
        if (word == 0) {
          // 이 워드에 세트된 비트가 하나도 없으므로, 다음 워드로
          continue;
        }

        __atomic_store_n(&s->hot_bits[w], 0ULL, __ATOMIC_RELAXED);

        while (word != 0) {
          struct tree_entry *tree;
          index_entry_t *c, *e;
          struct item_metadata *meta;
          uint32_t src_idx;

          int bit_pos = __builtin_ctzll(word);
          size_t page_idx = w * 64 + (size_t)bit_pos;
          off_t offset = (off_t)page_idx * PAGE_SIZE;

          // 페이지 안에 들어 있는 KV 개수
          size_t num_kvs = PAGE_SIZE / s->item_size;

          // 페이지 내 모든 KV를 순회
          for (size_t kv_i = 0; kv_i < num_kvs; kv_i++) {
            size_t slot_idx = page_idx * num_kvs + kv_i;
            cb = malloc(sizeof(*cb));
            if (!cb) {
              perror("slab_callback malloc 실패");
              exit(1);
            }

            cb->cb       = cb_gc;        // 실제 실행할 콜백 함수 포인터
            cb->cb_cb    = NULL;
            cb->payload  = NULL;
            cb->slab     = s;
            cb->slab_idx = slot_idx;
            cb->fsst_slab = NULL;
            cb->fsst_idx = -1;

            cb->item = malloc(s->item_size);
            if (!cb->item) {
              perror("item malloc 실패");
              exit(1);
            }
            memcpy(cb->item, &gc_buf[offset + kv_i * s->item_size],
                   s->item_size);

            meta = (struct item_metadata *)cb->item;
            if (item_is_legacy(meta))
              die("Reinsertion encountered legacy item metadata\n");
            
            /* empty slot; no need for reinsertion */
            if (item_is_empty(meta)) goto skip;
            TEST_STAT_INC(reins_examined);
            report_event(REPORT_REINSERTION);

            /* Check retirement under tree_lock before using the index. */
            R_LOCK(&s->tree_lock);
            if (atomic_load_explicit(&node->removed, memory_order_acquire) ||
                atomic_load_explicit(&s->superseded, memory_order_acquire)) {
              R_UNLOCK(&s->tree_lock);
              free(cb->item);
              free(cb);
              goto slab_done;
            }
            c = tnt_index_lookup_utree(s->subtree, cb->item);
            src_idx = c ? (uint32_t)c->slab_idx : 0;
            R_UNLOCK(&s->tree_lock);

            /* check if c is still indexed */
            if (!c) goto skip;

            /* inspect invalid/stale marker */
            {
              unsigned char v;
              const uint32_t p = src_idx;
              asm("btl %2, %1; setc %0" : "=qm"(v) : "m"(p), "Ir"(31));
              if (v == 1) goto skip;
            }

            /* c should be valid, check once more */
            {
              size_t size = item_stored_size(meta);
              char *item_key = &cb->item[sizeof(*meta)];
              uint64_t key = *(uint64_t *)item_key;
              /* Tombstones can have: size < s->item_size, so we only check
              * for oversized items */
              if (size > s->item_size)
                die("Oversized item during reinsertion: key=%lu size=%lu slot=%lu\n",
                    key, size, s->item_size);
              if (key > 100000000) {
                printf("key: %lu, pgoff: %lu, size: %lu\n", key, offset, size);
                printf("page_idx: %lu, kv_idx: %lu\n", page_idx, kv_i);
              }
            }
            
            /* Only copy the slot a read would return. */
            {
              index_entry_t *cur = tnt_index_lookup(cb, cb->item);
              int authoritative = cur != NULL && cur->slab == s &&
                                  GET_SIDX(cur->slab_idx) == slot_idx;

              tnt_index_lookup_unref(cur);
              if (!authoritative) goto skip;
            }
            /* The source this copy came from, for the split test and the completion. */
            cb->fsst_slab = s;
            cb->fsst_idx = slot_idx;

            /* Append a shy record. */
            e = NULL;
            tree = centree_lookup_and_reserve(cb->item, &cb->slab_idx, &e);
            cb->slab = tree->slab;
            if (cb->slab_idx == (uint64_t)-1) {
              /* The key is already at the leaf. Release the unused reservation. */
              slab_update_unref(cb->slab);
              goto skip;
            }
            item_mark_shy(meta);
            cb->cb = add_in_tree_for_reinsertion; /* decides at completion */
            cb->cb_cb = cb_gc;                    /* frees item and cb */
            cb->io_cb = add_item_async_cb1;
            cb->lru_entry = NULL;
            cb->io_cb(cb);
            TEST_STAT_INC(reins_issued);
            continue;
          skip:
            free(cb->item);
            free(cb);
          }

          word &= ~(1ULL << bit_pos);
        }
	//}
      }
slab_done:
      slab_read_unref(s);
      atomic_store_explicit(&s->queued, 0, memory_order_relaxed);
    }
  }
fsst_sleep:
    sleep(1);
  }
stopped:
  free(gc_buf);
  atomic_store_explicit(&fsst_stopped, 1, memory_order_release);
  return NULL;
}

void fsst_worker_init(void) {
  pthread_t t;
  gc_buf = aligned_alloc(PAGE_SIZE, cfg.max_file_size);
  atomic_store_explicit(&fsst_started, 1, memory_order_release);
  int error = pthread_create(&t, NULL, fsst_worker, NULL);
  if (error) die("Cannot start reinsertion worker: %s\n", strerror(error));
  pthread_detach(t);
}
