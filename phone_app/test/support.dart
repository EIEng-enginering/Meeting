// Test support (host VM only). Synthetic data only.
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math' as math;
import 'package:crypto/crypto.dart';
import 'dart:typed_data';
import 'package:eie_minutes/audio_store.dart';
import 'package:eie_minutes/protocol.dart';
import 'package:eie_minutes/sealer.dart';
import 'package:sqflite_common_ffi/sqflite_ffi.dart';

/// Reversible test sealer (NOT encryption). Lets tests prove that the queue only ever stores
/// sealer output; the Android build uses KeystoreSealer (AES-GCM) instead.
class TestSealer implements Sealer {
  int sealed = 0;
  @override Future<String> seal(String plain) async { sealed++; return 't1:${base64.encode(utf8.encode(plain).reversed.toList())}'; }
  @override Future<String> open(String s) async { if (!s.startsWith('t1:')) throw const SealerFailure('FORMAT'); return utf8.decode(base64.decode(s.substring(3)).reversed.toList()); }
}

final String queueSql = File('assets/queue.sql').readAsStringSync();
DatabaseFactory ffiFactory() { sqfliteFfiInit(); return databaseFactoryFfi; }

/// Test-only Dart pinned TLS client mirroring PinnedTransport's rules (exact leaf SHA-256 before
/// any bytes are written; HTTP/1.0; JSON only; no redirects). The app ships the Java transport.
class DartPinnedTransport implements Transport {
  bool offline = false; int calls = 0;
  @override
  Future<TransportReply> sendBytes({required String host, required int port, required String pin, required String path, required String token, required Uint8List body, String contentType = 'audio/wav'}) =>
    _exchange(host, port, pin, 'POST', path, token, body, contentType);
  @override
  Future<TransportReply> send({required String host, required int port, required String pin, required String method, required String path, String? token, String? body}) =>
    _exchange(host, port, pin, method, path, token, body == null ? <int>[] : utf8.encode(body), 'application/json');
  Future<TransportReply> _exchange(String host, int port, String pin, String method, String path, String? token, List<int> payload, String contentType) async {
    calls++;
    if (offline) throw const LinkUnavailable('TEST_OFFLINE');
    SecureSocket s; var otherCertificate = false;
    try {
      s = await SecureSocket.connect(host, port, timeout: const Duration(seconds: 3),
        onBadCertificate: (c) { final same = sha256.convert(c.der).toString() == pin; otherCertificate = !same; return same; });
    } on Object { throw LinkUnavailable(otherCertificate ? 'PIN_MISMATCH' : 'CONNECT'); }
    try {
      final peer = s.peerCertificate;
      if (peer == null || sha256.convert(peer.der).toString() != pin) throw const LinkUnavailable('PIN_MISMATCH');
      final h = StringBuffer('$method $path HTTP/1.0\r\nHost: $host:$port\r\nConnection: close\r\nAccept: application/json\r\n');
      if (token != null) h.write('Authorization: Bearer $token\r\n');
      if (method == 'POST') h.write('Content-Type: $contentType\r\nContent-Length: ${payload.length}\r\n');
      h.write('\r\n'); s.add(ascii.encode(h.toString())); s.add(payload); await s.flush();
      final bytes = <int>[]; await for (final c in s.timeout(const Duration(seconds: 8))) { bytes.addAll(c); if (bytes.length > 262144 + 16384) throw const LinkUnavailable('LIMIT'); }
      final split = _indexOf(bytes, const [13, 10, 13, 10]); if (split < 0) throw const LinkUnavailable('TRUNCATED');
      final head = ascii.decode(bytes.sublist(0, split)).split('\r\n'); final status = int.parse(head.first.substring(9, 12));
      if (status >= 300 && status < 400) throw const LinkUnavailable('REDIRECT_REFUSED');
      if (!head.any((x) => x.toLowerCase().startsWith('content-type: application/json'))) throw const LinkUnavailable('JSON_REQUIRED');
      return TransportReply(status, utf8.decode(bytes.sublist(split + 4)));
    } on LinkUnavailable { rethrow; } on Object { throw const LinkUnavailable('IO'); }
    finally { s.destroy(); }
  }
  static int _indexOf(List<int> b, List<int> p) { for (var i = 0; i + p.length <= b.length; i++) { var ok = true; for (var j = 0; j < p.length; j++) { if (b[i + j] != p[j]) { ok = false; break; } } if (ok) return i; } return -1; }
}

/// Drives tools/wlink_dev_server.py (the REAL PC server code) over stdin/stdout.
class DevServer {
  final Process p; final StreamIterator<String> _lines; final Map<String, dynamic> ready;
  DevServer._(this.p, this._lines, this.ready);
  static String get python => Platform.environment['WLINK_PYTHON'] ?? 'python3';
  static Future<DevServer> start({String? caseId, String? title}) async {
    final p = await Process.start(python, ['../tools/wlink_dev_server.py', if (caseId != null) ...['--case-id', caseId], if (title != null) ...['--title', title]],
      environment: {'PYTHONDONTWRITEBYTECODE': '1'});
    final it = StreamIterator(p.stdout.transform(utf8.decoder).transform(const LineSplitter()));
    p.stderr.transform(utf8.decoder).listen((e) => stderr.write('[dev-server] $e'));
    if (!await it.moveNext().timeout(const Duration(seconds: 30))) throw StateError('dev server did not start');
    return DevServer._(p, it, jsonDecode(it.current) as Map<String, dynamic>);
  }
  String get caseId => ready['case_id'] as String;
  Future<Map<String, dynamic>> cmd(String c) async { p.stdin.writeln(c); await p.stdin.flush(); if (!await _lines.moveNext().timeout(const Duration(seconds: 20))) throw StateError('server closed'); return jsonDecode(_lines.current) as Map<String, dynamic>; }
  Future<Pairing> qr() async => Pairing.parse(jsonEncode((await cmd('qr'))['qr']));
  Future<void> quit() async { try { p.stdin.writeln('quit'); await p.stdin.flush(); } catch (_) {} await p.exitCode.timeout(const Duration(seconds: 15), onTimeout: () { p.kill(); return -1; }); }
}

