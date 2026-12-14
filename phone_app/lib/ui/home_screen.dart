import 'package:flutter/material.dart';
import '../audio_store.dart';
import '../link_controller.dart';
import '../note_queue.dart';
import '../protocol.dart';
import 'common.dart';
import 'audio_session_screen.dart';
import 'new_session_screen.dart';
import 'pair_screen.dart';
import 'recording_bar.dart';
import 'session_screen.dart';

class HomeScreen extends StatefulWidget {
  final NoteQueue queue; final LinkController controller; final bool allowManualPairing; final AudioStore? audioStore;
  const HomeScreen({super.key, required this.queue, required this.controller, this.allowManualPairing = false, this.audioStore});
  @override State<HomeScreen> createState() => _HomeScreenState();
}
class _HomeScreenState extends State<HomeScreen> {
  List<KnownCase> cases = []; Map<String, List<Obj>> sessions = {}; Map<String, NoteCounts> counts = {}; Map<String, AudioCounts> audioCounts = {}; String? error;
  @override void initState() { super.initState(); widget.controller.addListener(_reload); recordingEnded.addListener(_reload); _reload(); }
  @override void dispose() { widget.controller.removeListener(_reload); recordingEnded.removeListener(_reload); super.dispose(); }
  Future<void> _reload() async {
    try {
      final k = await widget.queue.knownCases(); final s = <String, List<Obj>>{}; final n = <String, NoteCounts>{}; final ac = <String, AudioCounts>{};
      for (final c in k) { s[c.caseId] = await widget.queue.sessions(caseId: c.caseId); for (final x in s[c.caseId]!) { final id = x['session_id'] as String; if (x['capture_source'] == 'AUDIO') { final a = widget.audioStore; if (a != null) ac[id] = await a.counts(id); } else { n[id] = await widget.queue.counts(id); } } }
      if (mounted) setState(() { cases = k; sessions = s; counts = n; audioCounts = ac; error = null; });
    } catch (e) { if (mounted) setState(() => error = 'Could not read local notes: $e'); }
  }
  Future<void> _pair({bool manual = false}) async {
    await Navigator.of(context).push(MaterialPageRoute(builder: (_) => PairScreen(controller: widget.controller, manual: manual)));
    await _reload();
  }
  Future<void> _newSession(KnownCase k, {bool audio = false}) async {
    final s = await Navigator.of(context).push<Obj>(MaterialPageRoute(builder: (_) => NewSessionScreen(queue: widget.queue, knownCase: k, audio: audio)));
    if (s != null && mounted) await _open(s, k);
  }
  Future<void> _open(Obj s, KnownCase k) async {
    widget.controller.selectSession(s);
    final a = widget.audioStore;
    await Navigator.of(context).push(MaterialPageRoute(builder: (_) => s['capture_source'] == 'AUDIO' && a != null
      ? AudioSessionScreen(store: a, controller: widget.controller, session: s, caseTitle: k.title)
      : SessionScreen(queue: widget.queue, controller: widget.controller, session: s, caseTitle: k.title)));
    widget.controller.selectSession(null); await _reload();
  }
  @override
  Widget build(BuildContext context) {
    final c = widget.controller;
    return Scaffold(
      appBar: AppBar(title: const Text('EIE Minutes'), actions: [
        if (c.client != null) IconButton(key: const Key('disconnect'), tooltip: 'Disconnect', icon: const Icon(Icons.link_off), onPressed: c.forget),
      ]),
      body: ListView(children: [
        LinkStatusTile(c),
        Padding(padding: const EdgeInsets.symmetric(horizontal: 16), child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          FilledButton.icon(key: const Key('scanQr'), style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(52)),
            onPressed: () => _pair(), icon: const Icon(Icons.qr_code_scanner), label: const Text('Scan PC pairing QR')),
          if (widget.allowManualPairing) OutlinedButton.icon(key: const Key('manualPair'), onPressed: () => _pair(manual: true), icon: const Icon(Icons.keyboard), label: const Text('Enter code (debug)')),
        ])),
        if (error != null) Padding(padding: const EdgeInsets.all(16), child: Text(error!, style: const TextStyle(color: Colors.red))),
        if (cases.isEmpty) const Padding(padding: EdgeInsets.all(24), child: Text('On the PC, open EIE Minutes, choose the meeting and press "Record with phone". Then press "Scan PC pairing QR" here. After that you can take notes even without Wi-Fi; they are sent when the phone reconnects to that same meeting.')),
        for (final k in cases) Card(margin: const EdgeInsets.fromLTRB(12, 12, 12, 0), child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          ListTile(title: Text(k.title, style: const TextStyle(fontWeight: FontWeight.bold)), subtitle: Text(c.connectedCaseId == k.caseId ? 'Connected' : 'Not connected')),
          Padding(padding: const EdgeInsets.fromLTRB(16, 0, 16, 8), child: Wrap(spacing: 8, runSpacing: 4, children: [
            if (widget.audioStore != null) FilledButton.tonalIcon(key: Key('newAudioSession-${k.caseId}'), onPressed: () => _newSession(k, audio: true), icon: const Icon(Icons.mic), label: const Text('Record audio')),
            OutlinedButton.icon(key: Key('newSession-${k.caseId}'), onPressed: () => _newSession(k), icon: const Icon(Icons.edit_note), label: const Text('Typed notes')),
          ])),
          for (final s in sessions[k.caseId] ?? const <Obj>[]) ListTile(
            key: Key('session-${s['session_id']}'),
            leading: Icon(s['capture_source'] == 'AUDIO' ? Icons.mic : Icons.edit_note),
            title: Text('${meetingTypeName(s['workshop_type'])} ${s['capture_source'] == 'AUDIO' ? 'audio' : 'typed notes'} — ${s['consent']['announced_by']}'),
            subtitle: Text(s['capture_source'] == 'AUDIO' ? _audioText(audioCounts[s['session_id']]) : _countText(counts[s['session_id']])), onTap: () => _open(s, k)),
        ])),
        const SizedBox(height: 80),
      ]),
    );
  }
  String _audioText(AudioCounts? a) => a == null ? '' : '${a.stored + a.pending + a.problem} part(s): ${a.stored} on PC, ${a.pending} waiting${a.problem > 0 ? ', ${a.problem} need attention' : ''}${a.gaps > 0 ? ', ${a.gaps} gap(s)' : ''}';
  String _countText(NoteCounts? n) => n == null ? '' : '${n.total} note(s): ${n.stored} on PC, ${n.pending} waiting${n.problem > 0 ? ', ${n.problem} need attention' : ''}';
}
