package au.com.eieng.minutes;

import java.io.File;
import java.nio.file.Files;
import java.util.List;
import javax.crypto.spec.SecretKeySpec;

/** JVM test harness (Stage 4.3). Runs the SAME AudioChunkStore source that ships in the Android app, one command per process so
 *  the tests can also prove behaviour across "app restarts". Output: lines starting OK / CHUNK / GAP / ERROR. Synthetic tones only. */
public final class AudioStoreHarness {
    static AudioChunkStore store(String dir, boolean otherKey) {
        byte[] k = new byte[32]; for (int i = 0; i < 32; i++) k[i] = (byte) (otherKey ? 200 - i : i + 1);
        return new AudioChunkStore(new File(dir), new AudioChunkStore.AesGcmSealer(new SecretKeySpec(k, "AES")));
    }
    static byte[] tone(int samples, int hz) {
        byte[] b = new byte[samples * 2];
        for (int i = 0; i < samples; i++) { int v = (int) Math.round(6000 * Math.sin(2 * Math.PI * hz * i / 16000.0)); b[2 * i] = (byte) v; b[2 * i + 1] = (byte) (v >> 8); }
        return b;
    }
    static void print(AudioChunkStore.Chunk c) {
        System.out.println(c == null ? "CHUNK none" : "CHUNK " + c.seq + " " + c.startOffsetMs + " " + c.durationMs + " " + c.bytes + " " + c.sha256 + " " + c.state + " " + c.fileExists);
    }
    public static void main(String[] a) throws Exception {
        try {
            String cmd = a[0], dir = a[1], sid = a[2]; AudioChunkStore s = store(dir, a.length > 0 && cmd.endsWith("-otherkey"));
            if (cmd.endsWith("-otherkey")) cmd = cmd.substring(0, cmd.length() - 9);
            switch (cmd) {
                case "chunk": {      // chunk DIR SID START_MS SAMPLES HZ : record in 100 ms pieces like the service, rolling over at 30 s
                    long start = Long.parseLong(a[3]); int total = Integer.parseInt(a[4]), hz = Integer.parseInt(a[5]);
                    byte[] pcm = tone(total, hz); AudioChunkStore.Writer w = s.begin(sid, start); int off = 0;
                    while (off < pcm.length) {
                        int n = Math.min(3200, pcm.length - off); int done = 0;
                        while (done < n) {
                            done += w.append(pcm, off + done, n - done) * 2;
                            if (w.full()) { AudioChunkStore.Chunk c = w.finish(); print(c); w = s.begin(sid, c.startOffsetMs + c.durationMs); }
                        }
                        off += n;
                    }
                    print(w.finish()); break;
                }
                case "kill": {       // kill DIR SID START_MS SAMPLES HZ : samples written, then the "process dies" (no finish)
                    byte[] pcm = tone(Integer.parseInt(a[4]), Integer.parseInt(a[5])); AudioChunkStore.Writer w = s.begin(sid, Long.parseLong(a[3])); w.append(pcm, 0, pcm.length); w.close();
                    s.setRun(sid, true, ""); System.out.println("OK killed"); break;
                }
                case "recover": System.out.println("OK recovered " + s.recover(sid)); break;
                case "list": for (AudioChunkStore.Chunk c : s.chunks(sid)) print(c); break;
                case "read": { byte[] wav = s.read(sid, Integer.parseInt(a[3])); Files.write(new File(a[4]).toPath(), wav); System.out.println("OK " + wav.length + " " + AudioChunkStore.sha256(wav)); break; }
                case "stored": s.markStored(sid, Integer.parseInt(a[3]), a[4]); System.out.println("OK stored"); break;
                case "problem": s.markProblem(sid, Integer.parseInt(a[3]), a[4], a[5]); System.out.println("OK problem"); break;
                case "retry": s.retryProblem(sid, Integer.parseInt(a[3])); System.out.println("OK retry"); break;
                case "gap": System.out.println("OK gap " + s.addGap(sid, Long.parseLong(a[3]), Long.parseLong(a[4]), a[5])); break;
                case "gaps": for (AudioChunkStore.Gap g : s.gaps(sid)) System.out.println("GAP " + g.index + " " + g.startOffsetMs + " " + g.endOffsetMs + " " + g.reason + " " + g.sent); break;
                case "gapsent": s.markGapSent(sid, Integer.parseInt(a[3])); System.out.println("OK gapsent"); break;
                case "run": s.setRun(sid, Boolean.parseBoolean(a[3]), a[4]); System.out.println("OK run"); break;
                case "state": System.out.println("OK " + s.wasRunning(sid) + " " + s.stopReason(sid) + " " + s.lastEndMs(sid) + " " + s.nextSeq(sid)); break;
                default: System.out.println("ERROR UNKNOWN");
            }
        } catch (AudioChunkStore.StoreException e) { System.out.println("ERROR " + e.code); }
        catch (Exception e) { System.out.println("ERROR " + e.getClass().getSimpleName() + " " + e.getMessage()); }
    }
}
