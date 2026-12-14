package au.com.eieng.minutes;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Handler;
import io.flutter.plugin.common.MethodCall;
import io.flutter.plugin.common.MethodChannel;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ExecutorService;

/** Stage 4.3: method-channel calls for audio (recording control, the chunk store, binary uploads). The pairing token still lives only in Dart memory
 *  and arrives with each upload call; nothing here logs or stores it. */
final class AudioBridge {
    private AudioBridge() {}
    private static final int PERMISSION_CODE = 4302;
    private static MethodChannel.Result pendingPermission;

    static boolean handles(String m) { return m.startsWith("audio") || m.startsWith("record") || m.equals("requestBytes"); }

    private static boolean granted(Activity a, String p) { return a.checkSelfPermission(p) == PackageManager.PERMISSION_GRANTED; }
    private static Map<String, Object> permissionState(Activity a) {
        Map<String, Object> o = new HashMap<>(); o.put("record", granted(a, Manifest.permission.RECORD_AUDIO));
        o.put("notifications", Build.VERSION.SDK_INT < 33 || granted(a, Manifest.permission.POST_NOTIFICATIONS)); return o;
    }
    static void onPermissionResult(Activity a, int code) {
        if (code != PERMISSION_CODE || pendingPermission == null) return;
        MethodChannel.Result r = pendingPermission; pendingPermission = null; r.success(permissionState(a));
    }

    static void handle(Activity a, MethodCall call, MethodChannel.Result result, ExecutorService exec, Handler main) {
        switch (call.method) {
            case "audioPermissions": result.success(permissionState(a)); return;
            case "audioRequestPermissions": {
                if (pendingPermission != null) { result.error("BUSY", "A permission request is already open", null); return; }
                List<String> need = new ArrayList<>(); if (!granted(a, Manifest.permission.RECORD_AUDIO)) need.add(Manifest.permission.RECORD_AUDIO);
                if (Build.VERSION.SDK_INT >= 33 && !granted(a, Manifest.permission.POST_NOTIFICATIONS)) need.add(Manifest.permission.POST_NOTIFICATIONS);
                if (need.isEmpty()) { result.success(permissionState(a)); return; }
                pendingPermission = result; a.requestPermissions(need.toArray(new String[0]), PERMISSION_CODE); return;
            }
            case "recordStart": {
                String sid = call.argument("session_id"); Number offset = call.argument("start_offset_ms");
                if (!AudioChunkStore.uuidOk(sid) || offset == null || offset.longValue() < 0) { result.error("INVALID_ARGUMENT", "Invalid recording request", null); return; }
                if (!granted(a, Manifest.permission.RECORD_AUDIO)) { result.error("PERMISSION_DENIED", "Microphone permission is not granted", null); return; }
                if (RecordingService.STATUS.recording) { result.error("ALREADY_RECORDING", "Already recording", null); return; }
                try {
                    // Started from the visible activity: Android does not allow a microphone service to start from the background.
                    a.startForegroundService(new Intent(a, RecordingService.class).setAction(RecordingService.ACTION_START).putExtra(RecordingService.EXTRA_SESSION, sid).putExtra(RecordingService.EXTRA_OFFSET, offset.longValue()));
                    RecordingService.STATUS.error = null; RecordingService.STATUS.sessionId = sid; result.success(true);
                } catch (RuntimeException e) { result.error("START_REFUSED", "Android refused to start the recording service", null); }
                return;
            }
            case "recordStop": { if (RecordingService.STATUS.recording) a.startService(new Intent(a, RecordingService.class).setAction(RecordingService.ACTION_STOP)); result.success(true); return; }
            case "recordStatus": {
                RecordingService.Status s = RecordingService.STATUS; Map<String, Object> o = new HashMap<>();
                o.put("recording", s.recording); o.put("silenced", s.silenced); o.put("session_id", s.sessionId); o.put("error", s.error); o.put("chunks", s.chunks); o.put("audio_ms", s.audioMs); o.put("live_ms", s.liveMs); result.success(o); return;
            }
            default: break;
        }
        try {
            exec.execute(() -> {
                try { Object out = store(a, call); main.post(() -> result.success(out)); }
                catch (AudioChunkStore.StoreException e) { main.post(() -> result.error(e.code, "Audio store: " + e.code, null)); }
                catch (Exception e) { main.post(() -> result.error("AUDIO_FAILED", "Audio operation failed", null)); }
            });
        } catch (java.util.concurrent.RejectedExecutionException e) { result.error("CLOSED", "Closed", null); }
    }

    private static Object store(Activity a, MethodCall call) throws Exception {
        if (call.method.equals("requestBytes")) {
            String host = call.argument("host"), pin = call.argument("pin"), method = call.argument("method"), path = call.argument("path"), token = call.argument("token"), type = call.argument("content_type");
            Integer port = call.argument("port"); byte[] body = call.argument("body");
            if (port == null) throw new AudioChunkStore.StoreException("INVALID_ENDPOINT");
            try {
                PinnedTransport.Reply r = PinnedTransport.request(host, port, pin, method, path, token, body, type);
                Map<String, Object> out = new HashMap<>(); out.put("status", r.status); out.put("body", r.body); return out;
            } catch (Exception e) { throw new AudioChunkStore.StoreException(PinnedTransport.failureCode(e)); }
        }
        AudioChunkStore s = RecordingService.store(a); String sid = call.argument("session_id"); Number seqN = call.argument("seq"); int seq = seqN == null ? -1 : seqN.intValue();
        switch (call.method) {
            case "audioChunks": {
                if (!RecordingService.STATUS.recording) s.recover(sid);      // finish what an earlier kill left behind
                List<Map<String, Object>> out = new ArrayList<>();
                for (AudioChunkStore.Chunk c : s.chunks(sid)) {
                    Map<String, Object> m = new HashMap<>(); m.put("seq", c.seq); m.put("start_offset_ms", c.startOffsetMs); m.put("duration_ms", c.durationMs); m.put("bytes", c.bytes); m.put("sha256", c.sha256);
                    m.put("state", c.state); m.put("error", c.error); m.put("file_exists", c.fileExists); out.add(m);
                }
                return out;
            }
            case "audioRead": return s.read(sid, seq);
            case "audioMarkStored": s.markStored(sid, seq, call.argument("receipt")); return true;
            case "audioMarkProblem": s.markProblem(sid, seq, call.argument("state"), call.argument("code")); return true;
            case "audioRetry": s.retryProblem(sid, seq); return true;
            case "audioGaps": {
                List<Map<String, Object>> out = new ArrayList<>();
                for (AudioChunkStore.Gap g : s.gaps(sid)) { Map<String, Object> m = new HashMap<>(); m.put("index", g.index); m.put("start_offset_ms", g.startOffsetMs); m.put("end_offset_ms", g.endOffsetMs); m.put("reason", g.reason); m.put("sent", g.sent); out.add(m); }
                return out;
            }
            case "audioGapSent": { Number i = call.argument("index"); s.markGapSent(sid, i == null ? -1 : i.intValue()); return true; }
            default: throw new AudioChunkStore.StoreException("UNKNOWN_METHOD");
        }
    }
}
