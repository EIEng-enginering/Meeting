// EIE Minutes phone-link protocol. The field names (case_id, workshop_type, ...) are shared with the PC program.
// Supplied ChatGPT Stage 3 source retained; changes: pluggable Transport (native pinned Java
// transport in the app, test transports in tests), validateNote() mirroring the PC runtime
// (typed_notes.normalise) exactly, surrogate/whitespace parity and typed LinkUnavailable errors.
import 'dart:convert';
import 'dart:math';
import 'package:crypto/crypto.dart';
import 'package:flutter/services.dart';

typedef Obj = Map<String, dynamic>;
final uuidPattern = RegExp(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$');
bool uuidOk(dynamic x) => x is String && uuidPattern.hasMatch(x);
String newId() {
  final r = Random.secure();
  final b = List.generate(16, (_) => r.nextInt(256));
  b[6] = (b[6] & 15) | 64; b[8] = (b[8] & 63) | 128;
  final s = b.map((x) => x.toRadixString(16).padLeft(2, '0')).join();
  return '${s.substring(0,8)}-${s.substring(8,12)}-${s.substring(12,16)}-${s.substring(16,20)}-${s.substring(20)}';
}
String digestText(String s) => sha256.convert(utf8.encode(s)).toString();
Obj object(String raw) {
  final x = jsonDecode(raw); if (x is! Map<String,dynamic>) throw const FormatException('Expected JSON object'); return x;
}
bool privateIpv4(String s) {
  final parts = s.split('.'); if (parts.length != 4) return false;
  final p = <int>[];
  for (final a in parts) { final n = int.tryParse(a); if (n == null || n < 0 || n > 255 || n.toString()!=a) return false; p.add(n); }
  return p[3]!=255 && (p[0]==127 || p[0]==10 || (p[0]==172 && p[1]>=16 && p[1]<=31) || (p[0]==192 && p[1]==168));
}

// ---------------- Note validation, identical to the PC runtime ----------------
const maxNoteChars = 4000, maxNoteBytes = 8000, maxSafeInt = 9007199254740991;
const noteMarks = {'PARKING', 'ACTION', 'NODE_CHANGE', 'NONE'};
// Python str.isspace() code points (CPython 3.12/3.13). Dart's trim() differs (e.g. U+FEFF), so
// the PC rule is reproduced explicitly. Shared vectors: contracts/note_vectors.json.
const _pyWhitespace = {9,10,11,12,13,28,29,30,31,32,0x85,0xa0,0x1680,0x2000,0x2001,0x2002,0x2003,0x2004,0x2005,0x2006,0x2007,0x2008,0x2009,0x200a,0x2028,0x2029,0x202f,0x205f,0x3000};
bool pythonBlank(String s) => s.runes.every(_pyWhitespace.contains);
bool _hasLoneSurrogate(String s) => s.runes.any((r) => r >= 0xD800 && r <= 0xDFFF);
/// Returns 'OK' or the exact PC LinkError code for this note body.
String validateNote(Obj b) {
  if (b['schema'] != 'eie.wlink.note/1') return 'INVALID_NOTE_SCHEMA';
  if (!uuidOk(b['note_id']) || !uuidOk(b['session_id'])) return 'INVALID_UUID';
  final o = b['offset_ms'];
  if (o is! int || o < 0 || o > maxSafeInt) return 'INVALID_NOTE_OFFSET';
  final t = b['text'];
  if (t is! String || pythonBlank(t) || t.runes.length > maxNoteChars || t.runes.any((c) => c < 32 && c != 9 && c != 10 && c != 13)) return 'INVALID_NOTE_TEXT';
  if (_hasLoneSurrogate(t)) return 'INVALID_NOTE_TEXT';
  if (utf8.encode(t).length > maxNoteBytes) return 'NOTE_LIMIT';
  final m = b['marks'];
  if (m is! List || m.length > 4 || m.any((x) => x is! String || !noteMarks.contains(x)) || m.toSet().length != m.length || (m.contains('NONE') && m.length > 1)) return 'INVALID_NOTE_MARKS';
  return 'OK';
}

/// The wording the owner set on the PC, with the short version label recorded with every session.
class Consent {
  final String audio, audioVersion, notes, notesVersion;
  const Consent(this.audio, this.audioVersion, this.notes, this.notesVersion);
  /// Null when the PC sent nothing usable; the app then shows its standard wording.
  static Consent? read(Object? x) {
    if (x is! Map) return null;
    final a = x['audio'], av = x['audio_version'], n = x['notes'], nv = x['notes_version'];
    bool text(Object? t) => t is String && t.trim().isNotEmpty && t.length <= 1500;
    bool version(Object? v) => v is String && RegExp(r'^[a-z0-9-]{1,40}$').hasMatch(v);
    if (!text(a) || !version(av) || !text(n) || !version(nv)) return null;
    return Consent(a as String, av as String, n as String, nv as String);
  }
  Obj toJson() => {'audio': audio, 'audio_version': audioVersion, 'notes': notes, 'notes_version': notesVersion};
}

class Pairing {
  final String host, pin, caseId, caseTitle, pairToken;
  final int port;
  Pairing._(this.host,this.port,this.pin,this.caseId,this.caseTitle,this.pairToken);
  factory Pairing.parse(String raw) {
    if (utf8.encode(raw).length > 4096) throw const FormatException('QR too large');
    final x=object(raw);
    final h=x['host'], p=x['port'], pin=x['cert_sha256'], c=x['case_id'], title=x['case_title'], t=x['pair_token'];
    if (x['schema']!='eie.wlink.pair/1' || h is! String || !privateIpv4(h) || p is! int || p<1 || p>65535 || pin is! String || !RegExp(r'^[0-9a-f]{64}$').hasMatch(pin) || !uuidOk(c) || title is! String || title.trim().isEmpty || title.length>120 || t is! String || !RegExp(r'^[A-Za-z0-9_-]{16,128}$').hasMatch(t)) throw const FormatException('Not a valid EIE Minutes pairing code');
    return Pairing._(h,p,pin,c as String,title,t);
  }
  /// Short fingerprint for the human confirmation screen (first 16 hex, grouped).
  String get pinShort => [for (var i = 0; i < 16; i += 4) pin.substring(i, i + 4)].join(' ');
}
class LinkException implements Exception {
  final int status; final String code;
  const LinkException(this.status,this.code);
  /// AUDIO_DISABLED (403) means the PC owner has not switched audio on: the device is still paired, so no re-pair.
  bool get needsRepair => status==401 || (status==403 && code!='AUDIO_DISABLED') || status==503;
  @override String toString()=> 'Phone link: $code ($status)';
}
/// Network/TLS/pin failure: nothing is known to have been stored; local notes stay pending.
class LinkUnavailable implements Exception {
  final String reason; const LinkUnavailable(this.reason);
  @override String toString() => 'Phone link unavailable: $reason';
}

class TransportReply { final int status; final String body; const TransportReply(this.status, this.body); }
abstract class Transport {
  Future<TransportReply> send({required String host, required int port, required String pin, required String method, required String path, String? token, String? body});
  /// Stage 4.3: binary POST (audio/wav chunk). Same pinning and bounds as [send].
  Future<TransportReply> sendBytes({required String host, required int port, required String pin, required String path, required String token, required Uint8List body, String contentType='audio/wav'}) => throw UnimplementedError('sendBytes');
}
/// Production transport: native Java PinnedTransport through the Android method channel.
class ChannelTransport implements Transport {
  static const channel=MethodChannel('au.com.eieng/minutes');
  const ChannelTransport();
  @override
  Future<TransportReply> send({required String host, required int port, required String pin, required String method, required String path, String? token, String? body}) async {
    Map<String,dynamic>? m;
    try { m=await channel.invokeMapMethod<String,dynamic>('request',{'host':host,'port':port,'pin':pin,'method':method,'path':path,'token':token,'body':body}); }
    on PlatformException catch (e) { throw LinkUnavailable(e.code); }
    if(m==null || m['status'] is! int || m['body'] is! String) throw const LinkUnavailable('INVALID_RESPONSE');
    return TransportReply(m['status'] as int, m['body'] as String);
  }
  @override
  Future<TransportReply> sendBytes({required String host, required int port, required String pin, required String path, required String token, required Uint8List body, String contentType='audio/wav'}) async {
    Map<String,dynamic>? m;
    try { m=await channel.invokeMapMethod<String,dynamic>('requestBytes',{'host':host,'port':port,'pin':pin,'method':'POST','path':path,'token':token,'body':body,'content_type':contentType}); }
    on PlatformException catch (e) { throw LinkUnavailable(e.code); }
    if(m==null || m['status'] is! int || m['body'] is! String) throw const LinkUnavailable('INVALID_RESPONSE');
    return TransportReply(m['status'] as int, m['body'] as String);
  }
}

class LinkClient {
  final String host,pin,caseId,caseTitle; final int port;
  final Transport transport;
  String? _token; String? deviceId; Consent? consent;
  LinkClient(Pairing p,{this.transport=const ChannelTransport()}):host=p.host,port=p.port,pin=p.pin,caseId=p.caseId,caseTitle=p.caseTitle;
  bool get connected=>_token!=null;
  void disconnect(){_token=null;}
  Future<Obj> request(String method,String path,{Obj? body,bool pairing=false}) async {
    if(!pairing && _token==null) throw const LinkException(401,'PAIR_REQUIRED');
    final r=await transport.send(host:host,port:port,pin:pin,method:method,path:path,token:pairing?null:_token,body:body==null?null:jsonEncode(body));
    return _finish(r);
  }
  /// Stage 4.3: upload one audio chunk. The PC's answer is checked exactly like a JSON request's.
  Future<Obj> postAudio(String path,Uint8List wav) async {
    if(_token==null) throw const LinkException(401,'PAIR_REQUIRED');
    return _finish(await transport.sendBytes(host:host,port:port,pin:pin,path:path,token:_token!,body:wav));
  }
  Obj _finish(TransportReply r){
    Obj result;
    try { result=object(r.body); } on FormatException { throw const LinkUnavailable('INVALID_RESPONSE'); }
    if(r.status<200 || r.status>=300){final e=result['error']; final code=e is String && RegExp(r'^[A-Z_]{1,80}$').hasMatch(e)?e:'REQUEST_REFUSED'; if(r.status==401 || (r.status==403 && code!='AUDIO_DISABLED') || r.status==503)disconnect(); throw LinkException(r.status,code);}
    return result;
  }
  Future<void> pair(Pairing p,String name) async {
    if(p.caseId!=caseId || p.host!=host || p.pin!=pin || p.port!=port)throw const FormatException('Pairing mismatch');
    final result=await request('POST','/pair',pairing:true,body:{'schema':'eie.wlink.pair_request/1','case_id':caseId,'pair_token':p.pairToken,'device_name':name});
    final t=result['device_token'];if(!uuidOk(result['device_id'])||t is! String||!RegExp(r'^[A-Za-z0-9_-]{16,128}$').hasMatch(t))throw const FormatException('Invalid pairing response');_token=t;deviceId=result['device_id'] as String;consent=Consent.read(result['consent']);
  }
  Future<void> bindSession(Obj local) async {
    if(local['case_id']!=caseId || !uuidOk(local['session_id']))throw const WrongCase();
    Obj response;
    try {response=await request('GET','/session?session_id=${local['session_id']}');}
    on LinkException catch(e){if(e.status!=404)rethrow;response=await request('POST','/session',body:local);}
    verifySession(local,response);
  }
  Future<Obj> audioStatus(String sessionId) async {
    final s=await request('GET','/audio/status?session_id=$sessionId');
    if(s['session_id']!=sessionId||s['case_id']!=caseId||s['chunk_count'] is! int)throw const FormatException('Invalid audio status');
    return s;
  }
  Future<Obj> noteStatus(String sessionId) async {
    final s=await request('GET','/notes/status?session_id=$sessionId');
    if(s['session_id']!=sessionId||s['case_id']!=caseId||s['count'] is! int||s['last_seq'] is! int||s['synthetic_only'] is! bool)throw const FormatException('Invalid note status');
    return s;
  }
}
/// The connected PC meeting is not the one this session was created for. Nothing is sent.
class WrongCase implements Exception { const WrongCase(); @override String toString()=>'Connected PC meeting differs from this session; notes retained on phone'; }

void verifySession(Obj local,Obj remote){
  final audio=local['capture_source']=='AUDIO';
  if(remote['schema']!='eie.wlink.session/1'||remote['case_id']!=local['case_id']||remote['session_id']!=local['session_id']||remote['workshop_type']!=local['workshop_type']||remote['capture_source']!=(audio?'AUDIO':'TYPED_NOTE')||remote['status']!='OPEN'||remote['mode_profile'] is! Map||remote['mode_profile']['id']!=(audio?'A_RECORD_THEN_GENERATE':'E_TYPED_NOTES'))throw const FormatException('Remote session mismatch; nothing sent');
  final a=local['consent'],b=remote['consent'];if(a is! Map||b is! Map||a.keys.any((k)=>a[k]!=b[k]))throw const FormatException('Consent/session mismatch');
}
void verifyReceipt(Obj session,Obj note,Obj r){
  if(r['schema']!='eie.wlink.note_receipt/1'||r['case_id']!=session['case_id']||r['session_id']!=note['session_id']||r['note_id']!=note['note_id']||r['text_sha256']!=digestText(note['text'] as String)||r['status']!='STORED'||r['synthetic_only'] is! bool||r['seq'] is! int||(r['seq'] as int)<1||!uuidOk(r['received_by_device']))throw const FormatException('Invalid note receipt; note remains pending');
}

// ---------------- Stage 4.3: audio chunks ----------------
/// Upload path for one chunk; every value is a number, a UUID or a hash (the Java transport allows exactly this shape).
String audioPath(String sessionId,int seq,int startOffsetMs,int durationMs,String sha256)=>'/audio?session_id=$sessionId&seq=$seq&start_offset_ms=$startOffsetMs&duration_ms=$durationMs&sha256=$sha256';
String digestBytes(List<int> b)=>sha256.convert(b).toString();
/// The PC's receipt must repeat exactly what the phone sent (hash, size, times) before the phone may delete its copy.
void verifyAudioReceipt(Obj session,Obj chunk,Obj r){
  if(r['schema']!='eie.wlink.audio_receipt/1'||r['case_id']!=session['case_id']||r['session_id']!=session['session_id']||r['seq']!=chunk['seq']||r['sha256']!=chunk['sha256']||r['bytes']!=chunk['bytes']||r['start_offset_ms']!=chunk['start_offset_ms']||r['duration_ms']!=chunk['duration_ms']||r['status']!='STORED'||r['synthetic_only'] is! bool||!uuidOk(r['received_by_device']))throw const FormatException('Invalid audio receipt; chunk remains pending');
}
