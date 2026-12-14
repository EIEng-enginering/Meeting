// D-23: the microphone keeps running when the app is closed, so every screen must say so, above all the home screen after reopening.
import 'dart:async';
import 'package:flutter/material.dart';
import '../audio_store.dart';
import '../link_controller.dart';

/// The session whose own audio screen is open. That screen has its own red banner and Stop button, so the app-wide bar stays out of its way.
final ValueNotifier<String?> audioSessionOnScreen = ValueNotifier<String?>(null);

/// Counts recordings that have ended while the app was open, so a screen showing chunk counts knows to read them again.
final ValueNotifier<int> recordingEnded = ValueNotifier<int>(0);

/// Sits above every screen and shows a red bar with Stop for as long as the recording service is recording.
class RecordingBarHost extends StatefulWidget {
  final AudioStore store; final LinkController controller; final Widget child; final Duration poll;
  const RecordingBarHost({super.key, required this.store, required this.controller, required this.child, this.poll = const Duration(seconds: 1)});
  @override State<RecordingBarHost> createState() => _RecordingBarHostState();
}
class _RecordingBarHostState extends State<RecordingBarHost> {
  RecordingStatus rec = const RecordingStatus(); Timer? _timer; bool _stopping = false;
  @override void initState() { super.initState(); audioSessionOnScreen.addListener(_redraw); _timer = Timer.periodic(widget.poll, (_) => _refresh()); _refresh(); }
  @override void dispose() { _timer?.cancel(); audioSessionOnScreen.removeListener(_redraw); super.dispose(); }
  void _redraw() { if (mounted) setState(() {}); }
  Future<void> _refresh() async {
    try {
      final r = await widget.store.status();
      if (!mounted) return;
      final ended = rec.recording && !r.recording;
      final newPart = rec.recording && r.chunks > rec.chunks;
      setState(() => rec = r);
      if (ended) recordingEnded.value++;
      if (newPart || ended) widget.controller.nudge();                 // send it now, whichever screen is open
    } catch (_) {/* keep what was last known: never hide a recording because one status call failed */}
  }
  Future<void> _stop() async {
    setState(() => _stopping = true);
    try { await widget.store.stop(); } catch (_) {/* the bar stays while the service still reports recording */}
    if (mounted) setState(() => _stopping = false);
    await _refresh(); widget.controller.nudge();
  }
  @override
  Widget build(BuildContext context) {
    final show = rec.recording && rec.sessionId != audioSessionOnScreen.value;
    // Laid out bottom-up so the bar is on top of the screen but painted AFTER the page: a page's modal barrier hides everything painted
    // before it from screen readers, which would leave the warning and its Stop button unannounced.
    return Column(verticalDirection: VerticalDirection.up, children: [
      Expanded(child: MediaQuery.removePadding(context: context, removeTop: show, child: widget.child)),
      show
        ? Material(key: const Key('appRecordingBar'), color: Colors.red.shade700, child: SafeArea(bottom: false, child: Padding(
            padding: const EdgeInsets.fromLTRB(12, 4, 8, 4),
            child: Row(children: [
              const Icon(Icons.fiber_manual_record, color: Colors.white), const SizedBox(width: 8),
              Expanded(child: Text(rec.silenced ? 'MICROPHONE TAKEN by a call or another app; the recording is still open' : 'RECORDING: the microphone is on',
                style: const TextStyle(color: Colors.white, fontWeight: FontWeight.bold))),
              FilledButton(key: const Key('appRecordingStop'), style: FilledButton.styleFrom(backgroundColor: Colors.white, foregroundColor: Colors.red.shade700),
                onPressed: _stopping ? null : _stop, child: const Text('Stop')),
            ]))))
        : const SizedBox.shrink(),
    ]);
  }
}
