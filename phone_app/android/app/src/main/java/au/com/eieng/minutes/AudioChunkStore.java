package au.com.eieng.minutes;

import java.io.*;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.util.*;
import javax.crypto.Cipher;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/** Stage 4.3: durable phone-side store for recorded audio chunks. Plain Java so the JVM tests compile this SAME file.
 *  Format on the PC link: 16 kHz, mono, 16-bit PCM WAV, canonical 44-byte header (see audio_chunks.py).
 *  Layout: root/<session_id>/NNNNN.wla (sealed WAV), NNNNN.meta (hash, times, state, PC receipt), NNNNN.<start>.part (recording
 *  in progress: header + samples, finished or recovered into a chunk), gap-NNNN.meta, state.meta.
 *  Every write is temp file, flush, fsync, atomic rename. Audio is sealed with AES-256-GCM (key in the Android Keystore in the app),
 *  with the session id and sequence number as associated data, so a file cannot be swapped between chunks undetected.
 *  Limitation (stated in the docs): the .part file of the chunk being recorded (at most 30 s) is NOT sealed until the chunk completes. */
public final class AudioChunkStore {
    public static final int SAMPLE_RATE = 16000, BYTES_PER_SAMPLE = 2, HEADER_BYTES = 44;
    public static final int CHUNK_SAMPLES = 30 * SAMPLE_RATE;                    // 30 s
    public static final int MIN_CHUNK_SAMPLES = SAMPLE_RATE / 10;                // anything shorter than 100 ms is discarded
    public static final int MAX_CHUNKS = 2000;                                    // the PC refuses seq >= 2000
    public static final long MIN_FREE_BYTES = 200L * 1024 * 1024;                // the phone stops recording below this
    public static final Set<String> GAP_REASONS = new HashSet<>(Arrays.asList("INTERRUPTED_BY_CALL", "MICROPHONE_UNAVAILABLE", "APP_RESTARTED", "USER_PAUSED", "PERMISSION_REVOKED", "STORAGE_FULL", "OTHER"));

    /** Seals and opens whole chunk files. */
    public interface Sealer { byte[] seal(byte[] plain, byte[] aad) throws GeneralSecurityException; byte[] open(byte[] sealed, byte[] aad) throws GeneralSecurityException; }

    /** AES-256-GCM. The IV is chosen by the cipher (required for Keystore keys), stored in front of the ciphertext; file magic "WLA1". */
    public static final class AesGcmSealer implements Sealer {
        private static final byte[] MAGIC = {'W', 'L', 'A', '1'};
        private final SecretKey key;
        public AesGcmSealer(SecretKey key) { this.key = key; }
        @Override public byte[] seal(byte[] plain, byte[] aad) throws GeneralSecurityException {
            Cipher c = Cipher.getInstance("AES/GCM/NoPadding"); c.init(Cipher.ENCRYPT_MODE, key); c.updateAAD(aad);
            byte[] iv = c.getIV(); if (iv.length != 12) throw new GeneralSecurityException("IV");
            byte[] ct = c.doFinal(plain);
            byte[] out = new byte[4 + 12 + ct.length];
            System.arraycopy(MAGIC, 0, out, 0, 4); System.arraycopy(iv, 0, out, 4, 12); System.arraycopy(ct, 0, out, 16, ct.length);
            return out;
        }
        @Override public byte[] open(byte[] sealed, byte[] aad) throws GeneralSecurityException {
            if (sealed.length < 16 + 16 || sealed[0] != 'W' || sealed[1] != 'L' || sealed[2] != 'A' || sealed[3] != '1') throw new GeneralSecurityException("FORMAT");
            Cipher c = Cipher.getInstance("AES/GCM/NoPadding"); c.init(Cipher.DECRYPT_MODE, key, new GCMParameterSpec(128, sealed, 4, 12)); c.updateAAD(aad);
            return c.doFinal(sealed, 16, sealed.length - 16);
        }
    }

    public static final class StoreException extends IOException { public final String code; public StoreException(String code) { super(code); this.code = code; } }

