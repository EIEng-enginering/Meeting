// Stage 4.3 on-device test (Android 12+ emulator or phone), driven by tools/run_android_audio_e2e.py.
// REAL RecordingService (foreground, microphone type), REAL AudioRecord, REAL Keystore sealing of chunks, REAL PinnedTransport upload to the REAL PC server.
// The microphone is whatever the emulator provides (silence unless the host mic is allowed; the runner does not allow it). Synthetic data only.
// RECORD_AUDIO and POST_NOTIFICATIONS are granted by the host with `adb shell pm grant` (the permission dialogs themselves are not driven here).
import 'dart:io';
import 'package:eie_minutes/audio_store.dart';
import 'package:eie_minutes/audio_uploader.dart';
import 'package:eie_minutes/link_controller.dart';
import 'package:eie_minutes/main.dart';
import 'package:eie_minutes/note_queue.dart';
import 'package:eie_minutes/protocol.dart';
import 'package:eie_minutes/sealer.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:sqflite/sqflite.dart';

Future<String> filesDir() async => '${Directory(await getDatabasesPath()).parent.path}/files';
Future<File> waitFile(String name, {int seconds = 180}) async {
  final f = File('${await filesDir()}/$name');
  for (var i = 0; i < seconds * 4; i++) { if (f.existsSync() && f.lengthSync() > 0) { await Future.delayed(const Duration(milliseconds: 500)); return f; } await Future.delayed(const Duration(milliseconds: 250)); }
  throw StateError('host never provided $name');
}
void phase(String p) => debugPrint('E2E_PHASE:$p');
Future<void> pumpFor(WidgetTester t, int seconds) async { for (var i = 0; i < seconds * 10; i++) { await t.pump(const Duration(milliseconds: 100)); } }
/// Real time passes while the foreground service records; pump so the screen refreshes.
Future<void> realWait(WidgetTester t, int seconds) async { for (var i = 0; i < seconds * 2; i++) { await Future.delayed(const Duration(milliseconds: 500)); await t.pump(const Duration(milliseconds: 100)); } }

