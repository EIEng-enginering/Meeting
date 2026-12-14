package au.com.eieng.minutes;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioRecord;
import android.media.AudioRecordingConfiguration;
import android.media.MediaRecorder;
import android.os.IBinder;
import android.os.PowerManager;
import android.os.SystemClock;
import java.io.File;
import java.io.IOException;
import java.util.List;

/** Stage 4.3: records the room microphone as numbered 30 s WAV chunks (16 kHz mono 16-bit) in a foreground service of type
 *  microphone with a visible, ongoing notification. Minimum Android 12 (API 31, owner decision S4-5).
 *
 *  Android rules this follows (checked against developer.android.com, 2026-12-04): the service type is declared in the manifest with
 *  FOREGROUND_SERVICE_MICROPHONE; the service is started only from the visible activity (a microphone service cannot be started from
 *  the background, even on Android 12+ exemptions); RECORD_AUDIO must be granted first (on target API 34+ creation throws SecurityException
 *  otherwise); POST_NOTIFICATIONS is requested but not needed to start (the user then sees the service only in the Task Manager).
 *
 *  Gaps are never hidden: a call or another app taking the microphone (client silenced), a read error, a storage problem, a pause or an app
 *  kill each end the chunk in progress and are stored as a gap with a fixed reason, to be declared to the PC (POST /audio/gap). */
public final class RecordingService extends Service {
    static final String ACTION_START = "au.com.eieng.minutes.RECORD_START", ACTION_STOP = "au.com.eieng.minutes.RECORD_STOP";
    static final String EXTRA_SESSION = "session_id", EXTRA_OFFSET = "start_offset_ms";
    private static final String CHANNEL = "wlink_recording"; private static final int NOTIFICATION_ID = 4301;
    private static final int READ_BYTES = 3200;       // 100 ms

    /** Read by the activity (same process). */
    public static final class Status {
        public volatile boolean recording, silenced; public volatile String sessionId, error; public volatile int chunks; public volatile long audioMs, liveMs;   // liveMs also counts the part being recorded
    }
    public static final Status STATUS = new Status();

    private volatile boolean stopRequested; private volatile String stopReason = "USER_PAUSED";
    private Thread worker; private PowerManager.WakeLock wake;

    static AudioChunkStore store(Context c) throws Exception {
        return new AudioChunkStore(new File(c.getFilesDir(), "wlink_audio"), new AudioChunkStore.AesGcmSealer(MainActivity.key()));
    }

