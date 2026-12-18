#ifndef STELLAR_RCU_H
#define STELLAR_RCU_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef void (*rcu_callback_t)(void *payload);

struct rcu_ctx {
    /*
     * Monotonically increasing generation.
     * ptr slot = epoch & 1.
     */
    uint64_t epoch;

    uint64_t readers[2];

    /* Only one writer, including its synchronous grace-period cleanup. */
    bool writer_busy;

    /*
     * -1: no grace period pending
     *  0/1: waiting for readers of this slot
     */
    int pending_phase;

    rcu_callback_t callback;
    void *payload;

    /* Writer-owned list of pointers changed in the pending generation. */
    struct rcu_ptr *updated_ptrs;
};

/* Readers use their registered slot. The writer updates the inactive slot. */
struct rcu_ptr {
    void *ptr[2];

    /* Intrusive writer-only bookkeeping; readers never touch these fields. */
    struct rcu_ptr *updated_next;
};

struct rcu_writer {
    struct rcu_ctx *ctx;

    uint64_t old_epoch;
    uint64_t new_epoch;

    unsigned old_phase;
    unsigned new_phase;
};


/*
 * Initialize context.
 */
void rcu_init(struct rcu_ctx *ctx);


/* Pair rcu_read_in with rcu_read_out. Read sections cannot nest. */
void rcu_read_in(struct rcu_ctx *ctx);
void rcu_read_out(struct rcu_ctx *ctx);

void *rcu_read_ptr(struct rcu_ctx *ctx, struct rcu_ptr *ptr);

/* Block publication throughout the traversal. */
void *rcu_current_ptr(struct rcu_ctx *ctx, struct rcu_ptr *ptr);


/* Only one writer may enter. Do not hold the root or slab lock while waiting. */
struct rcu_writer rcu_writer_in(struct rcu_ctx *ctx);

/*
 * Read/write the inactive pointer slot being constructed.
 */
void *rcu_writer_ptr(struct rcu_writer *writer, struct rcu_ptr *ptr);

void rcu_writer_set_ptr(struct rcu_writer *writer, struct rcu_ptr *ptr, void *value);

/*
 * Discard an unpublished generation and release the writer. All pointers
 * changed with rcu_writer_set_ptr() are restored to the current generation.
 */
void rcu_writer_abort(struct rcu_ctx *ctx, struct rcu_writer *writer);


/* Wait for readers, mirror pointers, then run the callback. It must not reenter the writer. */
void rcu_writer_publish(struct rcu_ctx *ctx,
                        struct rcu_writer *writer,
                        rcu_callback_t callback,
                        void *payload);

/* Finish outside the publication lock and any read section on this context. */
void rcu_writer_publish_deferred(struct rcu_ctx *ctx,
                                 struct rcu_writer *writer,
                                 rcu_callback_t callback,
                                 void *payload);
void rcu_writer_finish_deferred(struct rcu_ctx *ctx,
                                struct rcu_writer *writer);

/* Initialize both slots to the same pointer. */
void rcu_ptr_init(struct rcu_ptr *ptr, void *value);

#endif