    /** One finished chunk as the phone knows it. state: PENDING (not yet on the PC), STORED (PC receipt held, local audio deleted), CONFLICT, REJECTED. */
    public static final class Chunk {
        public final int seq; public final long startOffsetMs; public final int durationMs, bytes; public final String sha256, state, receipt, error; public final boolean fileExists;
        Chunk(int seq, long start, int dur, int bytes, String sha, String state, String receipt, String error, boolean fileExists) { this.seq = seq; startOffsetMs = start; durationMs = dur; this.bytes = bytes; sha256 = sha; this.state = state; this.receipt = receipt; this.error = error; this.fileExists = fileExists; }
    }
    public static final class Gap {
        public final int index; public final long startOffsetMs, endOffsetMs; public final String reason; public final boolean sent;
        Gap(int index, long s, long e, String reason, boolean sent) { this.index = index; startOffsetMs = s; endOffsetMs = e; this.reason = reason; this.sent = sent; }
    }

    private final File root; private final Sealer sealer;
    public AudioChunkStore(File root, Sealer sealer) { this.root = root; this.sealer = sealer; }

    // ------------------------------------------------------------------------------------------------ helpers
    static boolean uuidOk(String s) { return s != null && s.matches("[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"); }
    private File dir(String sid) throws StoreException {
        if (!uuidOk(sid)) throw new StoreException("INVALID_SESSION");
        File d = new File(root, sid); if (!d.isDirectory() && !d.mkdirs() && !d.isDirectory()) throw new StoreException("STORE_UNAVAILABLE"); return d;
    }
    private static String num(int seq) { return String.format(Locale.ROOT, "%05d", seq); }
    private static byte[] aad(String sid, int seq) { return (sid + ":" + seq).getBytes(StandardCharsets.US_ASCII); }
    public static byte[] wavHeader(int dataSize) {
        ByteBuffer b = ByteBuffer.allocate(HEADER_BYTES).order(ByteOrder.LITTLE_ENDIAN);
        b.put("RIFF".getBytes(StandardCharsets.US_ASCII)).putInt(36 + dataSize).put("WAVE".getBytes(StandardCharsets.US_ASCII)).put("fmt ".getBytes(StandardCharsets.US_ASCII))
         .putInt(16).putShort((short) 1).putShort((short) 1).putInt(SAMPLE_RATE).putInt(SAMPLE_RATE * BYTES_PER_SAMPLE).putShort((short) BYTES_PER_SAMPLE).putShort((short) 16)
         .put("data".getBytes(StandardCharsets.US_ASCII)).putInt(dataSize);
        return b.array();
    }
    /** Same rounding as the PC (audio_chunks.duration_ms_of): the announced duration must match the data. */
    public static int durationMsOf(int dataSize) { return (dataSize + 16) / 32; }
    public static String hex(byte[] d) { StringBuilder s = new StringBuilder(); for (byte x : d) s.append(String.format(Locale.ROOT, "%02x", x)); return s.toString(); }
    public static String sha256(byte[] d) { try { return hex(MessageDigest.getInstance("SHA-256").digest(d)); } catch (GeneralSecurityException e) { throw new IllegalStateException(e); } }

    static void writeAtomic(File target, byte[] data) throws IOException {
        File tmp = new File(target.getPath() + ".tmp");
        try (FileOutputStream out = new FileOutputStream(tmp)) { out.write(data); out.flush(); out.getFD().sync(); }
        try { java.nio.file.Files.move(tmp.toPath(), target.toPath(), java.nio.file.StandardCopyOption.ATOMIC_MOVE, java.nio.file.StandardCopyOption.REPLACE_EXISTING); }
        catch (IOException e) { tmp.delete(); throw new StoreException("WRITE_FAILED"); }
    }
    static byte[] readAll(File f) throws IOException {
        try (FileInputStream in = new FileInputStream(f)) { ByteArrayOutputStream o = new ByteArrayOutputStream(); byte[] b = new byte[65536]; int n; while ((n = in.read(b)) > 0) o.write(b, 0, n); return o.toByteArray(); }
    }
    private static Properties load(File f) throws IOException {
        Properties p = new Properties(); try (InputStream in = new FileInputStream(f)) { p.load(new InputStreamReader(in, StandardCharsets.UTF_8)); } return p;
    }
    private static void store(File f, Properties p) throws IOException {
        ByteArrayOutputStream o = new ByteArrayOutputStream(); try (java.io.Writer w = new OutputStreamWriter(o, StandardCharsets.UTF_8)) { p.store(w, null); } writeAtomic(f, o.toByteArray());
    }

