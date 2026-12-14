import 'dart:async';
import 'package:flutter/material.dart';
import '../audio_store.dart';
import '../audio_uploader.dart';
import '../link_controller.dart';
import '../protocol.dart';
import 'common.dart';
import 'new_session_screen.dart';
import 'recording_bar.dart';

const gapReasonText = {
  'INTERRUPTED_BY_CALL': 'a call or the phone app used the microphone',
  'MICROPHONE_UNAVAILABLE': 'another app or the system took the microphone',
  'APP_RESTARTED': 'the app stopped unexpectedly and was restarted',
  'USER_PAUSED': 'recording was stopped',
  'PERMISSION_REVOKED': 'microphone permission was withdrawn',
  'STORAGE_FULL': 'the phone ran out of storage',
  'OTHER': 'an unknown problem',
};
String clock(int ms) { final s = ms ~/ 1000; return '${(s ~/ 3600).toString().padLeft(2, '0')}:${((s % 3600) ~/ 60).toString().padLeft(2, '0')}:${(s % 60).toString().padLeft(2, '0')}'; }

/// Audio session: Start/Stop recording, a clear recording indicator, what has reached the PC, and every gap.
/// Recording itself runs in an Android foreground service, so it continues when the screen locks or this screen is closed.
class AudioSessionScreen extends StatefulWidget {
  final AudioStore store; final LinkController controller; final Obj session; final String caseTitle; final Duration poll;
  const AudioSessionScreen({super.key, required this.store, required this.controller, required this.session, required this.caseTitle, this.poll = const Duration(seconds: 1)});
  @override State<AudioSessionScreen> createState() => _AudioSessionScreenState();
}
class _AudioSessionScreenState extends State<AudioSessionScreen> {
  RecordingStatus rec = const RecordingStatus(); AudioCounts counts = const AudioCounts(0, 0, 0, 0, 0); List<AudioGap> gaps = []; List<AudioChunk> chunks = [];
  String? error; bool busy = false; Timer? _timer; int _lastChunkCount = -1;
  String get sid => widget.session['session_id'] as String;
  bool get mine => rec.recording && rec.sessionId == sid;
  @override void initState() {
    super.initState(); widget.controller.addListener(_refresh); _timer = Timer.periodic(widget.poll, (_) => _refresh()); _refresh();
    WidgetsBinding.instance.addPostFrameCallback((_) { if (mounted) audioSessionOnScreen.value = sid; });
  }
  @override void dispose() {
    _timer?.cancel(); widget.controller.removeListener(_refresh);
    final mySid = sid; WidgetsBinding.instance.addPostFrameCallback((_) { if (audioSessionOnScreen.value == mySid) audioSessionOnScreen.value = null; });
    super.dispose();
  }
  Future<void> _refresh() async {
    try {
      final r = await widget.store.status(); final c = await widget.store.counts(sid); final g = await widget.store.gaps(sid); final k = await widget.store.chunks(sid);
      if (!mounted) return;
      setState(() { rec = r; counts = c; gaps = g; chunks = k; if (r.error != null && r.sessionId == sid && !r.recording) error = describeAudioFailure(AudioFailure(r.error!)); });
      if (k.length != _lastChunkCount) { if (_lastChunkCount >= 0) widget.controller.nudge(); _lastChunkCount = k.length; }   // send each finished chunk promptly
    } catch (e) { if (mounted) setState(() => error = describeAudioFailure(e)); }
  }
  Future<void> _start() async {
    setState(() { busy = true; error = null; });
    try {
      var p = await widget.store.permissions();
      if (!p.record) p = await widget.store.requestPermissions();
      if (!p.record) throw const AudioFailure('PERMISSION_DENIED');
      await widget.store.start(sid, sessionOffsetMs(widget.session));
    } catch (e) { setState(() => error = describeAudioFailure(e)); }
    finally { if (mounted) setState(() => busy = false); await _refresh(); }
  }
  Future<void> _stop() async {
    setState(() { busy = true; error = null; });
    try { await widget.store.stop(); await Future.delayed(const Duration(milliseconds: 400)); } catch (e) { setState(() => error = describeAudioFailure(e)); }
    finally { if (mounted) setState(() => busy = false); await _refresh(); widget.controller.nudge(); }
  }
  Future<void> _retryProblems() async {
    for (final c in chunks) { if (c.state == 'CONFLICT' || c.state == 'REJECTED') await widget.store.retry(sid, c.seq); }
    await _refresh(); widget.controller.nudge();
  }
  @override
  Widget build(BuildContext context) {
    final c = widget.controller; final s = widget.session;
    final wrongCase = c.client != null && !c.sessionMatchesConnection(s);
    return Scaffold(
      appBar: AppBar(title: Text('${meetingTypeName(s['workshop_type'])} meeting audio'), actions: [
        IconButton(key: const Key('syncNow'), tooltip: 'Send now', icon: const Icon(Icons.sync), onPressed: c.client == null ? null : () async { await c.syncNow(); await _refresh(); }),
      ]),
      body: ListView(children: [
        LinkStatusTile(c),
        if (wrongCase) Container(key: const Key('wrongCaseBanner'), width: double.infinity, color: Colors.red.shade100, padding: const EdgeInsets.all(8),
          child: const Text('The meeting connected on the PC is different from this session\'s meeting. Audio stays on this phone and will NOT be sent to it.', style: TextStyle(color: Colors.black))),
        if (mine) Container(key: const Key('recordingBanner'), width: double.infinity, color: Colors.red.shade700, padding: const EdgeInsets.all(12),
          child: Row(children: [const Icon(Icons.fiber_manual_record, color: Colors.white), const SizedBox(width: 8), Expanded(child: Text(
            rec.silenced ? 'MICROPHONE NOT AVAILABLE (a call or another app has it). Not recording this part.' : 'RECORDING  ${clock(rec.liveMs > rec.audioMs ? rec.liveMs : rec.audioMs)}  •  ${rec.chunks} part(s) saved',
            key: const Key('recordingText'), style: const TextStyle(color: Colors.white, fontWeight: FontWeight.bold)))])),
        if (rec.recording && !mine) const Padding(padding: EdgeInsets.all(12), child: Text('Another session is being recorded. Stop it first.', key: Key('otherRecording'))),
        Padding(padding: const EdgeInsets.all(12), child: Text(widget.caseTitle, style: const TextStyle(fontWeight: FontWeight.bold))),
        Padding(padding: const EdgeInsets.symmetric(horizontal: 12), child: mine
          ? FilledButton.icon(key: const Key('recordToggle'), style: FilledButton.styleFrom(backgroundColor: Colors.red.shade700, foregroundColor: Colors.white, minimumSize: const Size.fromHeight(64)), onPressed: busy ? null : _stop, icon: const Icon(Icons.stop), label: const Text('Stop recording'))
          : FilledButton.icon(key: const Key('recordToggle'), style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(64)), onPressed: (busy || rec.recording) ? null : _start, icon: const Icon(Icons.mic), label: const Text('Start recording'))),
        if (error != null) Padding(padding: const EdgeInsets.all(12), child: Text(error!, key: const Key('audioError'), style: const TextStyle(color: Colors.red))),
        Padding(padding: const EdgeInsets.all(12), child: Text(
          '${counts.stored} part(s) on PC • ${counts.pending} waiting${counts.problem > 0 ? ' • ${counts.problem} need attention' : ''}', key: const Key('audioCounts'))),
        if (counts.problem > 0) Padding(padding: const EdgeInsets.symmetric(horizontal: 12), child: OutlinedButton(key: const Key('retryProblems'), onPressed: _retryProblems, child: const Text('Try the problem parts again'))),
        const Padding(padding: EdgeInsets.fromLTRB(12, 12, 12, 0), child: Text('Gaps (no audio recorded)', style: TextStyle(fontWeight: FontWeight.bold))),
        if (gaps.isEmpty) const Padding(padding: EdgeInsets.all(12), child: Text('None so far.', key: Key('noGaps'))),
        for (final g in gaps) ListTile(key: Key('gap-${g.index}'), dense: true, leading: const Icon(Icons.mic_off),
          title: Text('${clock(g.startOffsetMs)} to ${clock(g.endOffsetMs)}'), subtitle: Text('${gapReasonText[g.reason] ?? g.reason}${g.sent ? '' : '  •  not yet reported to the PC'}')),
        const Padding(padding: EdgeInsets.all(12), child: Text('Sound is saved every 30 seconds, locked on this phone, until the PC confirms it has an exact copy. Then the copy on the phone is deleted.', style: TextStyle(fontSize: 12))),
      ]),
    );
  }
}
