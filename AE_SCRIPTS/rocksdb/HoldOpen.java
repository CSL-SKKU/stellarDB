import java.nio.file.Files;
import java.nio.file.Paths;
import java.time.Instant;
import java.util.Properties;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import org.rocksdb.RocksDB;
import site.ycsb.db.rocksdb.RocksDBClient;

public class HoldOpen {
    private static final String[] METRICS = {
        "num-running-compactions", "compaction-pending", "num-running-flushes",
        "mem-table-flush-pending", "estimate-pending-compaction-bytes"
    };

    private static void awaitIdle(long poll, long stable, long timeout) throws Exception {
        var field = RocksDBClient.class.getDeclaredField("rocksDb");
        field.setAccessible(true);
        RocksDB db = (RocksDB) field.get(null);
        long start = System.nanoTime();
        long idleSince = -1;
        while (true) {
            boolean idle = true;
            StringBuilder log = new StringBuilder();
            for (String name : METRICS) {
                long value = db.getAggregatedLongProperty("rocksdb." + name);
                log.append(" ").append(name).append("=").append(value);
                if (value != 0) idle = false;
            }
            long errors = db.getAggregatedLongProperty("rocksdb.background-errors");
            long elapsed = System.nanoTime() - start;
            if (!idle) idleSince = -1;
            else if (idleSince < 0) idleSince = elapsed;
            long quiet = idle ? elapsed - idleSince : 0;
            System.out.println(Instant.now() + log.toString() + " background-errors=" + errors
                + " idle_ms=" + TimeUnit.NANOSECONDS.toMillis(quiet));
            if (errors != 0) throw new IllegalStateException("RocksDB background errors");
            if (elapsed >= timeout) throw new TimeoutException("RocksDB idle timeout");
            if (quiet >= stable) return;
            TimeUnit.NANOSECONDS.sleep(Math.min(poll, timeout - elapsed));
        }
    }

    public static void main(String[] args) throws Exception {
        if (!Files.isRegularFile(Paths.get(args[0], "CURRENT"))) {
            throw new IllegalStateException("Missing loaded RocksDB at " + args[0]);
        }
        long poll = TimeUnit.SECONDS.toNanos(Long.parseLong(args[1]));
        long stable = TimeUnit.SECONDS.toNanos(Long.parseLong(args[2]));
        long timeout = TimeUnit.SECONDS.toNanos(Long.parseLong(args[3]));
        Properties props = new Properties();
        props.setProperty("rocksdb.dir", args[0]);
        RocksDBClient client = new RocksDBClient();
        client.setProperties(props);
        client.init();
        try {
            System.out.println(Instant.now() + " opened " + args[0]);
            awaitIdle(poll, stable, timeout);
        } finally {
            client.cleanup();
            System.out.println(Instant.now() + " closed");
        }
    }
}
