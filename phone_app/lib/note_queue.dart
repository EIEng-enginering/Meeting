// Durable offline typed-note queue (Stage 3, Grok Rev A).
// Notes are saved on the phone FIRST (no network needed once a case is known), then sent with
// stable note IDs. Delivery is only claimed after a verified PC receipt is stored locally.
// Exact retries are idempotent on the PC (200 + original receipt), which also recovers lost acks.
// Pairing tokens are never stored here (memory only, re-pair after app restart, as approved).
import 'dart:async';
import 'dart:convert';
import 'package:flutter/services.dart';
import 'package:sqflite/sqflite.dart';
import 'protocol.dart';
import 'sealer.dart';

class QueueLimits {
  final int maxSessions, maxNotes, maxBytes;
  const QueueLimits({this.maxSessions = 100, this.maxNotes = 10000, this.maxBytes = 16 * 1024 * 1024});
}
class QueueFull implements Exception { final String message; const QueueFull(this.message); @override String toString() => message; }

class NoteCounts { final int pending, stored, problem; const NoteCounts(this.pending, this.stored, this.problem); int get total => pending + stored + problem; }
class LocalNote {
  final Obj body; final String state; final int? seq; final String? error; final String createdUtc;
  const LocalNote(this.body, this.state, this.seq, this.error, this.createdUtc);
  String get id => body['note_id'] as String; String get text => body['text'] as String; List get marks => body['marks'] as List;
}
class KnownCase { final String caseId, title, lastPairedUtc; final Consent? consent; const KnownCase(this.caseId, this.title, this.lastPairedUtc, [this.consent]); }
class SyncResult { final int sent, duplicates, problems, gapsSent; final bool complete; const SyncResult(this.sent, this.duplicates, this.problems, this.complete, [this.gapsSent = 0]); }

class NoteQueue {
  final Database db; final Sealer sealer; final QueueLimits limits;
  Future<SyncResult>? _active;
  final Map<String, Future<SyncResult>> _queued = {};
  NoteQueue(this.db, this.sealer, {this.limits = const QueueLimits()});

  static Future<NoteQueue> open({required Sealer sealer, DatabaseFactory? factory, String? path, String? schema, QueueLimits limits = const QueueLimits()}) async {
    final ddl = schema ?? await rootBundle.loadString('assets/queue.sql');
    final f = factory ?? databaseFactory;
    final p = path ?? '${await f.getDatabasesPath()}/eie_minutes_v1.sqlite';
    final db = await f.openDatabase(p, options: OpenDatabaseOptions(version: 1,
      onConfigure: (db) async { await db.execute('PRAGMA foreign_keys=ON'); },
      onCreate: (db, _) async { for (final sql in ddl.split(';')) { if (sql.trim().isNotEmpty) await db.execute(sql); } }));
    return NoteQueue(db, sealer, limits: limits);
  }
  Future<void> close() async { await idle(); await db.close(); }

  // ---- known meetings ("cases" on the wire), from verified QR pairing; title and consent wording sealed ----
  Future<void> rememberCase(String caseId, String title, {Consent? consent}) async {
    if (!uuidOk(caseId)) throw const FormatException('Invalid meeting');
    final now = DateTime.now().toUtc().toIso8601String(); final sealed = await sealer.seal(title);
    final wording = consent == null ? null : await sealer.seal(jsonEncode(consent.toJson()));
    await db.transaction((tx) async {
      final n = await tx.update('known_case', {'sealed_title': sealed, 'sealed_consent': wording, 'last_paired_utc': now}, where: 'case_id=?', whereArgs: [caseId]);
      if (n == 0) await tx.insert('known_case', {'case_id': caseId, 'sealed_title': sealed, 'sealed_consent': wording, 'first_paired_utc': now, 'last_paired_utc': now});
    });
  }
  Future<List<KnownCase>> knownCases() async {
    final out = <KnownCase>[];
    for (final r in await db.query('known_case', orderBy: 'last_paired_utc DESC')) {
      final wording = r['sealed_consent'] as String?;
      out.add(KnownCase(r['case_id'] as String, await sealer.open(r['sealed_title'] as String), r['last_paired_utc'] as String,
        wording == null ? null : Consent.read(object(await sealer.open(wording)))));
    }
    return out;
  }

