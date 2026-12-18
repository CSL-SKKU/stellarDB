/* Serve read and write requests from the crash recovery controller.
 * Usage: ./test/test_crash_recovery --mode create|open --directory PATH --reply-fd FD
 */
#include "headers.h"

#include <errno.h>
#include <getopt.h>
#include <inttypes.h>
#include <limits.h>
#include <math.h>
#include <stdarg.h>
#include <sys/file.h>

int print = 0, load = 0, rc_thr = 1;

#define TEST_SLOT_SIZE 128
#define VALUE_SIZE (TEST_SLOT_SIZE - sizeof(struct item_metadata) - sizeof(uint64_t))
#define LINE_SIZE 1024

_Static_assert(VALUE_SIZE == 96, "controller protocol requires the 64-bit record layout");

static int reply_fd = -1;
static pthread_mutex_t output_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t pending_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t pending_changed = PTHREAD_COND_INITIALIZER;
static size_t pending;

struct request {
  struct slab_callback cb; /* callback address is the request address */
  uint64_t id;
};

static void fail(const char *message) {
  fprintf(stderr, "crash-recovery client: %s\n", message);
  exit(1);
}

static void reply(const char *format, ...) {
  char line[LINE_SIZE];
  va_list ap;
  va_start(ap, format);
  int length = vsnprintf(line, sizeof(line), format, ap);
  va_end(ap);
  if (length < 0 || (size_t)length >= sizeof(line)) fail("response too long");
  pthread_mutex_lock(&output_lock);
  for (size_t sent = 0; sent < (size_t)length;) {
    ssize_t n = write(reply_fd, line + sent, length - sent);
    if (n < 0 && errno == EINTR) continue;
    if (n <= 0) {
      int error = n < 0 ? errno : EIO;
      fprintf(stderr, "crash-recovery client: write(reply_fd=%d) failed: "
                      "errno=%d (%s)\n", reply_fd, error, strerror(error));
      exit(1);
    }
    sent += (size_t)n;
  }
  pthread_mutex_unlock(&output_lock);
}

static uint64_t number(const char *text) {
  char *end;
  if (!text || !*text || *text == '-' || *text == '+') fail("invalid integer");
  errno = 0;
  unsigned long long value = strtoull(text, &end, 10);
  if (errno || *end) fail("invalid integer");
  return value;
}

static int hex_digit(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  return -1;
}

static void finish(struct request *r) {
  free(r->cb.item);
  free(r);
  pthread_mutex_lock(&pending_lock);
  pending--;
  pthread_cond_broadcast(&pending_changed);
  pthread_mutex_unlock(&pending_lock);
}

static void write_done(struct slab_callback *cb, void *item) {
  (void)item;
  struct request *r = (struct request *)cb;
  /* For an append, the engine calls this after index publication; for an
   * in-place write, after the page-write completion. This is not an fsync. */
  reply("ACK %" PRIu64 "\n", r->id);
  finish(r);
}

static void read_done(struct slab_callback *cb, void *item) {
  struct request *r = (struct request *)cb;
  const struct item_metadata *meta = item;
  if (!item) {
    reply("NOT_FOUND %" PRIu64 "\n", r->id);
  } else if (item_is_empty(meta) || item_is_legacy(meta) ||
             item_is_tombstone(meta) || item_key_size(meta) != sizeof(uint64_t) ||
             meta->value_size != VALUE_SIZE) {
    /* Validate lengths before dereferencing or exporting record bytes. */
    reply("ERROR %" PRIu64 " invalid_record_metadata\n", r->id);
  } else {
    uint64_t key;
    const unsigned char *value = (const unsigned char *)(meta + 1);
    memcpy(&key, value, sizeof(key));
    value += sizeof(key);
    char hex[2 * VALUE_SIZE + 1];
    static const char digits[] = "0123456789abcdef";
    for (size_t i = 0; i < VALUE_SIZE; i++) {
      hex[2 * i] = digits[value[i] >> 4];
      hex[2 * i + 1] = digits[value[i] & 15];
    }
    hex[2 * VALUE_SIZE] = '\0';
    reply("VALUE %" PRIu64 " %" PRIu64 " %s\n", r->id, key, hex);
  }
  finish(r);
}

