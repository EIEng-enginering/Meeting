// EIE Minutes — phone app. Records a meeting (only while the person presses Start recording) or takes typed notes,
// and sends them to the EIE Minutes PC program over the local Wi-Fi. No AI and no internet use on the phone.
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'audio_store.dart';
import 'audio_uploader.dart';
import 'link_controller.dart';
import 'note_queue.dart';
import 'sealer.dart';
import 'ui/home_screen.dart';
import 'ui/recording_bar.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  Object? startupError; NoteQueue? queue;
  try { queue = await NoteQueue.open(sealer: const KeystoreSealer()); } catch (e) { startupError = e; }
  if (queue == null) { runApp(StartupFailure(startupError)); return; }
  final audio = ChannelAudioStore();
  runApp(MinutesApp(queue: queue, controller: LinkController(queue, audio: AudioUploader(audio)), allowManualPairing: kDebugMode, audioStore: audio));
}

class MinutesApp extends StatefulWidget {
  final NoteQueue queue; final LinkController controller; final bool allowManualPairing; final AudioStore? audioStore;
  const MinutesApp({super.key, required this.queue, required this.controller, this.allowManualPairing = false, this.audioStore});
  @override State<MinutesApp> createState() => _MinutesAppState();
}
class _MinutesAppState extends State<MinutesApp> with WidgetsBindingObserver {
  @override void initState(){ super.initState(); WidgetsBinding.instance.addObserver(this); }
  @override void dispose(){ WidgetsBinding.instance.removeObserver(this); super.dispose(); }
  @override void didChangeAppLifecycleState(AppLifecycleState s){ if(s==AppLifecycleState.resumed) widget.controller.nudge(); }
  @override
  Widget build(BuildContext context) => MaterialApp(
    title: 'EIE Minutes',
    debugShowCheckedModeBanner: false,
    // D-23: above every screen, so a recording that is still running is always visible and can be stopped.
    builder: (context, child) => widget.audioStore == null ? child! : RecordingBarHost(store: widget.audioStore!, controller: widget.controller, child: child!),
    theme: ThemeData(colorSchemeSeed: const Color(0xFF0B5394), useMaterial3: true),
    darkTheme: ThemeData(colorSchemeSeed: const Color(0xFF0B5394), brightness: Brightness.dark, useMaterial3: true),
    home: HomeScreen(queue: widget.queue, controller: widget.controller, allowManualPairing: widget.allowManualPairing, audioStore: widget.audioStore),
  );
}

class StartupFailure extends StatelessWidget {
  final Object? error; const StartupFailure(this.error, {super.key});
  @override Widget build(BuildContext context) => const MaterialApp(home: Scaffold(body: Center(child: Padding(padding: EdgeInsets.all(24),
    child: Text('Local note storage could not be opened or unlocked on this phone. No notes were changed. Restart the app; if this persists, contact EIE support.')))));
}
