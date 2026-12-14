import 'dart:io';
import 'package:eie_minutes/note_queue.dart';
import 'package:eie_minutes/protocol.dart';
import 'package:flutter_test/flutter_test.dart';
import 'support.dart';

const caseA = '11111111-1111-4111-8111-111111111111';
void main() {
  late Directory dir; late String path; late TestSealer sealer;
  setUp(() { dir = Directory.systemTemp.createTempSync('eie_q'); path = '${dir.path}/q.sqlite'; sealer = TestSealer(); });
  tearDown(() => dir.deleteSync(recursive: true));
  Future<NoteQueue> open([QueueLimits l = const QueueLimits()]) => NoteQueue.open(sealer: sealer, factory: ffiFactory(), path: path, schema: queueSql, limits: l);

  test('the PC consent wording is kept sealed with the meeting and replaced at the next pairing', () async {
    final q = await open();
    await q.rememberCase(caseA, 'Invented meeting', consent: const Consent('AudioWordingQQ', 'audio-1', 'NotesWordingQQ', 'notes-1'));
    expect((await q.knownCases()).single.consent!.audio, 'AudioWordingQQ');
    final stored = (await q.db.query('known_case')).single['sealed_consent'] as String;
    expect(stored.contains('AudioWordingQQ'), isFalse);
    await q.rememberCase(caseA, 'Invented meeting');
    expect((await q.knownCases()).single.consent, isNull);
    await q.close();
  });
  test('only the meeting types of this app are accepted', () async {
    final q = await open(); await q.rememberCase(caseA, 'Invented meeting');
    for (final kind in ['BOARD', 'TEAM', 'PROJECT', 'CLIENT', 'OTHER']) { expect((await q.createSession(caseA, kind, 'f'))['workshop_type'], kind); }
    await expectLater(q.createSession(caseA, 'HAZOP', 'f'), throwsFormatException);
    await q.close();
  });
  test('session needs a known (previously paired) case', () async {
    final q = await open();
    await expectLater(q.createSession(caseA, 'TEAM', 'Invented facilitator'), throwsFormatException);
    await q.rememberCase(caseA, 'Invented site meeting');
    final s = await q.createSession(caseA, 'TEAM', 'Invented facilitator');
    expect(s['consent']['audio_allowed'], false); expect((s['consent']['announced_utc'] as String).endsWith('Z'), isTrue);
    await q.close();
  });
  test('notes persist across app restart (close/reopen) with pending state', () async {
    var q = await open(); await q.rememberCase(caseA, 'Invented case');
    final s = await q.createSession(caseA, 'TEAM', 'Invented facilitator');
    final n1 = await q.add(s, 'Invented blocked outlet', []); final n2 = await q.add(s, 'Invented action: check PSV', ['ACTION', 'PARKING']);
    expect(n1['marks'], ['NONE']); expect(n2['marks'], ['ACTION', 'PARKING']);
    await q.close();
    q = await open();
    final notes = await q.notes(s['session_id'] as String);
    expect(notes.map((n) => n.id), [n1['note_id'], n2['note_id']]);
    expect(notes.every((n) => n.state == 'PENDING'), isTrue);
    expect((await q.counts(s['session_id'] as String)).pending, 2);
    expect((await q.knownCases()).single.title, 'Invented case');
    await q.close();
  });
  test('at rest: database file holds only sealed note text, titles and facilitator', () async {
    final q = await open(); await q.rememberCase(caseA, 'SecretTitleZZ'); final s = await q.createSession(caseA, 'TEAM', 'FacilitatorQQ');
    await q.add(s, 'UniqueNoteTextXYZ', []); await q.close();
    final raw = String.fromCharCodes(File(path).readAsBytesSync());
    for (final secret in ['UniqueNoteTextXYZ', 'SecretTitleZZ', 'FacilitatorQQ']) { expect(raw.contains(secret), isFalse, reason: secret); }
    expect(sealer.sealed, greaterThanOrEqualTo(3));
  });
  test('validation identical to PC; nothing saved on reject', () async {
    final q = await open(); await q.rememberCase(caseA, 'c'); final s = await q.createSession(caseA, 'TEAM', 'f');
    for (final t in ['', '   ', '\u3000', 'a' * 4001, '\u20ac' * 2667, 'bell\u0007']) { await expectLater(q.add(s, t, []), throwsFormatException, reason: t.length.toString()); }
    await expectLater(q.add(s, 'ok', ['NONE', 'ACTION']), throwsFormatException);
    await expectLater(q.add(s, 'ok', ['APPROVE']), throwsFormatException);
    expect((await q.notes(s['session_id'] as String)), isEmpty);
    await q.add(s, '\u00e9' * 4000, []);
    await q.close();
  });
  test('capacity caps refuse new notes without losing existing ones', () async {
    final q = await open(const QueueLimits(maxNotes: 3, maxSessions: 2)); await q.rememberCase(caseA, 'c');
    final s = await q.createSession(caseA, 'TEAM', 'f'); await q.createSession(caseA, 'BOARD', 'f');
    await expectLater(q.createSession(caseA, 'TEAM', 'f'), throwsA(isA<QueueFull>()));
    for (var i = 0; i < 3; i++) { await q.add(s, 'n$i', []); }
    await expectLater(q.add(s, 'overflow', []), throwsA(isA<QueueFull>()));
    expect((await q.notes(s['session_id'] as String)).length, 3);
    await q.close();
  });
  test('byte cap', () async {
    final q = await open(const QueueLimits(maxBytes: 600)); await q.rememberCase(caseA, 'c'); final s = await q.createSession(caseA, 'TEAM', 'f');
    await q.add(s, 'a' * 300, []); await expectLater(q.add(s, 'b' * 300, []), throwsA(isA<QueueFull>())); await q.close();
  });
  test('receipt must match stored note; bad receipt leaves it pending', () async {
    final q = await open(); await q.rememberCase(caseA, 'c'); final s = await q.createSession(caseA, 'TEAM', 'f'); final n = await q.add(s, 'Invented', []);
    final good = {'schema': 'eie.wlink.note_receipt/1', 'case_id': caseA, 'session_id': s['session_id'], 'note_id': n['note_id'], 'text_sha256': digest('Invented'), 'status': 'STORED', 'synthetic_only': true, 'seq': 7, 'received_by_device': '44444444-4444-4444-8444-444444444444'};
    expect(() => q.markReceipt(s, n, {...good, 'text_sha256': digest('Changed')}), throwsFormatException);
    expect((await q.notes(s['session_id'] as String)).single.state, 'PENDING');
    await q.markReceipt(s, n, good); await q.markReceipt(s, n, good); // idempotent
    final stored = (await q.notes(s['session_id'] as String)).single; expect((stored.state, stored.seq), ('STORED', 7));
    await expectLater(q.markReceipt(s, n, {...good, 'seq': 8}), throwsStateError);
    await q.close();
  });
}
String digest(String s) => digestText(s);