static void drain(void) {
  pthread_mutex_lock(&pending_lock);
  while (pending) pthread_cond_wait(&pending_changed, &pending_lock);
  pthread_mutex_unlock(&pending_lock);
  slab_workers_drain_distributors();
}

static void submit(char **args, size_t count) {
  int get = !strcmp(args[0], "GET");
  int del = !strcmp(args[0], "DELETE");
  int add = !strcmp(args[0], "ADD");
  int put = !strcmp(args[0], "PUT");
  if ((!get && !del && !add && !put) || count != (get || del ? 3U : 4U))
    fail("invalid request");
  uint64_t id = number(args[1]), key = number(args[2]);
  struct request *r = calloc(1, sizeof(*r));
  unsigned char *record = calloc(1, TEST_SLOT_SIZE);
  if (!r || !record) fail("out of memory");
  struct item_metadata *meta = (void *)record;
  item_init(meta, sizeof(key), VALUE_SIZE);
  memcpy(meta + 1, &key, sizeof(key));
  if (add || put) {
    if (strlen(args[3]) != 2 * VALUE_SIZE) fail("invalid value length");
    unsigned char *value = record + sizeof(*meta) + sizeof(key);
    for (size_t i = 0; i < VALUE_SIZE; i++) {
      int hi = hex_digit(args[3][2 * i]), lo = hex_digit(args[3][2 * i + 1]);
      if (hi < 0 || lo < 0) fail("invalid value encoding");
      value[i] = (unsigned char)((hi << 4) | lo);
    }
  }
  r->id = id;
  r->cb.item = record;
  r->cb.fsst_idx = UINT64_MAX;
  r->cb.cb = get ? read_done : write_done;
  pthread_mutex_lock(&pending_lock);
  pending++;
  pthread_mutex_unlock(&pending_lock);
  if (get) kv_read_async(&r->cb);
  else if (del) kv_remove_async(&r->cb);
  else if (add) kv_add_async(&r->cb);
  else kv_upsert_async(&r->cb);
}

