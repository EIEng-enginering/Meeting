// Phone-side protocol tests against the REAL PC Workshop Link server (tools/wlink_dev_server.py
// runs server.py + typed_notes.py over loopback TLS with an ephemeral self-signed certificate).
// Exercises: QR pairing, pin, expiry/one-time use, session binding, offline queue, automatic
// reconnection with backoff, lost acknowledgement recovery, PC restart + re-pair resync with
// idempotency, revocation, wrong case refusal, conflict handling and concurrent sync.
@Tags(['live'])
library;
import 'dart:io';
import 'package:eie_minutes/link_controller.dart';
import 'package:eie_minutes/note_queue.dart';
import 'package:eie_minutes/protocol.dart';
import 'package:flutter_test/flutter_test.dart';
import 'support.dart';

void main() {
  late DevServer pc; late Directory dir; late NoteQueue q; late DartPinnedTransport t; late LinkController c;
  setUp(() async {
    pc = await DevServer.start(); dir = Directory.systemTemp.createTempSync('eie_live');
    q = await NoteQueue.open(sealer: TestSealer(), factory: ffiFactory(), path: '${dir.path}/q.sqlite', schema: queueSql);
    t = DartPinnedTransport(); c = LinkController(q, transport: t, minBackoff: const Duration(milliseconds: 200), maxBackoff: const Duration(seconds: 1));
  });
  tearDown(() async { c.dispose(); await q.idle(); await q.close(); await pc.quit(); dir.deleteSync(recursive: true); });

  Future<Map<String, dynamic>> paired() async {
    await c.pair(await pc.qr(), 'Invented scribe phone'); expect(c.state, LinkState.connected);
    final s = await q.createSession(pc.caseId, 'TEAM', 'Invented facilitator'); c.selectSession(s); await q.idle(); return s;
  }
  Future<List> pcNotes(String sid) async => (await pc.cmd('notes $sid'))['notes'] as List;
  Future<void> until(bool Function() f, {int ms = 8000}) async { final end = DateTime.now().add(Duration(milliseconds: ms)); while (!f()) { if (DateTime.now().isAfter(end)) fail('timeout'); await Future.delayed(const Duration(milliseconds: 50)); } }

  test('pair, capture, sync; PC holds exactly the phone notes with verified receipts', () async {
    final s = await paired(); final sid = s['session_id'] as String;
    final texts = ['Invented high level in V-1001', 'Action: invented check of LT-101 \u20ac \u{1F600}', 'Node change: invented compressor'];
    await q.add(s, texts[0], []); await q.add(s, texts[1], ['ACTION']); await q.add(s, texts[2], ['NODE_CHANGE']);
    final r = (await c.syncNow())!; expect(r.sent, 3);
    final local = await q.notes(sid); expect(local.every((n) => n.state == 'STORED'), isTrue); expect(local.map((n) => n.seq), [1, 2, 3]);
    final remote = await pcNotes(sid); expect(remote.map((x) => x['note']['note_id']), local.map((n) => n.id)); expect(remote.map((x) => x['note']['text']), texts);
    final st = await c.client!.noteStatus(sid); expect((st['count'], st['last_seq']), (3, 3));
    final sessions = (await pc.cmd('sessions'))['sessions'] as List; expect(sessions.single['note_count'], 3);
  });
  test('the consent wording and its version come from the PC when pairing', () async {
    final s = await paired();
    final known = (await q.knownCases()).single;
    expect(known.consent!.notes, contains('Typed notes will be taken'));
    expect(known.consent!.audioVersion, startsWith('audio-'));
    final n = await q.createSession(pc.caseId, 'BOARD', 'Invented chair', textVersion: known.consent!.notesVersion);
    await c.client!.bindSession(n);
    final sessions = (await pc.cmd('sessions'))['sessions'] as List;
    expect(sessions.map((x) => x['workshop_type']), ['TEAM', 'BOARD']);
    expect(s['workshop_type'], 'TEAM');
  });
  test('QR is one-time and expires; wrong token refused', () async {
    final p = await pc.qr(); await c.pair(p, 'phone A');
    final c2 = LinkController(q, transport: t); await expectLater(c2.pair(p, 'phone B'), throwsA(isA<LinkException>())); // reused
    final p2 = await pc.qr(); await pc.cmd('expire_qr'); await expectLater(c2.pair(p2, 'phone B'), throwsA(isA<LinkException>()));
    expect(c2.state, LinkState.notPaired); c2.dispose();
  });
  test('wrong certificate pin: refused before pairing, nothing sent', () async {
    final good = await pc.qr(); final raw = {'schema': 'eie.wlink.pair/1', 'host': good.host, 'port': good.port, 'cert_sha256': 'b' * 64, 'pair_token': good.pairToken, 'case_id': good.caseId, 'case_title': good.caseTitle};
    final bad = Pairing.parse(_json(raw)); await expectLater(c.pair(bad, 'phone'), throwsA(isA<LinkUnavailable>()));
    // The real token was never presented to the server, so the genuine QR still works.
    await c.pair(good, 'phone'); expect(c.state, LinkState.connected);
  });
  test('offline capture then automatic reconnection with backoff delivers notes', () async {
    final s = await paired(); final sid = s['session_id'] as String;
    t.offline = true; await q.add(s, 'Invented offline note 1', []); await q.add(s, 'Invented offline note 2', ['PARKING']);
    await c.syncNow(); expect(c.state, LinkState.offline); expect((await q.counts(sid)).pending, 2); expect(c.currentBackoff, const Duration(milliseconds: 200));
    await Future.delayed(const Duration(milliseconds: 700)); expect(c.currentBackoff.inMilliseconds, greaterThan(200)); // backing off
    t.offline = false; await until(() => c.state == LinkState.connected);
    await until(() => c.message == 'All notes delivered to the PC.');
    expect((await q.counts(sid)).stored, 2); expect((await pcNotes(sid)).length, 2);
  });
  test('lost acknowledgement: PC stored note but reply lost; retry gets original receipt, no duplicate', () async {
    final s = await paired(); final sid = s['session_id'] as String; await q.add(s, 'Invented note with lost ack', []);
    await pc.cmd('drop_next /note'); await c.syncNow();
    expect(c.state, LinkState.offline); expect((await q.counts(sid)).pending, 1); expect((await pcNotes(sid)).length, 1);
    await until(() => c.message == 'All notes delivered to the PC.');
    expect((await q.counts(sid)).stored, 1); final remote = await pcNotes(sid); expect(remote.length, 1);
    expect((await q.notes(sid)).single.seq, remote.single['receipt']['seq']);
  });
  test('PC restart: 401 => re-pair needed, notes kept, re-pair resyncs idempotently with original attribution', () async {
    final s = await paired(); final sid = s['session_id'] as String; await q.add(s, 'Invented before restart', []); await c.syncNow();
    final firstDevice = c.client!.deviceId;
    await pc.cmd('stop'); await pc.cmd('start');
    await q.add(s, 'Invented after restart', ['ACTION']); await c.syncNow();
    expect(c.state, LinkState.repairNeeded); expect((await q.counts(sid)).pending, 1);
    // Simulate a phone that lost its receipt for note 1 (e.g. app killed before commit): reset it to PENDING.
    await q.db.update('local_note', {'state': 'PENDING', 'stored_seq': null, 'sealed_receipt': null});
    await c.pair(await pc.qr(), 'Invented scribe phone'); await until(() => c.message == 'All notes delivered to the PC.');
    final remote = await pcNotes(sid); expect(remote.length, 2);
    expect(remote.first['receipt']['received_by_device'], firstDevice); expect(remote.last['receipt']['received_by_device'], c.client!.deviceId);
    expect((await q.counts(sid)).stored, 2);
  });
  test('revoked device must re-pair; notes retained', () async {
    final s = await paired(); await pc.cmd('revoke_all'); await q.add(s, 'Invented after revoke', []);
    await c.syncNow(); expect(c.state, LinkState.repairNeeded); expect((await q.counts(s['session_id'] as String)).pending, 1);
  });
  test('wrong case: session for case A is never sent to PC case B', () async {
    final s = await paired(); await q.add(s, 'Invented case A note', []); c.forget();
    final pcB = await DevServer.start(title: 'Invented other meeting B');
    try {
      await c.pair(await pcB.qr(), 'phone'); c.selectSession(s); final r = await c.syncNow();
      expect(r, isNull); expect(c.message, contains('different meeting'));
      expect((await pcB.cmd('sessions'))['sessions'], isEmpty);
      await expectLater(q.sync(c.client!, s), throwsA(isA<WrongCase>()));
      expect((await q.counts(s['session_id'] as String)).pending, 1);
    } finally { await pcB.quit(); }
  });
  test('conflicting note body on PC => CONFLICT, kept on phone, other notes continue', () async {
    final s = await paired(); final sid = s['session_id'] as String;
    final n1 = await q.add(s, 'Invented original wording', []); await q.add(s, 'Invented second note', []);
    await c.client!.bindSession(s); await c.client!.request('POST', '/note', body: {...n1, 'text': 'Invented different wording'});
    final r = (await c.syncNow())!; expect(r.problems, 1); expect(r.sent, 1);
    final local = await q.notes(sid); expect(local.first.state, 'CONFLICT'); expect(local.first.error, 'NOTE_CONFLICT'); expect(local.last.state, 'STORED');
  });
  test('concurrent sync calls share one run: no duplicate sends', () async {
    final s = await paired(); final sid = s['session_id'] as String; for (var i = 0; i < 5; i++) { await q.add(s, 'Invented concurrent $i', []); }
    final before = t.calls; final f = [q.sync(c.client!, s), q.sync(c.client!, s), q.sync(c.client!, s)];
    expect(identical(f[1], f[2]), isTrue, reason: 'late callers share one queued follow-up run');
    final results = await Future.wait(f);
    expect(results[0].sent + results[1].sent, 5);
    expect(t.calls - before, (1 + 5) + 1); // run 1: GET /session + 5 POST /note; follow-up: GET /session only
    expect((await pcNotes(sid)).length, 5);
  });
  test('no remote decision/acceptance route exists for the phone', () async {
    await paired(); await expectLater(c.client!.request('POST', '/decision', body: {}), throwsA(isA<LinkException>()));
  });
}
String _json(Map m) => '{${m.entries.map((e) => '"${e.key}":${e.value is int ? e.value : '"${e.value}"'}').join(',')}}';
