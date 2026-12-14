package au.com.eieng.minutes;

/** JVM test harness (Stage 3 Grok Rev A). Runs the SAME PinnedTransport source that ships in the
 *  Android app against real local servers. Prints "STATUS <code>" + body, or "ERROR <class>: <msg>". */
public final class TransportHarness {
    public static void main(String[] a) {
        String token = a.length > 5 && !a[5].equals("-") ? a[5] : null;
        String body = a.length > 6 && !a[6].equals("-") ? a[6] : null;
        try {
            // "@stdin": read the body from stdin as UTF-8. Windows command-line arguments use the ANSI code page
            // and lose characters such as emoji, which would change the text under test (D-09).
            if ("@stdin".equals(body)) body = new String(System.in.readAllBytes(), java.nio.charset.StandardCharsets.UTF_8);
            PinnedTransport.Reply r = PinnedTransport.request(a[0], Integer.parseInt(a[1]), a[2], a[3], a[4], token, body);
            System.out.println("STATUS " + r.status);
            System.out.println(r.body);
        } catch (Exception e) {
            Throwable t = e; String msg = String.valueOf(e.getMessage());
            while (t.getCause() != null) { t = t.getCause(); msg += " <- " + t.getMessage(); }
            System.out.println("ERROR " + e.getClass().getSimpleName() + ": " + msg);
        }
    }
}
