// Stage 4.3: the phone's audio store and recorder as seen from Dart.
// The native side (RecordingService + AudioChunkStore) records numbered, sealed 30 s chunks and keeps gap records; Dart never touches
// raw audio files, it asks for a chunk's bytes only to upload them. An interface so tests can use an in-memory store.
import 'package:flutter/services.dart';
import 'protocol.dart';

class RecordingStatus {
  final bool recording, silenced; final String? sessionId, error; final int chunks, audioMs, liveMs;   // liveMs: including the part being recorded
  const RecordingStatus({this.recording = false, this.silenced = false, this.sessionId, this.error, this.chunks = 0, this.audioMs = 0, this.liveMs = 0});
}
class AudioPermissions { final bool record, notifications; const AudioPermissions(this.record, this.notifications); }
class AudioFailure implements Exception { final String code; const AudioFailure(this.code); @override String toString() => 'Audio: $code'; }

/// One finished chunk. state: PENDING (not yet on the PC), STORED (PC receipt held; the phone's audio file is deleted), CONFLICT, REJECTED.
class AudioChunk {
  final int seq, startOffsetMs, durationMs, bytes; final String sha256, state; final String? error; final bool fileExists;
  const AudioChunk(this.seq, this.startOffsetMs, this.durationMs, this.bytes, this.sha256, this.state, this.error, this.fileExists);
  Obj toBody(Obj session) => {'seq': seq, 'session_id': session['session_id'], 'case_id': session['case_id'], 'sha256': sha256, 'bytes': bytes, 'start_offset_ms': startOffsetMs, 'duration_ms': durationMs};
}
class AudioGap {
  final int index, startOffsetMs, endOffsetMs; final String reason; final bool sent;
  const AudioGap(this.index, this.startOffsetMs, this.endOffsetMs, this.reason, this.sent);
}
class AudioCounts { final int pending, stored, problem, gaps, gapsUnsent; const AudioCounts(this.pending, this.stored, this.problem, this.gaps, this.gapsUnsent); }

abstract class AudioStore {
  Future<AudioPermissions> permissions();
  Future<AudioPermissions> requestPermissions();
  /// Starts the foreground recording service for [sessionId]; [startOffsetMs] is the session time (ms since the announcement) of the first sample.
  Future<void> start(String sessionId, int startOffsetMs);
  Future<void> stop();
  Future<RecordingStatus> status();
  Future<List<AudioChunk>> chunks(String sessionId);
  /// The WAV exactly as announced (decrypted, hash re-checked by the store).
  Future<Uint8List> read(String sessionId, int seq);
  Future<void> markStored(String sessionId, int seq, Obj receipt);
  Future<void> markProblem(String sessionId, int seq, String state, String code);
  Future<void> retry(String sessionId, int seq);
  Future<List<AudioGap>> gaps(String sessionId);
  Future<void> markGapSent(String sessionId, int index);

  Future<AudioCounts> counts(String sessionId) async {
    int p = 0, s = 0, x = 0;
    for (final c in await chunks(sessionId)) { switch (c.state) { case 'PENDING': p++; break; case 'STORED': s++; break; default: x++; } }
    final g = await gaps(sessionId);
    return AudioCounts(p, s, x, g.length, g.where((e) => !e.sent).length);
  }
}

/// Production store: the Android service and store through the method channel.
class ChannelAudioStore extends AudioStore {
  static const channel = MethodChannel('au.com.eieng/minutes');
  Future<T?> _call<T>(String m, [Map<String, dynamic>? a]) async {
    try { return await channel.invokeMethod<T>(m, a); } on PlatformException catch (e) { throw AudioFailure(e.code); }
  }
  AudioPermissions _perm(Map? m) => AudioPermissions(m?['record'] == true, m?['notifications'] == true);
  @override Future<AudioPermissions> permissions() async => _perm(await _call<Map>('audioPermissions'));
  @override Future<AudioPermissions> requestPermissions() async => _perm(await _call<Map>('audioRequestPermissions'));
  @override Future<void> start(String sessionId, int startOffsetMs) async { await _call('recordStart', {'session_id': sessionId, 'start_offset_ms': startOffsetMs}); }
  @override Future<void> stop() async { await _call('recordStop'); }
  @override
  Future<RecordingStatus> status() async {
    final m = await _call<Map>('recordStatus');
    return RecordingStatus(recording: m?['recording'] == true, silenced: m?['silenced'] == true, sessionId: m?['session_id'] as String?, error: m?['error'] as String?, chunks: (m?['chunks'] as int?) ?? 0, audioMs: (m?['audio_ms'] as int?) ?? 0, liveMs: (m?['live_ms'] as int?) ?? 0);
  }
  @override
  Future<List<AudioChunk>> chunks(String sessionId) async {
    final l = await _call<List>('audioChunks', {'session_id': sessionId}) ?? const [];
    return [for (final m in l) AudioChunk(m['seq'] as int, m['start_offset_ms'] as int, m['duration_ms'] as int, m['bytes'] as int, m['sha256'] as String, m['state'] as String, m['error'] as String?, m['file_exists'] == true)];
  }
  @override
  Future<Uint8List> read(String sessionId, int seq) async {
    final b = await _call<Uint8List>('audioRead', {'session_id': sessionId, 'seq': seq}); if (b == null) throw const AudioFailure('AUDIO_FILE_MISSING'); return b;
  }
  @override Future<void> markStored(String sessionId, int seq, Obj receipt) async { await _call('audioMarkStored', {'session_id': sessionId, 'seq': seq, 'receipt': _canonical(receipt)}); }
  @override Future<void> markProblem(String sessionId, int seq, String state, String code) async { await _call('audioMarkProblem', {'session_id': sessionId, 'seq': seq, 'state': state, 'code': code}); }
  @override Future<void> retry(String sessionId, int seq) async { await _call('audioRetry', {'session_id': sessionId, 'seq': seq}); }
  @override
  Future<List<AudioGap>> gaps(String sessionId) async {
    final l = await _call<List>('audioGaps', {'session_id': sessionId}) ?? const [];
    return [for (final m in l) AudioGap(m['index'] as int, m['start_offset_ms'] as int, m['end_offset_ms'] as int, m['reason'] as String, m['sent'] == true)];
  }
  @override Future<void> markGapSent(String sessionId, int index) async { await _call('audioGapSent', {'session_id': sessionId, 'index': index}); }
}

/// Stable text for a receipt (sorted keys) so an exact replay compares equal.
String _canonical(Obj o) { final k = o.keys.toList()..sort(); return '{${k.map((e) => '"$e":${_v(o[e])}').join(',')}}'; }
String _v(Object? v) => v is String ? '"${v.replaceAll('"', r'\"')}"' : '$v';
String canonicalReceipt(Obj o) => _canonical(o);
