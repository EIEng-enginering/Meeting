import 'dart:convert';
import 'dart:io';
import 'package:eie_minutes/protocol.dart';
import 'package:flutter_test/flutter_test.dart';

Map<String, dynamic> qr([Map<String, dynamic> c = const {}]) => {'schema': 'eie.wlink.pair/1', 'host': '192.168.1.20', 'port': 8443, 'cert_sha256': 'a' * 64, 'pair_token': 'x' * 43, 'case_id': '11111111-1111-4111-8111-111111111111', 'case_title': 'Invented case', ...c};

void main() {
  test('consent wording from the PC: used when complete, ignored when anything is missing or odd', () {
    const good = {'audio': 'Our audio wording.', 'audio_version': 'audio-0123456789', 'notes': 'Our notes wording.', 'notes_version': 'notes-0123456789'};
    final c = Consent.read(good)!;
    expect((c.audio, c.notesVersion), ('Our audio wording.', 'notes-0123456789'));
    expect(c.toJson(), good);
    for (final bad in <Object?>[null, 'text', {...good, 'audio': ' '}, {...good, 'notes': 'x' * 1501}, {...good, 'audio_version': 'A B'}, {...good, 'notes_version': 7}]) {
      expect(Consent.read(bad), isNull, reason: '$bad');
    }
  });
  group('shared note vectors (contracts/note_vectors.json) — must match PC typed_notes.normalise', () {
    final vectors = (jsonDecode(File('../contracts/note_vectors.json').readAsStringSync()) as Map)['vectors'] as List;
    test('vector file present', () => expect(vectors.length, greaterThanOrEqualTo(40)));
    for (final v in vectors) {
      test(v['name'] as String, () => expect(validateNote(Map<String, dynamic>.from(v['note'] as Map)), v['expect']));
    }
  });
  group('pairing QR parse', () {
    test('valid', () { final p = Pairing.parse(jsonEncode(qr())); expect(p.port, 8443); expect(p.pinShort, 'aaaa aaaa aaaa aaaa'); });
    for (final bad in <String, Map<String, dynamic>>{
      'public host': {'host': '8.8.8.8'}, 'broadcast': {'host': '192.168.1.255'}, 'hostname': {'host': 'pc.local'}, 'port 0': {'port': 0},
      'port string': {'port': '8443'}, 'short pin': {'cert_sha256': 'a' * 63}, 'upper pin': {'cert_sha256': 'A' * 64}, 'bad case': {'case_id': 'x'},
      'empty title': {'case_title': ' '}, 'short token': {'pair_token': 'x' * 15}, 'token charset': {'pair_token': '${'x' * 40}+/='}, 'schema': {'schema': 'eie.wlink.pair/2'},
    }.entries) { test('rejects ${bad.key}', () => expect(() => Pairing.parse(jsonEncode(qr(bad.value))), throwsFormatException)); }
    test('rejects oversize and non-object', () { expect(() => Pairing.parse('x' * 5000), throwsFormatException); expect(() => Pairing.parse('[1]'), throwsFormatException); });
  });
  test('privateIpv4', () {
    for (final ok in ['10.0.0.1', '172.16.0.1', '172.31.255.1', '192.168.0.10', '127.0.0.1']) { expect(privateIpv4(ok), isTrue, reason: ok); }
    for (final bad in ['172.15.0.1', '172.32.0.1', '8.8.8.8', '192.168.1.255', '010.0.0.1', '1.2.3', '::1']) { expect(privateIpv4(bad), isFalse, reason: bad); }
  });
  test('pythonBlank mirrors str.isspace set, not Dart trim', () { expect(pythonBlank('\u3000\t'), isTrue); expect(pythonBlank('\ufeff'), isFalse); expect(''.trim().isEmpty && pythonBlank(''), isTrue); });
  group('receipt verification', () {
    final session = {'case_id': '11111111-1111-4111-8111-111111111111'};
    final note = {'note_id': '33333333-3333-4333-8333-333333333333', 'session_id': '22222222-2222-4222-8222-222222222222', 'text': 'Invented'};
    Map<String, dynamic> r([Map<String, dynamic> c = const {}]) => {'schema': 'eie.wlink.note_receipt/1', 'case_id': session['case_id'], 'session_id': note['session_id'], 'note_id': note['note_id'], 'text_sha256': digestText('Invented'), 'status': 'STORED', 'synthetic_only': true, 'seq': 1, 'received_by_device': '44444444-4444-4444-8444-444444444444', ...c};
    test('valid', () => verifyReceipt(session, note, r()));
    test('a receipt for real data is accepted', () => verifyReceipt(session, note, r({'synthetic_only': false})));
    for (final bad in [{'text_sha256': digestText('Other')}, {'case_id': '55555555-5555-4555-8555-555555555555'}, {'seq': 0}, {'status': 'ACCEPTED'}, {'synthetic_only': 'no'}, {'note_id': '66666666-6666-4666-8666-666666666666'}]) {
      test('rejects $bad', () => expect(() => verifyReceipt(session, note, r(bad)), throwsFormatException));
    }
  });
}
