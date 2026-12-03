/*
 * Writes compressed kdb+ IPC messages produced by KX's Java client (javakdb,
 * Apache 2.0, github.com/KxSystems/javakdb) to tests/unit/compressed.json,
 * so the Python decompressor in plugin/scripts/kdbmig/qipc.py is checked
 * against an independent implementation of the algorithm.
 *
 * For each case it serializes the same value twice with javakdb:
 * compressed (serialize(2, x, true)) and plain (serialize(2, x, false)).
 * The test decompresses the first and requires the bytes of the second.
 *
 * Build and run (javakdb checked out at $JAVAKDB):
 *   javac -d out $JAVAKDB/javakdb/src/main/java/com/kx/*.java GenCompressed.java
 *   java -cp out GenCompressed ../compressed.json <javakdb commit>
 */
import com.kx.c;

import java.io.FileOutputStream;
import java.io.OutputStreamWriter;
import java.io.Writer;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.List;
import java.util.Random;

public class GenCompressed {
    static final String[] SYMS = {"AAPL", "MSFT", "IBM", "GOOG", "AMZN", "ORCL", "INTC"};

    record Case(String name, String q, Object value) {}

    static List<Case> cases() {
        List<Case> cs = new ArrayList<>();

        long[] til = new long[1000];
        for (int i = 0; i < til.length; i++) til[i] = i;
        cs.add(new Case("longs_til_1000", "til 1000", til));

        cs.add(new Case("longs_zero_1000", "1000#0", new long[1000]));

        byte[] runs = new byte[6000];
        for (int i = 0, v = 0; i < runs.length; v++) {
            int len = 1 + (v * 37) % 600;  // runs from 1 to 600 bytes: matches longer than 255
            for (int k = 0; k < len && i < runs.length; k++) runs[i++] = (byte) v;
        }
        cs.add(new Case("bytes_runs", "runs of 1 to 600 equal bytes", runs));

        String[] syms = new String[2000];
        for (int i = 0; i < syms.length; i++) syms[i] = SYMS[(i * 3 + i / 7) % SYMS.length];
        cs.add(new Case("syms_2000", "2000 symbols from 7 names", syms));

        StringBuilder sb = new StringBuilder();
        while (sb.length() < 3000) sb.append("select last price by sym from trade where date=2026.07.01; ");
        cs.add(new Case("text_3000", "a q query repeated, as a char vector", sb.substring(0, 3000).toCharArray()));

        double[] f = new double[600];
        for (int i = 0; i < f.length; i++) f[i] = i * 0.25;
        cs.add(new Case("floats_600", "0.25*til 600", f));

        Random rnd = new Random(42);
        String[] words = {"bid ", "ask ", "trade ", "quote ", "cancel ", "amend ", "fill ", "reject "};
        StringBuilder log = new StringBuilder();
        while (log.length() < 8000) log.append(words[rnd.nextInt(words.length)]);
        cs.add(new Case("text_words", "8000 chars of 8 words in pseudo-random order (seed 42): many short matches",
                log.substring(0, 8000).toCharArray()));

        rnd = new Random(7);
        int[] noise = new int[1500];
        for (int i = 0; i < noise.length; i++) noise[i] = rnd.nextInt();
        cs.add(new Case("ints_random", "1500 pseudo-random ints: incompressible, sent plain", noise));

        int n = 500;
        String[] tsym = new String[n];
        double[] price = new double[n];
        int[] size = new int[n];
        for (int i = 0; i < n; i++) {
            tsym[i] = SYMS[i % SYMS.length];
            price[i] = 100 + (i % 50) * 0.01;
            size[i] = 100 * (1 + i % 10);
        }
        cs.add(new Case("table_500", "([] sym; price; size) with 500 rows",
                new c.Flip(new c.Dict(new String[]{"sym", "price", "size"}, new Object[]{tsym, price, size}))));

        Object[] mixed = new Object[300];
        for (int i = 0; i < mixed.length; i++)
            mixed[i] = i % 2 == 0 ? ("row " + (i % 13)).toCharArray() : (Object) Long.valueOf(i % 13);
        cs.add(new Case("mixed_300", "general list of char vectors and longs", mixed));

        String[] keys = new String[400];
        long[] vals = new long[400];
        for (int i = 0; i < keys.length; i++) {
            keys[i] = String.format("account_%04d", i);
            vals[i] = i * 1000L;
        }
        cs.add(new Case("dict_400", "dictionary of 400 symbols to longs", new c.Dict(keys, vals)));
        return cs;
    }

    static String hex(byte[] b) {
        StringBuilder sb = new StringBuilder(b.length * 2);
        for (byte x : b) sb.append(String.format("%02x", x));
        return sb.toString();
    }

    public static void main(String[] args) throws Exception {
        String out = args[0];
        String commit = args[1];
        c k = new c();  // serialization only, no connection (treated as a remote peer)
        MessageDigest sha = MessageDigest.getInstance("SHA-256");
        try (Writer w = new OutputStreamWriter(new FileOutputStream(out), StandardCharsets.UTF_8)) {
            w.write("{\n  \"source\": \"KxSystems/javakdb " + commit + ", c.serialize(2, x, zip)\",\n");
            w.write("  \"cases\": [\n");
            List<Case> cs = cases();
            for (int i = 0; i < cs.size(); i++) {
                Case cse = cs.get(i);
                byte[] plain = k.serialize(2, cse.value(), false);
                byte[] zipped = k.serialize(2, cse.value(), true);
                w.write("    {\"name\": \"" + cse.name() + "\", \"q\": \"" + cse.q() + "\",\n");
                w.write("     \"compressed\": " + (zipped[2] == 1) + ", \"plain_len\": " + plain.length
                        + ", \"plain_sha256\": \"" + hex(sha.digest(plain)) + "\",\n");
                w.write("     \"message\": \"" + hex(zipped) + "\"}" + (i + 1 < cs.size() ? "," : "") + "\n");
            }
            w.write("  ]\n}\n");
        }
    }
}
