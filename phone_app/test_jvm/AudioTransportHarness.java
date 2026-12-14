package au.com.eieng.minutes;

import java.nio.file.Files;
import java.nio.file.Paths;

/** JVM test harness (Stage 4.3): the SAME PinnedTransport binary POST used for audio chunks. args: host port pin method path token contentType bodyFile|- */
public final class AudioTransportHarness {
    public static void main(String[] a) {
        try {
            byte[] body = a[7].equals("-") ? null : Files.readAllBytes(Paths.get(a[7]));
            PinnedTransport.Reply r = PinnedTransport.request(a[0], Integer.parseInt(a[1]), a[2], a[3], a[4], a[5].equals("-") ? null : a[5], body, a[6]);
            System.out.println("STATUS " + r.status); System.out.println(r.body);
        } catch (Exception e) {
            Throwable t = e; String msg = String.valueOf(e.getMessage()); while (t.getCause() != null) { t = t.getCause(); msg += " <- " + t.getMessage(); }
            System.out.println("ERROR " + e.getClass().getSimpleName() + ": " + msg);
        }
    }
}
