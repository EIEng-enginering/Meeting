// Stage 4.3: the real audio screens on the host VM with an in-memory store (the Android microphone service is not available here).
// Proves the consent gate, the permission flow, the visible recording indicator, gap display and the problem-chunk retry. Synthetic only.
import 'dart:io';
import 'package:eie_minutes/audio_uploader.dart';
import 'package:eie_minutes/link_controller.dart';
import 'package:eie_minutes/main.dart';
import 'package:eie_minutes/note_queue.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'support.dart';

const caseA = '11111111-1111-4111-8111-111111111111';
void main() {
  late NoteQueue q; late Directory dir; late FakeAudioStore store; late LinkController c;
  Future<void> setUpApp(WidgetTester t, {bool grant = true}) async {
    await t.runAsync(() async {
      dir = Directory.systemTemp.createTempSync('eie_aw');
      q = await NoteQueue.open(sealer: TestSealer(), factory: ffiFactory(), path: '${dir.path}/q.sqlite', schema: queueSql);
      await q.rememberCase(caseA, 'Invented site meeting');
    });
    store = FakeAudioStore()..grantOnRequest = grant;
    t.view.physicalSize = const Size(1200, 2600); t.view.devicePixelRatio = 1.0; addTearDown(t.view.reset);
    c = LinkController(q, transport: DartPinnedTransport()..offline = true, audio: AudioUploader(store));
    await t.pumpWidget(MinutesApp(queue: q, controller: c, allowManualPairing: true, audioStore: store));
  }
  Future<void> settle(WidgetTester t) async { for (var i = 0; i < 5; i++) { await t.runAsync(() => Future.delayed(const Duration(milliseconds: 50))); await t.pump(); } }
  Future<void> openNewAudioSession(WidgetTester t) async {
    await settle(t);
    await t.tap(find.byKey(const Key('newAudioSession-$caseA'))); await t.pumpAndSettle();
    expect(find.text('New audio session'), findsOneWidget); expect(find.textContaining('This meeting will be recorded'), findsOneWidget);
    expect(t.widget<FilledButton>(find.byKey(const Key('createSession'))).onPressed, isNull, reason: 'consent gate');
    await t.enterText(find.byKey(const Key('facilitator')), 'Invented facilitator');
    await t.tap(find.byKey(const Key('informed'))); await t.pump();
    await t.tap(find.byKey(const Key('createSession'))); await settle(t); await t.pumpAndSettle(); await settle(t);
  }
  Future<void> tearDownApp(WidgetTester t) async { c.dispose(); await t.runAsync(() async { await q.close(); dir.deleteSync(recursive: true); }); }

  testWidgets('audio session: consent gate, permission, visible RECORDING indicator, stop', (t) async {
    await setUpApp(t); await openNewAudioSession(t);
    final sessions = (await t.runAsync(() => q.sessions(caseId: caseA)))!; expect(sessions.single['capture_source'], 'AUDIO'); expect(sessions.single['consent']['audio_allowed'], true);
    expect(find.byKey(const Key('recordToggle')), findsOneWidget); expect(find.byKey(const Key('recordingBanner')), findsNothing); expect(find.byKey(const Key('noGaps')), findsOneWidget);
    expect(find.byKey(const Key('noteText')), findsNothing, reason: 'an audio session has no typed-note editor');
    await t.tap(find.byKey(const Key('recordToggle'))); await settle(t); await t.pump(const Duration(seconds: 2)); await settle(t);
    expect(store.micGranted, isTrue, reason: 'permission is asked at the moment recording starts'); expect(store.starts, 1);
    expect(find.byKey(const Key('recordingBanner')), findsOneWidget); expect(find.textContaining('RECORDING'), findsOneWidget);
    await t.tap(find.byKey(const Key('recordToggle'))); await settle(t); await t.pump(const Duration(seconds: 2)); await settle(t);
    expect(find.byKey(const Key('recordingBanner')), findsNothing); expect(find.text('Start recording'), findsOneWidget);
    await tearDownApp(t);
  });

  testWidgets('D-23: leaving the audio screen keeps a RECORDING bar with Stop on the home screen', (t) async {
    await setUpApp(t); await openNewAudioSession(t);
    await t.tap(find.byKey(const Key('recordToggle'))); await settle(t); await t.pump(const Duration(seconds: 2)); await settle(t);
    expect(find.byKey(const Key('appRecordingBar')), findsNothing, reason: 'the audio screen has its own banner');
    await t.pageBack(); await settle(t); await t.pumpAndSettle(); await t.pump(const Duration(seconds: 2)); await settle(t);
    expect(find.byKey(const Key('recordingBanner')), findsNothing); expect(find.byKey(const Key('appRecordingBar')), findsOneWidget);
    expect(find.textContaining('the microphone is on'), findsOneWidget);
    final sid = (await t.runAsync(() => q.sessions(caseId: caseA)))!.single['session_id'] as String;
    expect(find.textContaining('0 part(s)'), findsOneWidget);
    store.addChunk(sid, 0, 30000);                                   // what the service seals when it is stopped
    await t.tap(find.byKey(const Key('appRecordingStop'))); await settle(t); await t.pump(const Duration(seconds: 2)); await settle(t);
    expect(find.byKey(const Key('appRecordingBar')), findsNothing); expect((await store.status()).recording, isFalse);
    expect(find.textContaining('1 part(s): 0 on PC, 1 waiting'), findsOneWidget, reason: 'the home screen reads the counts again after Stop');
    await tearDownApp(t);
  });

  testWidgets('D-23: app reopened while the service is still recording: the first screen says so', (t) async {
    await setUpApp(t); await t.pumpWidget(const SizedBox.shrink()); c.dispose();
    await store.start('22222222-2222-4222-8222-222222222222', 0);
    c = LinkController(q, transport: DartPinnedTransport()..offline = true, audio: AudioUploader(store));
    await t.pumpWidget(MinutesApp(queue: q, controller: c, audioStore: store)); await settle(t);
    expect(find.text('EIE Minutes'), findsOneWidget); expect(find.byKey(const Key('appRecordingBar')), findsOneWidget);
    // A screen reader must get the warning and the Stop button too (a page below the bar can hide what was painted before it).
    final semantics = t.ensureSemantics(); await t.pump();
    expect(find.semantics.byLabel(RegExp('the microphone is on')), findsOne); expect(find.semantics.byLabel('Stop'), findsOne);
    semantics.dispose();
    await tearDownApp(t);
  });

  testWidgets('microphone permission refused: recording does not start and the person is told why', (t) async {
    await setUpApp(t, grant: false); await openNewAudioSession(t);
    await t.tap(find.byKey(const Key('recordToggle'))); await settle(t);
    expect(store.starts, 0); expect(find.byKey(const Key('audioError')), findsOneWidget); expect(find.textContaining('Microphone permission is needed'), findsOneWidget);
    expect(find.byKey(const Key('recordingBanner')), findsNothing);
    await tearDownApp(t);
  });

  testWidgets('Android refuses the service start: shown, nothing claims to be recording', (t) async {
    await setUpApp(t); await openNewAudioSession(t); store.failStart = 'START_REFUSED';
    await t.tap(find.byKey(const Key('recordToggle'))); await settle(t);
    expect(find.textContaining('Android refused to start the recording service'), findsOneWidget); expect(find.byKey(const Key('recordingBanner')), findsNothing);
    await tearDownApp(t);
  });

  testWidgets('gaps are listed with their reason; problem chunks can be retried by a person', (t) async {
    await setUpApp(t); await openNewAudioSession(t);
    final sid = (await t.runAsync(() => q.sessions(caseId: caseA)))!.single['session_id'] as String;
    store.addChunk(sid, 0, 30000); store.addChunk(sid, 60000, 30000, salt: 4); store.addGap(sid, 30000, 60000, 'INTERRUPTED_BY_CALL');
    await store.markProblem(sid, 1, 'CONFLICT', 'AUDIO_CONFLICT');
    await t.pump(const Duration(seconds: 2)); await settle(t);
    expect(find.textContaining('00:00:30 to 00:01:00'), findsOneWidget); expect(find.textContaining('a call or the phone app used the microphone'), findsOneWidget);
    expect(find.textContaining('not yet reported to the PC'), findsOneWidget);
    expect(find.textContaining('1 need attention'), findsOneWidget);
    await t.tap(find.byKey(const Key('retryProblems'))); await settle(t); await t.pump(const Duration(seconds: 2)); await settle(t);
    expect(find.byKey(const Key('retryProblems')), findsNothing); expect(find.textContaining('2 waiting'), findsOneWidget);
    await tearDownApp(t);
  });
}
