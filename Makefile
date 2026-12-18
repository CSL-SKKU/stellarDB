CC=clang  #If you use GCC, add -fno-strict-aliasing to the CFLAGS because the Google BTree does weird stuff
#CFLAGS=-Wall -O0 -ggdb3
CFLAGS=-O2 -ggdb3 -Wall -I.

CXX=clang++
CXXFLAGS=${CFLAGS}

# 기본값 설정
BENCH ?= ycsb_c_zipfian
PAGE_CACHE_SIZE ?= "(PAGE_SIZE * 2097152)" # Default 8 GiB
STELLAR_DEBUG ?= 0
REBALANCE_THRESHOLD ?= 5.0
STAT_TOMBSTONE ?= 0

# 매크로 전달
CFLAGS += -DSELECTED_BENCH=$(BENCH) -DSELECTED_PAGE_CACHE_SIZE=$(PAGE_CACHE_SIZE) \
	-DDEBUG=$(STELLAR_DEBUG) \
	-DREBALANCE_THRESHOLD=$(REBALANCE_THRESHOLD)
ifeq ($(STAT_TOMBSTONE),1)
CFLAGS += -DSTAT_TOMBSTONE
endif
ifneq ($(REALKEY_FILE_PATH),)
CFLAGS += -DREALKEY_FILE_PATH=\"$(REALKEY_FILE_PATH)\"
endif

LDLIBS=-lm -lpthread -lstdc++

INDEXES_OBJ=indexes/rbtree.o indexes/btree.o indexes/tnt_centree.o indexes/tnt_subtree.o indexes/tnt_balance.o indexes/tnt_prune.o
OTHERS_OBJ=config.o slab.o freelist.o ioengine.o pagecache.o stats.o random.o slabworker.o workload-common.o workload-ycsb.o workload-dbbench.o workload-bgwork.o workload-production.o workload-locality.o workload-latency.o utils.o rcu.o in-memory-index-tnt.o fsst.o db_bench.o ${INDEXES_OBJ}
MAIN_OBJ=main.o ${OTHERS_OBJ} 

.PHONY: all test clean

all: makefile.dep main

TEST_BINS = test/test_main test/test_crash_recovery
test: $(TEST_BINS)

# Test observations and fault injection never enter normal benchmark objects.
TEST_OTHERS_OBJ=$(addprefix .build/test/,${OTHERS_OBJ})
TEST_CFLAGS=${CFLAGS} -DSTELLAR_TESTING=1
.build/test/%.o: %.c
	@mkdir -p $(dir $@)
	${CC} ${TEST_CFLAGS} -MMD -MP -c $< -o $@
.build/test/%.o: %.cc
	@mkdir -p $(dir $@)
	${CXX} ${TEST_CFLAGS} -MMD -MP -c $< -o $@
-include $(wildcard .build/test/*.d .build/test/indexes/*.d .build/test/test/*.d)

test/test_main: .build/test/test/main.o ${TEST_OTHERS_OBJ}
test/test_crash_recovery: .build/test/test/crash_recovery.o ${TEST_OTHERS_OBJ}
$(TEST_BINS):
	${CC} $^ ${CFLAGS} ${LDLIBS} -o $@

makefile.dep: Makefile *.[Cch] indexes/*.[ch] indexes/*.cc
	for i in *.[Cc]; do ${CC} -MM "$${i}" ${CFLAGS}; done > $@
	for i in indexes/*.c; do ${CC} -MM "$${i}" -MT $${i%.c}.o ${CFLAGS}; done >> $@
	for i in indexes/*.cc; do ${CXX} -MM "$${i}" -MT $${i%.cc}.o ${CXXFLAGS}; done >> $@
	#find ./ -type f \( -iname \*.c -o -iname \*.cc \) | parallel clang -MM "{}" -MT "{.}".o > makefile.dep #If you find that the lines above take too long...

ifneq ($(MAKECMDGOALS),clean)
-include makefile.dep
endif

main: $(MAIN_OBJ)

clean:
	rm -rf .build/test
	rm -f *.o indexes/*.o test/*.o main $(TEST_BINS) makefile.dep