    @Override public IBinder onBind(Intent i) { return null; }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent == null ? null : intent.getAction();
        if (ACTION_STOP.equals(action)) { stopRequested = true; stopReason = "USER_PAUSED"; if (worker == null) shutDown(); return START_NOT_STICKY; }
        // Android requires startForeground soon after startForegroundService, so it comes first, always.
        startAsForeground();
        String sid = intent == null ? null : intent.getStringExtra(EXTRA_SESSION); long offset = intent == null ? -1 : intent.getLongExtra(EXTRA_OFFSET, -1);
        if (!ACTION_START.equals(action) || !AudioChunkStore.uuidOk(sid) || offset < 0) { fail(null, "INVALID_REQUEST"); return START_NOT_STICKY; }
        if (worker != null) return START_NOT_STICKY;         // already recording; one session at a time
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) { fail(sid, "PERMISSION_DENIED"); return START_NOT_STICKY; }
        STATUS.sessionId = sid; STATUS.error = null; STATUS.chunks = 0; STATUS.audioMs = 0; STATUS.liveMs = 0; STATUS.silenced = false; STATUS.recording = true;
        PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
        wake = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "eie:wlink-recording"); wake.acquire(16L * 3600 * 1000);
        worker = new Thread(() -> record(sid, offset), "wlink-recorder"); worker.start();
        return START_NOT_STICKY;
    }

    private void startAsForeground() {
        NotificationManager nm = getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel(CHANNEL, "Meeting recording", NotificationManager.IMPORTANCE_LOW));
        Intent open = new Intent(this, MainActivity.class).setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_NEW_TASK);
        Intent stop = new Intent(this, RecordingService.class).setAction(ACTION_STOP);
        Notification n = new Notification.Builder(this, CHANNEL).setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle("Recording audio").setContentText("EIE Minutes: the microphone is on.").setOngoing(true).setOnlyAlertOnce(true)
            .setContentIntent(PendingIntent.getActivity(this, 0, open, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT))
            .addAction(new Notification.Action.Builder(null, "Stop recording", PendingIntent.getService(this, 1, stop, PendingIntent.FLAG_IMMUTABLE)).build()).build();
        startForeground(NOTIFICATION_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE);
    }

    private void fail(String sid, String code) { STATUS.error = code; STATUS.recording = false; shutDown(); }

    private void shutDown() {
        STATUS.recording = false; STATUS.silenced = false;
        if (wake != null && wake.isHeld()) wake.release();
        stopForeground(STOP_FOREGROUND_REMOVE); stopSelf();
    }

    @Override public void onDestroy() { stopRequested = true; super.onDestroy(); }

    // ------------------------------------------------------------------------------------------------ recording thread
    private volatile boolean silenced;
    private static boolean inCall(AudioManager am) { int m = am.getMode(); return m == AudioManager.MODE_IN_CALL || m == AudioManager.MODE_IN_COMMUNICATION || m == AudioManager.MODE_RINGTONE; }

    @SuppressLint("MissingPermission")
    private AudioRecord openRecorder() {
        int min = AudioRecord.getMinBufferSize(AudioChunkStore.SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
        if (min <= 0) return null;
        AudioRecord r = new AudioRecord(MediaRecorder.AudioSource.MIC, AudioChunkStore.SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, Math.max(min, READ_BYTES * 8));
        if (r.getState() != AudioRecord.STATE_INITIALIZED) { r.release(); return null; }
        try { r.startRecording(); } catch (IllegalStateException e) { r.release(); return null; }
        return r.getRecordingState() == AudioRecord.RECORDSTATE_RECORDING ? r : null;
    }

    private void record(String sid, long requestedOffset) {
        android.os.Process.setThreadPriority(android.os.Process.THREAD_PRIORITY_URGENT_AUDIO);
        AudioManager am = getSystemService(AudioManager.class);
        AudioChunkStore store; AudioChunkStore.Writer w = null; AudioRecord rec = null; String reason = "USER_PAUSED";
        final long originElapsed = SystemClock.elapsedRealtime(); long gapStart = -1; boolean callSeen = false;
        AudioManager.AudioRecordingCallback cb = null;
        try {
            store = store(this);
            store.recover(sid);                                   // chunks left by an earlier kill
            boolean killed = store.wasRunning(sid); long last = store.lastEndMs(sid);
            long nextStart = Math.max(requestedOffset, last);
            if (last > 0 && nextStart > last) store.addGap(sid, last, nextStart, killed ? "APP_RESTARTED" : validReason(store.stopReason(sid)));
            store.setRun(sid, true, "");
            STATUS.chunks = store.chunks(sid).size(); STATUS.audioMs = store.totalAudioMs(sid);
            rec = openRecorder();
            if (rec == null) { store.setRun(sid, false, "OTHER"); STATUS.error = "MICROPHONE_UNAVAILABLE"; return; }
            final AudioRecord first = rec;
            cb = new AudioManager.AudioRecordingCallback() {
                @Override public void onRecordingConfigChanged(List<AudioRecordingConfiguration> configs) {
                    for (AudioRecordingConfiguration c : configs) if (c.getClientAudioSessionId() == first.getAudioSessionId()) silenced = c.isClientSilenced();
                    STATUS.silenced = silenced;
                }
            };
            am.registerAudioRecordingCallback(cb, new android.os.Handler(android.os.Looper.getMainLooper()));
            byte[] buf = new byte[READ_BYTES];
            long kept = STATUS.audioMs * 32;                      // bytes of sound held for this session (32 per millisecond), for the clock
            while (!stopRequested) {
                int n = rec.read(buf, 0, buf.length);
                long now = requestedOffset + (SystemClock.elapsedRealtime() - originElapsed);
                if (n < 0) {                                       // dead object or read error: the microphone was lost
                    if (w != null) { count(w.finish()); w = null; }
                    if (gapStart < 0) gapStart = Math.max(now, store.lastEndMs(sid));
                    rec.release(); rec = null;
                    while (!stopRequested && rec == null) { SystemClock.sleep(1000); rec = openRecorder(); if (inCall(am)) callSeen = true; }
                    if (rec == null) break;
                    continue;
                }
                if (inCall(am)) callSeen = true;
                if (silenced) {                                    // a call or another app has the microphone: what we read is silence, do not store it as speech
                    if (w != null) { count(w.finish()); w = null; }
                    if (gapStart < 0) gapStart = Math.max(now - n / 32, store.lastEndMs(sid));
                    continue;
                }
                if (gapStart >= 0) {
                    long end = Math.max(now - n / 32, gapStart + 1);
                    store.addGap(sid, gapStart, end, callSeen ? "INTERRUPTED_BY_CALL" : "MICROPHONE_UNAVAILABLE"); gapStart = -1; callSeen = false; nextStart = end;
                }
                if (w == null) w = store.begin(sid, nextStart);
                kept += n; STATUS.liveMs = kept / 32;
                int off = 0;
                while (off < n) {
                    off += w.append(buf, off, n - off) * 2;
                    if (w.full()) {
                        AudioChunkStore.Chunk c = w.finish(); count(c); w = null; nextStart = c.startOffsetMs + c.durationMs;
                        if (off < n) w = store.begin(sid, nextStart);
                    }
                }
            }
            reason = stopReason;
        } catch (AudioChunkStore.StoreException e) {
            reason = "STORAGE_FULL".equals(e.code) || "SESSION_FULL".equals(e.code) ? "STORAGE_FULL" : "OTHER"; STATUS.error = e.code;
        } catch (Exception e) {
            reason = "OTHER"; STATUS.error = "RECORDING_FAILED";
        } finally {
            try { if (w != null) count(w.finish()); } catch (Exception ignored) { }
            try { if (gapStart >= 0) { AudioChunkStore s = store(this); long end = Math.max(requestedOffset + (SystemClock.elapsedRealtime() - originElapsed), gapStart + 1); s.addGap(sid, gapStart, end, callSeen ? "INTERRUPTED_BY_CALL" : "MICROPHONE_UNAVAILABLE"); } } catch (Exception ignored) { }
            try { store(this).setRun(sid, false, reason); } catch (Exception ignored) { }
            if (cb != null) try { am.unregisterAudioRecordingCallback(cb); } catch (Exception ignored) { }
            if (rec != null) { try { rec.stop(); } catch (Exception ignored) { } rec.release(); }
            worker = null; silenced = false;
            shutDown();
        }
    }

    private static String validReason(String r) { return AudioChunkStore.GAP_REASONS.contains(r) ? r : "USER_PAUSED"; }
    private void count(AudioChunkStore.Chunk c) { if (c != null) { STATUS.chunks++; STATUS.audioMs += c.durationMs; } }
}