    // ------------------------------------------------------------------------------------------------ recording
    /** One chunk being recorded. Samples are appended to a .part file as they arrive, so an app kill loses at most the last few seconds (see recover). */
    public final class Writer implements Closeable {
        public final String sid; public final int seq; public final long startOffsetMs;
        private final File part; private final RandomAccessFile raf; private int dataBytes; private long lastSync = System.nanoTime(); private boolean done;
        Writer(String sid, int seq, long start, File part) throws IOException { this.sid = sid; this.seq = seq; startOffsetMs = start; this.part = part; raf = new RandomAccessFile(part, "rw"); raf.write(wavHeader(0)); }
        public int samples() { return dataBytes / BYTES_PER_SAMPLE; }
        /** Appends whole 16-bit samples; returns how many samples fit before this chunk reaches 30 s (the caller starts the next chunk with the rest). */
        public int append(byte[] buf, int off, int lenBytes) throws IOException {
            if (done) throw new IllegalStateException("closed");
            int room = (CHUNK_SAMPLES - samples()) * BYTES_PER_SAMPLE, n = Math.min(room, lenBytes & ~1);
            raf.seek(HEADER_BYTES + dataBytes); raf.write(buf, off, n); dataBytes += n;
            if (System.nanoTime() - lastSync > 2_000_000_000L) { raf.getFD().sync(); lastSync = System.nanoTime(); }
            return n / BYTES_PER_SAMPLE;
        }
        public boolean full() { return samples() >= CHUNK_SAMPLES; }
        /** Seals the chunk. Returns null when it was too short to keep (the .part is deleted). */
        public Chunk finish() throws IOException {
            if (done) throw new IllegalStateException("closed"); done = true; raf.close();
            return finishPart(sid, seq, startOffsetMs, part);
        }
        /** Stops without sealing (the .part stays and is recovered later). */
        @Override public void close() throws IOException { if (!done) { done = true; raf.getFD().sync(); raf.close(); } }
    }

    public Writer begin(String sid, long startOffsetMs) throws IOException {
        File d = dir(sid); int seq = nextSeq(sid);
        if (seq >= MAX_CHUNKS) throw new StoreException("SESSION_FULL");
        if (startOffsetMs < 0) throw new StoreException("INVALID_OFFSET");
        if (d.getUsableSpace() < MIN_FREE_BYTES) throw new StoreException("STORAGE_FULL");
        return new Writer(sid, seq, startOffsetMs, new File(d, num(seq) + "." + startOffsetMs + ".part"));
    }

    private Chunk finishPart(String sid, int seq, long start, File part) throws IOException {
        long len = part.length(); int data = (int) Math.max(0, len - HEADER_BYTES) & ~1;
        if (data / BYTES_PER_SAMPLE < MIN_CHUNK_SAMPLES) { part.delete(); return null; }
        byte[] pcm = new byte[data];
        try (RandomAccessFile r = new RandomAccessFile(part, "r")) { r.seek(HEADER_BYTES); r.readFully(pcm); }
        byte[] wav = new byte[HEADER_BYTES + data]; System.arraycopy(wavHeader(data), 0, wav, 0, HEADER_BYTES); System.arraycopy(pcm, 0, wav, HEADER_BYTES, data);
        String sha = sha256(wav); File d = dir(sid);
        byte[] sealed; try { sealed = sealer.seal(wav, aad(sid, seq)); } catch (GeneralSecurityException e) { throw new StoreException("SEAL_FAILED"); }
        writeAtomic(new File(d, num(seq) + ".wla"), sealed);
        Properties p = new Properties(); p.setProperty("seq", "" + seq); p.setProperty("start_offset_ms", "" + start); p.setProperty("duration_ms", "" + durationMsOf(data));
        p.setProperty("bytes", "" + wav.length); p.setProperty("sha256", sha); p.setProperty("state", "PENDING");
        store(new File(d, num(seq) + ".meta"), p);
        part.delete();      // only after the sealed file and its record are durable
        return chunkOf(sid, seq);
    }