int main(int argc, char **argv) {
  const char *mode = NULL, *directory = NULL;
  int events_fd = -1;
  unsigned workers = 1, distributors = 1;
  init_default_config(&cfg);
  cfg.kv_size = TEST_SLOT_SIZE;
  cfg.max_file_size = 128 * 1024;
  cfg.page_cache_size = 32 * 1024 * 1024;
  cfg.rebalance_threshold = 0.5;
  cfg.prune_stale_ratio = 0.01;
  cfg.reins_multiplier = 0;
  cfg.maintenance_period_ms = 10;
  static const struct option options[] = {
    {"mode", required_argument, NULL, 'm'},
    {"directory", required_argument, NULL, 'D'},
    {"reply-fd", required_argument, NULL, 'f'},
    {"segment-size", required_argument, NULL, 's'},
    {"workers", required_argument, NULL, 'w'},
    {"distributors", required_argument, NULL, 'd'},
    {"maintenance", required_argument, NULL, 'M'},
    {"events-fd", required_argument, NULL, 'E'},
    {"rebalance-threshold", required_argument, NULL, 'R'},
    {"prune-threshold", required_argument, NULL, 'P'},
    {"reins-multiplier", required_argument, NULL, 'I'},
    {"maintenance-ms", required_argument, NULL, 'T'},
    {NULL, 0, NULL, 0}
  };
  int option;
  while ((option = getopt_long(argc, argv, "", options, NULL)) != -1) {
    uint64_t n;
    switch (option) {
      case 'm': mode = optarg; break;
      case 'D': directory = optarg; break;
      case 'M':
        cfg.with_rebal = !strcmp(optarg, "rebal") || !strcmp(optarg, "all");
        cfg.with_prune = !strcmp(optarg, "prune") || !strcmp(optarg, "all");
        cfg.with_reins = !strcmp(optarg, "reins") || !strcmp(optarg, "all");
        if (!cfg.with_rebal && !cfg.with_prune && !cfg.with_reins && strcmp(optarg, "off"))
          fail("maintenance must be off|rebal|prune|reins|all");
        break;
      case 'E':
        n = number(optarg);
        if (n < 3 || n > INT_MAX) fail("invalid events fd");
        events_fd = (int)n;
        break;
      case 'R': case 'P': case 'I': {
        char *end;
        double value = strtod(optarg, &end);
        if (end == optarg || *end || !isfinite(value) || value < 0 ||
            (option == 'P' && (value == 0 || value >= 1))) fail("invalid threshold");
        if (option == 'R') cfg.rebalance_threshold = value;
        if (option == 'P') cfg.prune_stale_ratio = value;
        if (option == 'I') cfg.reins_multiplier = value;
        break;
      }
      case 'T':
        cfg.maintenance_period_ms = number(optarg);
        if (!cfg.maintenance_period_ms) fail("maintenance interval must be positive");
        break;
      case 'f':
        n = number(optarg);
        if (n < 3 || n > INT_MAX) fail("invalid protocol fd");
        reply_fd = (int)n;
        break;
      case 's': cfg.max_file_size = number(optarg); break;
      case 'w': case 'd':
        n = number(optarg);
        if (!n || n > 64) fail("worker/distributor count must be 1..64");
        if (option == 'w') workers = (unsigned)n;
        else distributors = (unsigned)n;
        break;
      default: fail("invalid option");
    }
  }
  if (!mode || !directory || !*directory || reply_fd < 0 || optind != argc ||
      (strcmp(mode, "create") && strcmp(mode, "open")))
    fail("required: --mode create|open --directory PATH --reply-fd FD");
  /* Report a closed controller pipe as EPIPE instead of an unexplained signal. */
  if (signal(SIGPIPE, SIG_IGN) == SIG_ERR) fail("cannot configure SIGPIPE");
  if (cfg.max_file_size < PAGE_SIZE || cfg.max_file_size % PAGE_SIZE ||
      cfg.max_file_size > 64UL * 1024 * 1024 || !validate_runtime_config(&cfg))
    fail("invalid storage configuration");
  cfg.directory = directory;
  /* create refuses any existing path; open requires ROOT. No automatic
   * fallback to creation, and no benchmark repopulation on either path. */
  if (!strcmp(mode, "create") && mkdir(directory, 0700) != 0)
    fail("create requires a new database directory");
  int dirfd = open(directory, O_RDONLY | O_DIRECTORY);
  if (dirfd < 0) fail("cannot open database directory");
  if (!strcmp(mode, "open")) {
    int root = openat(dirfd, "ROOT", O_RDONLY);
    if (root < 0) fail("open requires an existing readable ROOT");
    close(root);
  }
  int lockfd = openat(dirfd, ".crash-test.lock", O_RDWR | O_CREAT, 0600);
  if (lockfd < 0 || flock(lockfd, LOCK_EX | LOCK_NB)) fail("database is in use");
  close(dirfd);
  if (events_fd >= 0) {
    size_t size = TEST_EVENT_COUNT * sizeof(uint64_t);
    struct stat st;
    if (fstat(events_fd, &st) || !S_ISREG(st.st_mode) || st.st_size != (off_t)size)
      fail("invalid event counter file");
    uint64_t *events = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, events_fd, 0);
    if (events == MAP_FAILED) fail("cannot map event counters");
    test_set_event_counters(events);
    close(events_fd);
  }
  /* Enable only the ordinary periodic worker and on-read reinsertion path. */
  slab_workers_init(1, workers, distributors);
  if ((cfg.with_rebal || cfg.with_prune) && restructuring_worker_init())
    fail("cannot start maintenance worker");
  reply("READY 1 %zu %" PRIu64 "\n", get_database_size(), tnt_get_node_count());

  char line[LINE_SIZE];
  while (fgets(line, sizeof(line), stdin)) {
    if (!strchr(line, '\n')) fail("unterminated or oversized request");
    char *args[5], *save = NULL;
    size_t count = 0;
    for (char *word = strtok_r(line, " \r\n", &save); word;
         word = strtok_r(NULL, " \r\n", &save)) {
      if (count == 5) fail("too many request fields");
      args[count++] = word;
    }
    if (!count) fail("empty request");
    if (!strcmp(args[0], "STOP")) {
      if (count != 2) fail("invalid STOP");
      uint64_t id = number(args[1]);
      drain();
      reply("BYE %" PRIu64 "\n", id);
      return 0;
    }
    submit(args, count);
  }
  if (ferror(stdin)) {
    int error = errno;
    fprintf(stderr, "crash-recovery client: read(stdin) failed: errno=%d (%s)\n",
            error, strerror(error));
    return 1;
  }
  fail("controller closed without STOP");
  return 1;
}