void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('record about 75 s in the foreground service, chunks sealed, uploaded, verified by the PC, phone copy deleted only after receipts', (t) async {
    final dbDir = await getDatabasesPath(); final dbFile = File('$dbDir/eie_minutes_v1.sqlite'); if (dbFile.existsSync()) dbFile.deleteSync();
    final queue = await NoteQueue.open(sealer: const KeystoreSealer());
    final audio = ChannelAudioStore();
    final controller = LinkController(queue, audio: AudioUploader(audio), minBackoff: const Duration(seconds: 2), maxBackoff: const Duration(seconds: 8));
    await t.pumpWidget(MinutesApp(queue: queue, controller: controller, allowManualPairing: true, audioStore: audio));
    await pumpFor(t, 2);

    for (final n in ['pair.json', 'audio_on', 'new_cert']) { final f = File('${await filesDir()}/$n'); if (f.existsSync()) f.deleteSync(); }
    phase('NEED_QR_TEXT');
    final pairing = Pairing.parse((await waitFile('pair.json')).readAsStringSync().trim());
    final perms = await audio.permissions();
    debugPrint('E2E_PERMS record=${perms.record} notifications=${perms.notifications}');
    expect(perms.record, isTrue, reason: 'the host grants RECORD_AUDIO with pm grant when the test asks for the pairing text');
    await controller.pair(pairing, 'Emulator audio scribe');
    expect(controller.state, LinkState.connected, reason: controller.message ?? '');
    phase('NEED_AUDIO_ON'); await waitFile('audio_on');
    await pumpFor(t, 2);

    // New AUDIO session through the real consent screen.
    await t.tap(find.byKey(Key('newAudioSession-${pairing.caseId}'))); await pumpFor(t, 2);
    await t.enterText(find.byKey(const Key('facilitator')), 'Invented facilitator');
    await t.testTextInput.receiveAction(TextInputAction.done); await pumpFor(t, 1);
    await t.ensureVisible(find.byKey(const Key('informed'))); await pumpFor(t, 1);
    await t.tap(find.byKey(const Key('informed'))); await pumpFor(t, 1);
    await t.ensureVisible(find.byKey(const Key('createSession'))); await pumpFor(t, 1);
    await t.tap(find.byKey(const Key('createSession'))); await pumpFor(t, 3);
    final sid = controller.activeSession!['session_id'] as String; debugPrint('E2E_SESSION:$sid');
    expect(find.byKey(const Key('recordToggle')), findsOneWidget);

    // Start the real foreground service.
    await t.tap(find.byKey(const Key('recordToggle'))); await pumpFor(t, 3);
    expect(find.byKey(const Key('audioError')), findsNothing, reason: 'no error text after Start');
    var st = await audio.status(); debugPrint('E2E_STATUS recording=${st.recording} silenced=${st.silenced} error=${st.error}');
    expect(st.recording, isTrue);
    expect(find.byKey(const Key('recordingBanner')), findsOneWidget);
    phase('RECORDING');
    await realWait(t, 75);
    st = await audio.status(); debugPrint('E2E_STATUS_AFTER recording=${st.recording} chunks=${st.chunks} audioMs=${st.audioMs} silenced=${st.silenced}');
    expect(st.recording, isTrue);
    final during = await audio.chunks(sid); debugPrint('E2E_CHUNKS_DURING ${during.map((c) => '${c.seq}:${c.durationMs}ms:${c.state}').toList()}');
    expect(during.length, greaterThanOrEqualTo(2), reason: 'two 30 s chunks are sealed after 75 s');

    await t.tap(find.byKey(const Key('recordToggle'))); await pumpFor(t, 3);
    st = await audio.status(); expect(st.recording, isFalse);
    phase('STOPPED');
    // Uploads (already running while recording) finish; wait until nothing is pending.
    for (var i = 0; i < 240; i++) { final c = await audio.counts(sid); if (c.pending == 0) break; controller.nudge(); await Future.delayed(const Duration(milliseconds: 500)); await t.pump(const Duration(milliseconds: 100)); }
    final c = await audio.counts(sid); debugPrint('E2E_COUNTS pending=${c.pending} stored=${c.stored} problem=${c.problem} gaps=${c.gaps}');
    expect(c.pending, 0); expect(c.problem, 0); expect(c.stored, greaterThanOrEqualTo(3), reason: '75 s = two full chunks and the final partial one');

    // D-23: leave the audio screen while the real service records; the app-wide bar must show it and stop it.
    final session = controller.activeSession!;
    await t.tap(find.byKey(const Key('recordToggle'))); await pumpFor(t, 3); await realWait(t, 3);
    await t.pageBack(); await pumpFor(t, 3); await realWait(t, 3);
    expect(find.byKey(const Key('recordingBanner')), findsNothing); expect(find.byKey(const Key('appRecordingBar')), findsOneWidget);
    expect((await audio.status()).recording, isTrue);
    await t.tap(find.byKey(const Key('appRecordingStop'))); await realWait(t, 4);
    expect((await audio.status()).recording, isFalse); expect(find.byKey(const Key('appRecordingBar')), findsNothing);
    debugPrint('E2E_STATUS D23 bar shown on home screen and stopped the service');
    // The sound recorded after leaving the screen reaches the PC by itself: nobody opens the recording screen again.
    for (var i = 0; i < 60 && (await audio.counts(sid)).pending > 0; i++) { await realWait(t, 1); }
    expect((await audio.counts(sid)).pending, 0, reason: 'sent while the person stays on the home screen');
    debugPrint('E2E_STATUS D23 the last recording reached the PC from the home screen');

    // D-24: the PC link restarts with a new certificate. Both Android request paths must report the mismatch.
    phase('NEED_NEW_CERT'); await waitFile('new_cert');
    // Something to send that the restarted PC link must not receive.
    await audio.start(sid, sessionOffsetMs(session)); await realWait(t, 3); await audio.stop(); await realWait(t, 3);
    controller.selectSession(session); await controller.syncNow(); await pumpFor(t, 2);
    debugPrint('E2E_STATUS D24 state=${controller.state} message=${controller.message}');
    expect(controller.state, LinkState.repairNeeded); expect(controller.message, contains('scan the new QR'));
    final wav = (await audio.chunks(session['session_id'] as String)).where((x) => x.state == 'PENDING').toList();
    expect(wav, isNotEmpty, reason: 'the recording made after the PC link restarted stays on the phone');
    final bytes = await audio.read(session['session_id'] as String, wav.first.seq);
    await expectLater(controller.client!.postAudio(audioPath(session['session_id'] as String, wav.first.seq, wav.first.startOffsetMs, wav.first.durationMs, wav.first.sha256), bytes),
      throwsA(isA<LinkUnavailable>().having((e) => e.reason, 'reason', 'PIN_MISMATCH')));
    debugPrint('E2E_STATUS D24 audio upload path also reports PIN_MISMATCH');
    phase('DONE');
  }, timeout: const Timeout(Duration(minutes: 15)));
}