    /** After an app kill: turns every leftover .part into a chunk (truncated to whole samples). Returns how many chunks were recovered. */
    public int recover(String sid) throws IOException {
        File d = dir(sid); File[] parts = d.listFiles((x, n) -> n.matches("[0-9]{5}\\.[0-9]{1,16}\\.part")); int kept = 0;
        if (parts == null) return 0; Arrays.sort(parts);
        for (File f : parts) {
            String[] n = f.getName().split("\\.");
            if (finishPart(sid, Integer.parseInt(n[0]), Long.parseLong(n[1]), f) != null) kept++;
        }
        return kept;
    }

    // ------------------------------------------------------------------------------------------------ reading
    public int nextSeq(String sid) throws IOException {
        int max = -1; File[] fs = dir(sid).listFiles(); if (fs != null) for (File f : fs) { String n = f.getName(); if (n.length() >= 5 && n.substring(0, 5).matches("[0-9]{5}") && (n.endsWith(".meta") || n.endsWith(".part") || n.endsWith(".wla"))) max = Math.max(max, Integer.parseInt(n.substring(0, 5))); }
        return max + 1;
    }
    private Chunk chunkOf(String sid, int seq) throws IOException {
        File d = dir(sid); Properties p = load(new File(d, num(seq) + ".meta"));
        return new Chunk(seq, Long.parseLong(p.getProperty("start_offset_ms")), Integer.parseInt(p.getProperty("duration_ms")), Integer.parseInt(p.getProperty("bytes")), p.getProperty("sha256"), p.getProperty("state"), p.getProperty("receipt"), p.getProperty("error"), new File(d, num(seq) + ".wla").isFile());
    }
    public List<Chunk> chunks(String sid) throws IOException {
        List<Chunk> out = new ArrayList<>(); File[] fs = dir(sid).listFiles((x, n) -> n.matches("[0-9]{5}\\.meta")); if (fs == null) return out; Arrays.sort(fs);
        for (File f : fs) out.add(chunkOf(sid, Integer.parseInt(f.getName().substring(0, 5)))); return out;
    }
    /** The WAV exactly as announced: decrypted and re-checked against the recorded SHA-256. Fails if the file is missing or was changed. */
    public byte[] read(String sid, int seq) throws IOException {
        Chunk c = chunkOf(sid, seq); File f = new File(dir(sid), num(seq) + ".wla");
        if (!f.isFile()) throw new StoreException("AUDIO_FILE_MISSING");
        byte[] wav; try { wav = sealer.open(readAll(f), aad(sid, seq)); } catch (GeneralSecurityException e) { throw new StoreException("AUDIO_FILE_DAMAGED"); }
        if (wav.length != c.bytes || !sha256(wav).equals(c.sha256)) throw new StoreException("AUDIO_FILE_DAMAGED");
        return wav;
    }
    public long lastEndMs(String sid) throws IOException { long end = 0; for (Chunk c : chunks(sid)) end = Math.max(end, c.startOffsetMs + c.durationMs); return end; }
    public long totalAudioMs(String sid) throws IOException { long t = 0; for (Chunk c : chunks(sid)) t += c.durationMs; return t; }

