// Connection state and automatic resynchronisation (Stage 3, Grok Rev A).
// Token lives only in memory (LinkClient). Reconnect = bounded exponential backoff while
// pending notes exist and the PC still accepts the token; 401/403/503 => re-pair (new QR).
import 'dart:async';
import 'package:flutter/foundation.dart';
import 'audio_store.dart';
import 'audio_uploader.dart';
import 'note_queue.dart';
import 'protocol.dart';

enum LinkState { notPaired, pairing, connected, offline, repairNeeded }

class LinkController extends ChangeNotifier {
  final NoteQueue queue; final Transport transport; final AudioUploader? audio;
  final Duration minBackoff, maxBackoff;
  LinkController(this.queue,{this.audio,this.transport=const ChannelTransport(),this.minBackoff=const Duration(seconds:2),this.maxBackoff=const Duration(seconds:60)});
  LinkClient? client; LinkState state=LinkState.notPaired; String? message; Obj? activeSession;
  Timer? _retry; Duration _backoff=Duration.zero; DateTime? lastSyncUtc; bool _disposed=false;

  String? get connectedCaseId => client?.caseId;
  String? get connectedCaseTitle => client?.caseTitle;
  bool get connected => client?.connected==true && state==LinkState.connected;
  Duration get currentBackoff => _backoff;

  void _set(LinkState s,[String? m]){state=s;message=m;if(!_disposed)notifyListeners();}

  /// Called after the person confirmed the meeting and fingerprint shown from the QR.
  Future<void> pair(Pairing p,String deviceName) async {
    _cancelRetry(); client?.disconnect();
    final c=LinkClient(p,transport:transport); _set(LinkState.pairing,'Pairing with PC…');
    try { await c.pair(p,deviceName); }
    on LinkException catch(e){ _set(LinkState.notPaired, e.code=='PAIR_REFUSED'?'Pairing refused: the QR code is used, expired or for another meeting. Show a new QR on the PC.':'Pairing refused (${e.code}).'); rethrow; }
    on LinkUnavailable { _set(LinkState.notPaired,'Cannot reach the PC securely. Check the Wi-Fi, that the phone link is started on the PC, and the QR code.'); rethrow; }
    client=c; await queue.rememberCase(p.caseId,p.caseTitle,consent:c.consent); _backoff=Duration.zero;
    _set(LinkState.connected,'Connected to ${p.caseTitle}');
    if(activeSession!=null) unawaited(syncNow());
    unawaited(sendWaiting());          // whatever was kept while the phone was not connected
  }
  void forget(){ _cancelRetry(); client?.disconnect(); client=null; _set(LinkState.notPaired,'Disconnected. Notes stay on this phone.'); }

  void selectSession(Obj? s){ activeSession=s; if(connected) unawaited(s!=null?syncNow():sendWaiting()); }
  bool sessionMatchesConnection(Obj s)=>client!=null && s['case_id']==client!.caseId;

  /// One sync attempt for the open session.
  Future<SyncResult?> syncNow() async {
    final c=client, s=activeSession; if(c==null||s==null) return null;
    return _send(c,s);
  }

  Future<void>? _catchingUp;
  /// Sends what is still waiting in this meeting's OTHER sessions. The recording carries on after its screen is closed, and its
  /// parts must keep reaching the PC (and become words there) without the person opening it again.
  Future<void> sendWaiting() => _catchingUp ??= _sendWaiting().whenComplete(()=>_catchingUp=null);
  Future<void> _sendWaiting() async {
    final c=client; if(c==null||_disposed) return;
    try {
      for(final s in await queue.sessions(caseId:c.caseId)){
        if(_disposed||client!=c||!c.connected) break;
        if(s['session_id']==activeSession?['session_id']||!await _waiting(s)) continue;
        await _send(c,s,background:true);
        if(state!=LinkState.connected) break;
      }
    } catch(_){ /* the phone's own store could not be read just now: everything stays pending and is tried again */ }
  }
  Future<bool> _waiting(Obj s) async {
    final id=s['session_id'] as String;
    if(s['capture_source']!='AUDIO') return (await queue.counts(id)).pending>0;
    final a=audio; if(a==null) return false;
    final n=await a.store.counts(id); return n.pending>0||n.gapsUnsent>0;
  }