/// A canonical 16 kHz mono 16-bit WAV (44-byte header) of [ms] milliseconds of an invented tone, as the PC requires.
Uint8List toneWav(int ms, {int hz = 440, int amp = 6000, int salt = 0}) {
  final n = ms * 16; final data = ByteData(44 + n * 2);
  void tag(int o, String t) { for (var i = 0; i < 4; i++) { data.setUint8(o + i, t.codeUnitAt(i)); } }
  tag(0, 'RIFF'); data.setUint32(4, 36 + n * 2, Endian.little); tag(8, 'WAVE'); tag(12, 'fmt '); data.setUint32(16, 16, Endian.little); data.setUint16(20, 1, Endian.little); data.setUint16(22, 1, Endian.little);
  data.setUint32(24, 16000, Endian.little); data.setUint32(28, 32000, Endian.little); data.setUint16(32, 2, Endian.little); data.setUint16(34, 16, Endian.little); tag(36, 'data'); data.setUint32(40, n * 2, Endian.little);
  for (var i = 0; i < n; i++) { data.setInt16(44 + i * 2, (amp * math.sin(2 * math.pi * (hz + salt) * i / 16000)).round(), Endian.little); }
  return data.buffer.asUint8List();
}

/// In-memory audio store (the Android service and sealed store are not available on the host VM). Behaves like the native store: chunks are
/// PENDING until a receipt is stored, then the audio is dropped; gaps are kept with a sent flag. [addChunk] simulates the recorder sealing a chunk.
class FakeAudioStore extends AudioStore {
  final Map<String, List<_Row>> _rows = {}; final Map<String, List<AudioGap>> _gaps = {}; bool micGranted = false, grantOnRequest = true;
  RecordingStatus _status = const RecordingStatus(); int starts = 0; String? failStart; int dropped = 0;
  @override Future<AudioPermissions> permissions() async => AudioPermissions(micGranted, true);
  @override Future<AudioPermissions> requestPermissions() async { micGranted = grantOnRequest; return AudioPermissions(micGranted, true); }
  @override Future<void> start(String sessionId, int startOffsetMs) async { if (failStart != null) throw AudioFailure(failStart!); starts++; _status = RecordingStatus(recording: true, sessionId: sessionId); }
  @override Future<void> stop() async { _status = RecordingStatus(sessionId: _status.sessionId); }
  @override Future<RecordingStatus> status() async => _status;
  AudioChunk addChunk(String sid, int startMs, int durMs, {int salt = 0}) {
    final wav = toneWav(durMs, salt: salt); final rows = _rows.putIfAbsent(sid, () => []);
    final r = _Row(rows.length, startMs, durMs, wav); rows.add(r); return r.chunk;
  }
  void addGap(String sid, int s, int e, String reason) { final g = _gaps.putIfAbsent(sid, () => []); g.add(AudioGap(g.length, s, e, reason, false)); }
  void damage(String sid, int seq) { final r = _rows[sid]![seq]; r.wav = Uint8List.fromList(r.wav)..[100] ^= 0xff; }
  @override Future<List<AudioChunk>> chunks(String sid) async => [for (final r in _rows[sid] ?? const <_Row>[]) r.chunk];
  @override Future<Uint8List> read(String sid, int seq) async { final r = _rows[sid]![seq]; if (r.wav.isEmpty) throw const AudioFailure('AUDIO_FILE_MISSING'); return r.wav; }
  @override Future<void> markStored(String sid, int seq, Obj receipt) async { final r = _rows[sid]![seq]; r.state = 'STORED'; r.receipt = receipt; if (r.wav.isNotEmpty) { dropped++; } r.wav = Uint8List(0); }
  @override Future<void> markProblem(String sid, int seq, String state, String code) async { final r = _rows[sid]![seq]; r.state = state; r.error = code; }
  @override Future<void> retry(String sid, int seq) async { final r = _rows[sid]![seq]; if (r.state == 'CONFLICT' || r.state == 'REJECTED') { r.state = 'PENDING'; r.error = null; } }
  @override Future<List<AudioGap>> gaps(String sid) async => List.of(_gaps[sid] ?? const []);
  @override Future<void> markGapSent(String sid, int index) async { final g = _gaps[sid]![index]; _gaps[sid]![index] = AudioGap(g.index, g.startOffsetMs, g.endOffsetMs, g.reason, true); }
  Obj? receiptOf(String sid, int seq) => _rows[sid]![seq].receipt;
}
class _Row {
  final int seq, start, dur; Uint8List wav; final String sha; final int bytes; String state = 'PENDING'; String? error; Obj? receipt;
  _Row(this.seq, this.start, this.dur, Uint8List w) : wav = w, sha = digestBytes(w), bytes = w.length;
  AudioChunk get chunk => AudioChunk(seq, start, dur, bytes, sha, state, error, wav.isNotEmpty);
}