    // ------------------------------------------------------------------------------------------------ delivery state
    /** The PC's receipt is held: record it and only then delete the phone's copy of the audio. Idempotent. */
    public void markStored(String sid, int seq, String receiptJson) throws IOException {
        File d = dir(sid); File m = new File(d, num(seq) + ".meta"); Properties p = load(m);
        if (receiptJson == null || receiptJson.length() > 4096) throw new StoreException("INVALID_RECEIPT");
        if ("STORED".equals(p.getProperty("state"))) { if (!receiptJson.equals(p.getProperty("receipt"))) throw new StoreException("RECEIPT_CONFLICT"); return; }
        p.setProperty("state", "STORED"); p.setProperty("receipt", receiptJson); p.remove("error"); store(m, p);
        new File(d, num(seq) + ".wla").delete();
    }
    public void markProblem(String sid, int seq, String state, String code) throws IOException {
        if (!"CONFLICT".equals(state) && !"REJECTED".equals(state)) throw new StoreException("INVALID_STATE");
        File m = new File(dir(sid), num(seq) + ".meta"); Properties p = load(m); if ("STORED".equals(p.getProperty("state"))) return;
        p.setProperty("state", state); p.setProperty("error", code == null ? "" : code); store(m, p);
    }
    /** A person asks to try a REJECTED/CONFLICT chunk again (never automatic). */
    public void retryProblem(String sid, int seq) throws IOException {
        File m = new File(dir(sid), num(seq) + ".meta"); Properties p = load(m);
        if ("CONFLICT".equals(p.getProperty("state")) || "REJECTED".equals(p.getProperty("state"))) { p.setProperty("state", "PENDING"); p.remove("error"); store(m, p); }
    }

    // ------------------------------------------------------------------------------------------------ gaps
    public int addGap(String sid, long start, long end, String reason) throws IOException {
        if (!GAP_REASONS.contains(reason) || start < 0 || end <= start) throw new StoreException("INVALID_GAP");
        File d = dir(sid); int idx = 0; File[] fs = d.listFiles((x, n) -> n.matches("gap-[0-9]{4}\\.meta")); if (fs != null) for (File f : fs) idx = Math.max(idx, Integer.parseInt(f.getName().substring(4, 8)) + 1);
        Properties p = new Properties(); p.setProperty("start_offset_ms", "" + start); p.setProperty("end_offset_ms", "" + end); p.setProperty("reason", reason); p.setProperty("sent", "false");
        store(new File(d, String.format(Locale.ROOT, "gap-%04d.meta", idx)), p); return idx;
    }
    public List<Gap> gaps(String sid) throws IOException {
        List<Gap> out = new ArrayList<>(); File[] fs = dir(sid).listFiles((x, n) -> n.matches("gap-[0-9]{4}\\.meta")); if (fs == null) return out; Arrays.sort(fs);
        for (File f : fs) { Properties p = load(f); out.add(new Gap(Integer.parseInt(f.getName().substring(4, 8)), Long.parseLong(p.getProperty("start_offset_ms")), Long.parseLong(p.getProperty("end_offset_ms")), p.getProperty("reason"), "true".equals(p.getProperty("sent")))); }
        return out;
    }
    public void markGapSent(String sid, int index) throws IOException {
        File f = new File(dir(sid), String.format(Locale.ROOT, "gap-%04d.meta", index)); Properties p = load(f); p.setProperty("sent", "true"); store(f, p);
    }

    // ------------------------------------------------------------------------------------------------ run state (survives an app kill)
    /** running=true is written when recording starts and false only on a clean stop; finding true with no service running means the app was killed. */
    public void setRun(String sid, boolean running, String stopReason) throws IOException {
        Properties p = new Properties(); p.setProperty("running", "" + running); p.setProperty("stop_reason", stopReason == null ? "" : stopReason); store(new File(dir(sid), "state.meta"), p);
    }
    public boolean wasRunning(String sid) throws IOException { File f = new File(dir(sid), "state.meta"); return f.isFile() && "true".equals(load(f).getProperty("running")); }
    public String stopReason(String sid) throws IOException { File f = new File(dir(sid), "state.meta"); return f.isFile() ? load(f).getProperty("stop_reason", "") : ""; }
}