  /// Sends one session; schedules retries on network failure. A [background] send that goes well leaves the message about
  /// the session on screen as it is.
  Future<SyncResult?> _send(LinkClient c,Obj s,{bool background=false}) async {
    if(!c.connected){ _set(LinkState.repairNeeded,'Re-pair needed: scan a new QR on the PC.'); return null; }
    if(s['case_id']!=c.caseId){ message='This session belongs to a different meeting than the one connected on the PC. Notes stay on this phone.'; if(!_disposed)notifyListeners(); return null; }
    try {
      if(s['capture_source']=='AUDIO'){
        // Audio session: send recorded chunks and declared gaps (typed notes are not part of an audio session).
        final a=audio; if(a==null){ _set(LinkState.connected,'Audio is not available in this build.'); return null; }
        final r=await a.sync(c,s); lastSyncUtc=DateTime.now().toUtc(); _backoff=Duration.zero; _cancelRetry();
        _sent(background, r.problems>0?'Synced. ${r.problems} audio item(s) need attention.':'All recorded audio delivered to the PC.', r.problems);
        return SyncResult(r.sent,r.duplicates,r.problems,r.complete,r.gapsSent);
      }
      final r=await queue.sync(c,s); lastSyncUtc=DateTime.now().toUtc(); _backoff=Duration.zero; _cancelRetry();
      _sent(background, r.problems>0?'Synced. ${r.problems} note(s) need attention.':'All notes delivered to the PC.', r.problems);
      return r;
    } on LinkException catch(e){
      if(e.needsRepair){ _cancelRetry(); _set(LinkState.repairNeeded, e.code=='CASE_CLOSED'?'The PC stopped the phone link. Notes stay on this phone; pair again when it restarts.':'Re-pair needed (${e.code}). Notes stay on this phone.'); }
      else if(e.code=='AUDIO_DISABLED'){ _cancelRetry(); _set(LinkState.connected,'The PC has not switched audio on. Recorded audio stays on this phone; switch it on at the PC, then press Send now.'); }
      else if(e.status==507||e.code=='STORE_LIMIT'){ _cancelRetry(); _set(LinkState.connected,'The PC cannot take more audio (${e.code}). Recorded audio stays on this phone.'); }
      else { _set(LinkState.connected,'PC refused the session (${e.code}). Notes stay on this phone.'); }
    } on WrongCase { message='Wrong meeting. Notes stay on this phone.'; if(!_disposed)notifyListeners(); }
    on AudioFailure catch(e){ _set(LinkState.connected,describeAudioFailure(e)+' Audio stays on this phone.'); }
    on LinkUnavailable catch(e){
      // D-24: keep trying either way (nothing is ever sent to a certificate that does not match), but never promise delivery that needs a new QR.
      _scheduleRetry();
      final kept=s['capture_source']=='AUDIO'?'Recorded audio stays':'Notes stay';
      if(e.reason=='PIN_MISMATCH'){ _set(LinkState.repairNeeded,'Go to the home screen and scan the new QR on the PC. The phone link was restarted, or this is a different PC. $kept on this phone; nothing is sent until then.'); }
      else { _set(LinkState.offline,'PC not reachable. $kept on this phone and the phone keeps trying. If the phone link was stopped or restarted on the PC, scan its new QR.'); }
    }
    on FormatException catch(e){ _set(LinkState.connected,'Response check failed: ${e.message}. Notes stay pending.'); }
    return null;
  }
  void _sent(bool background,String text,int problems){
    final keep=background && problems==0 && activeSession!=null && state==LinkState.connected;
    _set(LinkState.connected, keep?message:text);
  }
  void _scheduleRetry(){
    _cancelRetry();
    if(_disposed) return;
    _backoff = _backoff==Duration.zero ? minBackoff : Duration(milliseconds: (_backoff.inMilliseconds*2).clamp(minBackoff.inMilliseconds, maxBackoff.inMilliseconds));
    _retry=Timer(_backoff,(){ if(!_disposed){ unawaited(syncNow()); unawaited(sendWaiting()); } });
  }
  void _cancelRetry(){ _retry?.cancel(); _retry=null; }
  /// App resumed / note added: try promptly instead of waiting for the backoff timer.
  void nudge(){ if(client?.connected==true){ _cancelRetry(); unawaited(syncNow()); unawaited(sendWaiting()); } }
  @override void dispose(){ _disposed=true; _cancelRetry(); client?.disconnect(); super.dispose(); }
}
