// Stage 4.3: sends recorded chunks and declared gaps to the PC, oldest first.
// A chunk is "delivered" only when the PC's receipt repeats the exact hash, size and times and is stored; only then does the store
// delete the phone's audio. Exact replays are safe (the PC answers with the original receipt). Nothing is ever overwritten or silently dropped.
import 'dart:async';
import 'dart:convert';
import 'audio_store.dart';
import 'protocol.dart';

class AudioSyncResult {
  final int sent, duplicates, problems, gapsSent; final bool complete;
  const AudioSyncResult(this.sent, this.duplicates, this.problems, this.gapsSent, this.complete);
}

class AudioUploader {
  final AudioStore store;
  Future<AudioSyncResult>? _active;
  final Map<String, Future<AudioSyncResult>> _queued = {};
  AudioUploader(this.store);

  /// Runs never overlap (one chunk is never POSTed twice at once): callers arriving during a run share ONE queued follow-up run per session.
  Future<AudioSyncResult> sync(LinkClient link, Obj session) {
    if (_active == null) return _start(link, session);
    final sid = session['session_id'] as String;
    return _queued[sid] ??= _active!.then((_) => null, onError: (_) => null).then((_) { _queued.remove(sid); return sync(link, session); });
  }
  Future<AudioSyncResult> _start(LinkClient link, Obj session) { final f = _sync(link, session).whenComplete(() => _active = null); _active = f; return f; }
  Future<void> idle() async { while (_active != null || _queued.isNotEmpty) { try { await (_queued.isEmpty ? _active : _queued.values.first); } catch (_) {} } }

  Future<AudioSyncResult> _sync(LinkClient link, Obj session) async {
    final sid = session['session_id'] as String;
    await link.bindSession(session);                          // refuses another case or a session the PC does not recognise
    int sent = 0, dup = 0, problems = 0, gapsSent = 0;
    for (final c in await store.chunks(sid)) {
      if (c.state != 'PENDING') continue;
      final wav = await store.read(sid, c.seq);               // the store re-checks the hash; a damaged file throws AudioFailure
      if (wav.length != c.bytes || digestBytes(wav) != c.sha256) throw const AudioFailure('AUDIO_FILE_DAMAGED');
      Obj receipt;
      try { receipt = await link.postAudio(audioPath(sid, c.seq, c.startOffsetMs, c.durationMs, c.sha256), wav); }
      on LinkException catch (e) {
        if (e.code == 'AUDIO_CONFLICT') { await store.markProblem(sid, c.seq, 'CONFLICT', e.code); problems++; continue; }
        if (e.status == 400 || e.status == 413 || e.status == 415) { await store.markProblem(sid, c.seq, 'REJECTED', e.code); problems++; continue; }
        rethrow;       // 401/403/503 (re-pair or audio switched off), 404/409 session problems, 429, 507: stop, keep everything pending
      }
      final body = c.toBody(session);
      verifyAudioReceipt(session, body, receipt);
      await store.markStored(sid, c.seq, receipt);
      if (receipt['received_by_device'] == link.deviceId) { sent++; } else { dup++; }
    }
    for (final g in await store.gaps(sid)) {
      if (g.sent) continue;
      try {
        await link.request('POST', '/audio/gap', body: {'schema': 'eie.wlink.audio_gap/1', 'session_id': sid, 'start_offset_ms': g.startOffsetMs, 'end_offset_ms': g.endOffsetMs, 'reason': g.reason});
      } on LinkException catch (e) { if (e.status == 400) { problems++; continue; } rethrow; }
      await store.markGapSent(sid, g.index); gapsSent++;
    }
    return AudioSyncResult(sent, dup, problems, gapsSent, true);
  }

  /// Compares what the PC reports with what this phone holds; a mismatch is reported to the person, never "fixed" silently.
  Future<List<String>> reconcile(LinkClient link, Obj session) async {
    final sid = session['session_id'] as String; final st = await link.audioStatus(sid); final problems = <String>[];
    final mine = await store.chunks(sid); final stored = mine.where((c) => c.state == 'STORED').length;
    if ((st['chunk_count'] as int) < stored) problems.add('The PC reports ${st['chunk_count']} parts but this phone holds receipts for $stored.');
    return problems;
  }
}

/// Session time (ms since the announcement) for "now", the same clock the typed notes use.
int sessionOffsetMs(Obj session, [DateTime? now]) {
  final stamp = DateTime.parse(session['consent']['announced_utc'] as String);
  final d = (now ?? DateTime.now().toUtc()).difference(stamp).inMilliseconds; return d < 0 ? 0 : d;
}
String describeAudioFailure(Object e) => e is AudioFailure ? switch (e.code) {
  'PERMISSION_DENIED' => 'Microphone permission is needed to record.',
  'START_REFUSED' => 'Android refused to start the recording service. Keep the app open on screen and try again.',
  'ALREADY_RECORDING' => 'Already recording.',
  'STORAGE_FULL' => 'The phone is nearly out of storage; recording stopped.',
  _ => 'Audio problem (${e.code}).' } : '$e';
String jsonOf(Obj o) => jsonEncode(o);