  // ---- sessions ----
  Future<List<Obj>> sessions({String? caseId}) async {
    final rows = await db.query('local_session', where: caseId == null ? null : 'case_id=?', whereArgs: caseId == null ? null : [caseId], orderBy: 'created_utc DESC');
    return [for (final r in rows) object(await sealer.open(r['sealed_body'] as String))];
  }
  Future<Obj> createSession(String caseId,String kind,String facilitator,{String textVersion='notes-v1'}) async {
    if(!uuidOk(caseId)||facilitator.trim().isEmpty||facilitator.trim().length>120||facilitator.runes.any((c)=>c<32))throw const FormatException('Enter your name (1-120 characters)');
    if(!const {'BOARD','TEAM','PROJECT','CLIENT','OTHER'}.contains(kind))throw const FormatException('Unsupported meeting type');
    if((await db.query('known_case',where:'case_id=?',whereArgs:[caseId])).isEmpty)throw const FormatException('Pair with the meeting on the PC once before creating sessions for it');
    final sid=newId(),stamp=_utcZ(DateTime.now().toUtc());
    final b=<String,dynamic>{'schema':'eie.wlink.session_request/1','session_id':sid,'case_id':caseId,'workshop_type':kind,'capture_source':'TYPED_NOTE','consent':{'announced_utc':stamp,'announced_by':facilitator.trim(),'text_version':textVersion,'participants_informed':true,'audio_allowed':false}};
    final sealed=await sealer.seal(jsonEncode(b));
    await db.transaction((tx) async {if((Sqflite.firstIntValue(await tx.rawQuery('SELECT count(*) FROM local_session'))??0)>=limits.maxSessions)throw const QueueFull('Local session limit reached');await tx.insert('local_session',{'id':sid,'case_id':caseId,'sealed_body':sealed,'created_utc':stamp});});
    return b;
  }
  /// Stage 4.3: a session in which the phone records the room audio. The PC refuses it unless its owner
  /// has switched audio on.
  Future<Obj> createAudioSession(String caseId,String kind,String facilitator,{String textVersion='audio-v1'}) async {
    if(!uuidOk(caseId)||facilitator.trim().isEmpty||facilitator.trim().length>120||facilitator.runes.any((c)=>c<32))throw const FormatException('Enter your name (1-120 characters)');
    if(!const {'BOARD','TEAM','PROJECT','CLIENT','OTHER'}.contains(kind))throw const FormatException('Unsupported meeting type');
    if((await db.query('known_case',where:'case_id=?',whereArgs:[caseId])).isEmpty)throw const FormatException('Pair with the meeting on the PC once before creating sessions for it');
    final sid=newId(),stamp=_utcZ(DateTime.now().toUtc());
    final b=<String,dynamic>{'schema':'eie.wlink.session_request/1','session_id':sid,'case_id':caseId,'workshop_type':kind,'capture_source':'AUDIO','consent':{'announced_utc':stamp,'announced_by':facilitator.trim(),'text_version':textVersion,'participants_informed':true,'audio_allowed':true}};
    final sealed=await sealer.seal(jsonEncode(b));
    await db.transaction((tx) async {if((Sqflite.firstIntValue(await tx.rawQuery('SELECT count(*) FROM local_session'))??0)>=limits.maxSessions)throw const QueueFull('Local session limit reached');await tx.insert('local_session',{'id':sid,'case_id':caseId,'sealed_body':sealed,'created_utc':stamp});});
    return b;
  }
  static String _utcZ(DateTime t) { final s = t.toIso8601String(); return s.endsWith('Z') ? s : '${s}Z'; }

  // ---- notes ----
  Future<Obj> add(Obj session,String text,List<String> marks) async {
    final m = marks.isEmpty ? <String>['NONE'] : List<String>.from(marks);
    final stamp=DateTime.parse(session['consent']['announced_utc'] as String);
    final offset=DateTime.now().toUtc().difference(stamp).inMilliseconds;
    final note=<String,dynamic>{'schema':'eie.wlink.note/1','note_id':newId(),'session_id':session['session_id'],'offset_ms':offset<0?0:offset,'text':text,'marks':m};
    final code=validateNote(note);
    if(code!='OK')throw FormatException(code=='NOTE_LIMIT'?'Note is over 8,000 bytes; split it':'Note empty or outside supported limits ($code)');
    final raw=jsonEncode(note),size=utf8.encode(raw).length;
    if(size>16384)throw const FormatException('Encoded note too large');
    final sealed=await sealer.seal(raw);
    await db.transaction((tx) async {
      if((await tx.query('local_session',where:'id=?',whereArgs:[session['session_id']])).isEmpty)throw const FormatException('Unknown local session');
      final totals=(await tx.rawQuery('SELECT count(*) AS n,coalesce(sum(body_bytes),0) AS bytes FROM local_note')).single;
      if((totals['n'] as int)>=limits.maxNotes||(totals['bytes'] as int)+size>limits.maxBytes)throw const QueueFull('Local note capacity reached; no note saved');
      await tx.insert('local_note',{'id':note['note_id'],'session_id':session['session_id'],'sealed_body':sealed,'body_bytes':size,'created_utc':DateTime.now().toUtc().toIso8601String()});
    });
    return note;
  }
  Future<List<LocalNote>> notes(String sessionId,{bool pendingOnly=false}) async {
    final rows=await db.query('local_note',where:'session_id=?${pendingOnly?" AND state='PENDING'":''}',whereArgs:[sessionId],orderBy:'ordinal ASC');
    return [for(final r in rows) LocalNote(object(await sealer.open(r['sealed_body'] as String)),r['state'] as String,r['stored_seq'] as int?,r['last_error'] as String?,r['created_utc'] as String)];
  }
  Future<NoteCounts> counts(String sessionId) async {
    final rows=await db.rawQuery('SELECT state,count(*) AS n FROM local_note WHERE session_id=? GROUP BY state',[sessionId]);
    int p=0,s=0,x=0; for(final r in rows){final n=r['n'] as int; switch(r['state']){case 'PENDING':p=n;break;case 'STORED':s=n;break;default:x+=n;}}
    return NoteCounts(p,s,x);
  }
  Future<int> pendingTotal() async => Sqflite.firstIntValue(await db.rawQuery("SELECT count(*) FROM local_note WHERE state='PENDING'"))??0;

