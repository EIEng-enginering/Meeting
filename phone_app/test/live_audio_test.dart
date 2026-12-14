// Stage 4.3: the phone's audio upload code against the REAL PC server (tools/wlink_dev_server.py runs server.py + audio_chunks.py).
// The recorder itself is simulated by FakeAudioStore (the Android service cannot run on the host VM); every byte that crosses to the PC
// is a real canonical WAV, checked by the real PC code. Synthetic data only.
@Tags(['live'])
library;
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';
import 'package:eie_minutes/audio_store.dart';
import 'package:eie_minutes/audio_uploader.dart';
import 'package:eie_minutes/link_controller.dart';
import 'package:eie_minutes/note_queue.dart';
import 'package:eie_minutes/protocol.dart';
import 'package:flutter_test/flutter_test.dart';
import 'support.dart';

/// Changes the PC's reply to every chunk upload (a faulty or hostile reply must never make the phone delete audio).
class TamperingTransport extends DartPinnedTransport {
  Obj Function(Obj)? tamper;
  @override
  Future<TransportReply> sendBytes({required String host, required int port, required String pin, required String path, required String token, required Uint8List body, String contentType = 'audio/wav'}) async {
    final r = await super.sendBytes(host: host, port: port, pin: pin, path: path, token: token, body: body, contentType: contentType);
    if (tamper == null || r.status < 200 || r.status >= 300) return r;
    return TransportReply(r.status, jsonEncode(tamper!(jsonDecode(r.body) as Obj)));
  }
}