  Future<void> markReceipt(Obj session,Obj note,Obj receipt) async {
    verifyReceipt(session,note,receipt);
    final sealedReceipt=await sealer.seal(jsonEncode(receipt));
    final rows=await db.query('local_note',where:'id=? AND session_id=?',whereArgs:[note['note_id'],session['session_id']]);
    if(rows.length!=1)throw StateError('Local note missing');
    final local=object(await sealer.open(rows.single['sealed_body'] as String));
    if(jsonEncode(local)!=jsonEncode(note))throw StateError('Local note changed');
    final old=rows.single['sealed_receipt'];
    if(old!=null){final prev=object(await sealer.open(old as String));if(jsonEncode(prev)!=jsonEncode(receipt))throw StateError('Receipt conflict');return;}
    await db.update('local_note',{'state':'STORED','stored_seq':receipt['seq'],'sealed_receipt':sealedReceipt,'last_error':null},where:'id=? AND state=?',whereArgs:[note['note_id'],'PENDING']);
  }
  Future<void> _markProblem(String noteId,String state,String code) => db.update('local_note',{'state':state,'last_error':code},where:'id=?',whereArgs:[noteId]);
  /// Human action: return a REJECTED/CONFLICT note to PENDING (it is never deleted automatically).
  Future<void> retryProblem(String noteId) => db.update('local_note',{'state':'PENDING','last_error':null},where:"id=? AND state IN ('CONFLICT','REJECTED')",whereArgs:[noteId]);

  /// Send pending notes of one explicitly selected session. Runs never overlap: a caller arriving
  /// while a run is active shares ONE queued follow-up run, so notes saved after the active run
  /// read its pending list are still sent, and no note is POSTed twice concurrently.
  Future<SyncResult> sync(LinkClient link,Obj session){
    if(_active==null) return _start(link,session);
    final sid=session['session_id'] as String;          // one queued follow-up per session, so no caller gets another session's result
    return _queued[sid] ??= _active!.then((_)=>null,onError:(_)=>null).then((_){_queued.remove(sid);return sync(link,session);});
  }
  Future<SyncResult> _start(LinkClient link,Obj session){final f=_sync(link,session).whenComplete(()=>_active=null);_active=f;return f;}
  /// Completes when no sync run is active or queued (used before closing the database).
  Future<void> idle() async { while(_active!=null||_queued.isNotEmpty){ try{await (_queued.isEmpty?_active:_queued.values.first);}catch(_){} } }
  Future<SyncResult> _sync(LinkClient link,Obj session) async {
    // Explicit selected session and case; never rebinds notes to another case.
    await link.bindSession(session);int sent=0,dup=0,problems=0;
    for(final n in await notes(session['session_id'] as String,pendingOnly:true)){
      Obj receipt;
      try { receipt=await link.request('POST','/note',body:n.body); }
      on LinkException catch(e){
        if(e.code=='NOTE_CONFLICT'){await _markProblem(n.id,'CONFLICT',e.code);problems++;continue;}
        if(e.status==400||e.status==413){await _markProblem(n.id,'REJECTED',e.code);problems++;continue;}
        rethrow; // 401/403/503 (re-pair), 404/409 session problems, 429: stop, keep pending
      }
      await markReceipt(session,n.body,receipt);
      if(receipt['received_by_device']==link.deviceId){sent++;}else{dup++;}
    }
    return SyncResult(sent,dup,problems,true);
  }
}