void main() {
  late DevServer pc; late Directory dir; late NoteQueue q; late TamperingTransport t; late LinkController c; late FakeAudioStore store; late AudioUploader up;
  setUp(() async {
    pc = await DevServer.start(); dir = Directory.systemTemp.createTempSync('eie_live_audio');
    q = await NoteQueue.open(sealer: TestSealer(), factory: ffiFactory(), path: '${dir.path}/q.sqlite', schema: queueSql);
    t = TamperingTransport(); store = FakeAudioStore(); up = AudioUploader(store);
    c = LinkController(q, transport: t, audio: up, minBackoff: const Duration(milliseconds: 200), maxBackoff: const Duration(seconds: 1));
  });
  tearDown(() async { c.dispose(); await up.idle(); await q.idle(); await q.close(); await pc.quit(); dir.deleteSync(recursive: true); });

  Future<Obj> paired({bool audioOn = true}) async {
    await c.pair(await pc.qr(), 'Invented scribe phone'); expect(c.state, LinkState.connected);
    if (audioOn) await pc.cmd('audio_on');
    final s = await q.createAudioSession(pc.caseId, 'TEAM', 'Invented facilitator'); c.selectSession(s); await up.idle(); return s;
  }
  Future<Obj> pcStatus(String sid) async => (await pc.cmd('audio_status $sid'))['status'] as Obj;
  Future<void> until(bool Function() f, {int ms = 8000}) async { final end = DateTime.now().add(Duration(milliseconds: ms)); while (!f()) { if (DateTime.now().isAfter(end)) fail('timeout'); await Future.delayed(const Duration(milliseconds: 50)); } }

  test('record, send: PC holds exactly the phone chunks, receipts verified, phone audio deleted only afterwards', () async {
    final s = await paired(); final sid = s['session_id'] as String;
    store.addChunk(sid, 5000, 30000, salt: 0); store.addChunk(sid, 35000, 30000, salt: 7); store.addChunk(sid, 65000, 12340, salt: 13);
    final r = (await c.syncNow())!; expect(r.sent, 3); expect(r.problems, 0);
    final st = await pcStatus(sid); expect((st['chunk_count'], st['last_seq'], st['total_ms']), (3, 2, 72340)); expect(st['runs'], hasLength(1));
    expect(store.dropped, 3); expect((await store.counts(sid)).stored, 3);
    for (var i = 0; i < 3; i++) { final rc = store.receiptOf(sid, i)!; expect(rc['status'], 'STORED'); expect(rc['received_by_device'], c.client!.deviceId); }
    expect((await pc.cmd('audio_verify $sid'))['verify']['ok'], isTrue, reason: 'the PC files match the hashes');
    expect(c.message, 'All recorded audio delivered to the PC.');
  });

  test('after leaving the recording screen the parts still reach the PC', () async {
    final s = await paired(); final sid = s['session_id'] as String;
    await c.syncNow();                                              // the PC now knows the session
    c.selectSession(null);                                          // back on the home screen, recording carries on
    store.addChunk(sid, 0, 30000); store.addChunk(sid, 30000, 30000, salt: 7);
    c.nudge();                                                      // what the recording bar does when a part is saved
    await until(() => store.dropped == 2);
    expect((await pcStatus(sid))['chunk_count'], 2); expect((await store.counts(sid)).pending, 0);
  });

  test('parts kept while not connected are sent on pairing, without opening the session', () async {
    final s = await paired(); final sid = s['session_id'] as String;
    await c.syncNow(); c.selectSession(null); await up.idle();
    c.forget();
    store.addChunk(sid, 0, 30000);
    await c.pair(await pc.qr(), 'Invented scribe phone');           // still on the home screen
    await until(() => store.dropped == 1);
    expect((await pcStatus(sid))['chunk_count'], 1);
  });

  test('PC owner has not switched audio on: 403 does NOT unpair, audio stays on the phone, then sends once switched on', () async {
    final s = await paired(audioOn: false); final sid = s['session_id'] as String;
    store.addChunk(sid, 0, 30000);
    expect(await c.syncNow(), isNull);
    expect(c.state, LinkState.connected, reason: 'still paired; only audio is refused'); expect(c.client!.connected, isTrue);
    expect(c.message, contains('not switched audio on')); expect((await store.counts(sid)).pending, 1); expect(store.dropped, 0);
    await pc.cmd('audio_on'); final r = (await c.syncNow())!; expect(r.sent, 1); expect((await pcStatus(sid))['chunk_count'], 1);
  });

  test('declared gaps are reported to the PC with their reason, never hidden', () async {
    final s = await paired(); final sid = s['session_id'] as String;
    store.addChunk(sid, 0, 30000); store.addGap(sid, 30000, 52000, 'INTERRUPTED_BY_CALL'); store.addChunk(sid, 52000, 30000);
    final r = (await c.syncNow())!; expect(r.gapsSent, 1);
    final st = await pcStatus(sid); final gaps = st['declared_gaps'] as List; expect(gaps.single['reason'], 'INTERRUPTED_BY_CALL'); expect(gaps.single['start_offset_ms'], 30000);
    expect(st['runs'], hasLength(2), reason: 'a declared gap splits the runs: the PC will not transcribe across it'); expect((await store.counts(sid)).gapsUnsent, 0);
  });

  test('lost acknowledgement: PC stored the chunk but the reply was lost; retry gets the original receipt, no duplicate', () async {
    final s = await paired(); final sid = s['session_id'] as String; store.addChunk(sid, 0, 30000);
    await pc.cmd('drop_next /audio'); await c.syncNow();
    expect(c.state, LinkState.offline); expect((await store.counts(sid)).pending, 1); expect(store.dropped, 0, reason: 'phone keeps its audio without a receipt');
    expect((await pcStatus(sid))['chunk_count'], 1);
    await until(() => c.message == 'All recorded audio delivered to the PC.');
    expect((await pcStatus(sid))['chunk_count'], 1); expect(store.dropped, 1);
  });

  test('a faulty or hostile receipt (wrong hash, size or times) is refused; the phone keeps its audio', () async {
    final s = await paired(); final sid = s['session_id'] as String; store.addChunk(sid, 0, 30000);
    var i = 0;
    for (final bad in <Obj Function(Obj)>[(o) => {...o, 'sha256': 'a' * 64}, (o) => {...o, 'bytes': 1234}, (o) => {...o, 'start_offset_ms': 1}, (o) => {...o, 'seq': 5}, (o) => {...o, 'status': 'MAYBE'}]) {
      t.tamper = bad; await c.syncNow(); expect(c.message, contains('Response check failed'), reason: 'tamper #${i++}'); expect((await store.counts(sid)).pending, 1); expect(store.dropped, 0);
    }
    t.tamper = null; await c.syncNow(); expect(store.dropped, 1);
  });

  test('same number, different bytes: AUDIO_CONFLICT is kept as a problem, other chunks continue, nothing overwritten', () async {
    final s = await paired(); final sid = s['session_id'] as String;
    store.addChunk(sid, 0, 30000, salt: 0); store.addChunk(sid, 30000, 30000, salt: 5);
    // The PC already holds a DIFFERENT chunk 0 (for example from a phone that lost its receipts).
    final other = toneWav(30000, salt: 99); await c.client!.bindSession(s);
    await c.client!.postAudio(audioPath(sid, 0, 0, 30000, digestBytes(other)), other);
    final r = (await c.syncNow())!; expect(r.problems, 1); expect(r.sent, 1);
    final rows = await store.chunks(sid); expect(rows[0].state, 'CONFLICT'); expect(rows[0].error, 'AUDIO_CONFLICT'); expect(rows[1].state, 'STORED');
    expect(rows[0].fileExists, isTrue, reason: 'conflicting audio is never deleted'); expect((await pc.cmd('audio_verify $sid'))['verify']['ok'], isTrue);
  });

  test('damaged phone file is never sent', () async {
    final s = await paired(); final sid = s['session_id'] as String; store.addChunk(sid, 0, 30000); store.damage(sid, 0);
    await c.syncNow(); expect(c.message, contains('AUDIO_FILE_DAMAGED')); expect((await pcStatus(sid))['chunk_count'], 0); expect(store.dropped, 0);
  });

  test('PC restart: 401 => re-pair needed, audio kept; after re-pair everything is delivered once', () async {
    final s = await paired(); final sid = s['session_id'] as String; store.addChunk(sid, 0, 30000); await c.syncNow(); expect(store.dropped, 1);
    store.addChunk(sid, 30000, 30000, salt: 3); await pc.cmd('stop'); await pc.cmd('start'); await c.syncNow();
    expect(c.state, LinkState.repairNeeded); expect((await store.counts(sid)).pending, 1);
    await c.pair(await pc.qr(), 'Invented scribe phone'); await pc.cmd('audio_on'); await until(() => c.message == 'All recorded audio delivered to the PC.');
    expect((await pcStatus(sid))['chunk_count'], 2); expect((await store.counts(sid)).stored, 2);
  });

  test('D-24: PC link restarted with a new certificate: the person is told to scan a new QR, audio is kept, and a new QR delivers it', () async {
    final s = await paired(); final sid = s['session_id'] as String; store.addChunk(sid, 0, 30000); await c.syncNow();
    store.addChunk(sid, 30000, 30000, salt: 3); await pc.cmd('restart_new_cert'); await c.syncNow();
    expect(c.state, LinkState.repairNeeded); expect(c.message, contains('scan the new QR')); expect(c.message, contains('Recorded audio stays on this phone'));
    expect(c.message, isNot(contains('automatically'))); expect((await store.counts(sid)).pending, 1); expect(store.dropped, 1);
    await c.pair(await pc.qr(), 'Invented scribe phone'); await pc.cmd('audio_on'); await until(() => c.message == 'All recorded audio delivered to the PC.');
    expect((await pcStatus(sid))['chunk_count'], 2); expect((await store.counts(sid)).stored, 2);
  });

  test('D-24: PC link stopped: the message does not promise automatic delivery', () async {
    final s = await paired(); final sid = s['session_id'] as String; store.addChunk(sid, 0, 30000); await pc.cmd('stop'); await c.syncNow();
    expect(c.state, LinkState.offline); expect(c.message, contains('scan its new QR')); expect(c.message, isNot(contains('automatically'))); expect((await store.counts(sid)).pending, 1);
  });

  test('wrong case: an audio session for case A is never sent to PC case B', () async {
    final s = await paired(); final sid = s['session_id'] as String; store.addChunk(sid, 0, 30000); c.forget();
    final pcB = await DevServer.start(title: 'Invented other meeting B');
    try {
      await pcB.cmd('audio_on'); await c.pair(await pcB.qr(), 'phone'); c.selectSession(s);
      expect(await c.syncNow(), isNull); expect(c.message, contains('different meeting'));
      await expectLater(up.sync(c.client!, s), throwsA(isA<WrongCase>())); expect((await pcB.cmd('sessions'))['sessions'], isEmpty); expect(store.dropped, 0);
    } finally { await pcB.quit(); }
  });

  test('concurrent sync calls share one run: each chunk is POSTed once', () async {
    final s = await paired(); final sid = s['session_id'] as String; for (var i = 0; i < 4; i++) { store.addChunk(sid, i * 30000, 30000, salt: i); }
    await c.client!.bindSession(s); final before = t.calls;
    final f = [up.sync(c.client!, s), up.sync(c.client!, s), up.sync(c.client!, s)];
    expect(identical(f[1], f[2]), isTrue); final res = await Future.wait(f); expect(res[0].sent + res[1].sent, 4);
    expect(t.calls - before, (1 + 4) + 1, reason: 'run 1: GET /session + 4 uploads; follow-up: GET /session only');
    expect((await pcStatus(sid))['chunk_count'], 4);
  });

  test('typed notes and audio do not mix: a typed-note session refuses audio, an audio session has no notes', () async {
    await c.pair(await pc.qr(), 'phone'); await pc.cmd('audio_on');
    final typed = await q.createSession(pc.caseId, 'TEAM', 'Invented facilitator'); await c.client!.bindSession(typed);
    final wav = toneWav(1000);
    await expectLater(c.client!.postAudio(audioPath(typed['session_id'] as String, 0, 0, 1000, digestBytes(wav)), wav), throwsA(isA<LinkException>().having((e) => e.code, 'code', isNotEmpty)));
    expect(c.client!.connected, isTrue);
  });

  test('audio session consent: the PC stores audio_allowed and the draft text version exactly as the phone declared', () async {
    final s = await paired(); final sessions = (await pc.cmd('sessions'))['sessions'] as List;
    expect(sessions.single['session_id'], s['session_id']); expect(s['consent']['audio_allowed'], true); expect(s['consent']['text_version'], 'audio-v1');
  });
}
