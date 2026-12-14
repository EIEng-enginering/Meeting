// Host widget test of the real screens: offline capture after a known case, consent gate,
// marks, counters and pending state. Transport is offline (no PC), so nothing is delivered.
import 'dart:io';
import 'package:eie_minutes/link_controller.dart';
import 'package:eie_minutes/main.dart';
import 'package:eie_minutes/note_queue.dart';
import 'package:eie_minutes/protocol.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'support.dart';

const caseA = '11111111-1111-4111-8111-111111111111';
void main() {
  testWidgets('offline typed-note capture through the real UI', (t) async {
    late NoteQueue q; late Directory dir;
    await t.runAsync(() async {
      dir = Directory.systemTemp.createTempSync('eie_w');
      q = await NoteQueue.open(sealer: TestSealer(), factory: ffiFactory(), path: '${dir.path}/q.sqlite', schema: queueSql);
      await q.rememberCase(caseA, 'Invented site meeting', consent: const Consent('Own audio wording.', 'audio-own1', 'Own notes wording.', 'notes-own1'));
    });
    t.view.physicalSize = const Size(1200, 2600); t.view.devicePixelRatio = 1.0; addTearDown(t.view.reset);
    final c = LinkController(q, transport: DartPinnedTransport()..offline = true);
    await t.pumpWidget(MinutesApp(queue: q, controller: c, allowManualPairing: true));
    Future<void> settle() async { for (var i = 0; i < 5; i++) { await t.runAsync(() => Future.delayed(const Duration(milliseconds: 50))); await t.pump(); } }
    await settle();
    expect(find.textContaining(RegExp('synthetic', caseSensitive: false)), findsNothing);
    expect(find.text('Invented site meeting'), findsOneWidget);
    expect(find.text('Not paired'), findsOneWidget);
    await t.tap(find.byKey(const Key('newSession-$caseA'))); await t.pumpAndSettle();
    expect(t.widget<FilledButton>(find.byKey(const Key('createSession'))).onPressed, isNull, reason: 'consent gate');
    expect(find.text('Own notes wording.'), findsOneWidget, reason: 'the wording set on the PC is the one read out');
    expect(find.text('Team'), findsOneWidget, reason: 'default meeting type');
    await t.enterText(find.byKey(const Key('facilitator')), 'Invented facilitator');
    await t.tap(find.byKey(const Key('informed'))); await t.pump();
    await t.tap(find.byKey(const Key('createSession'))); await settle(); await t.pumpAndSettle(); await settle();
    expect(find.byKey(const Key('noteText')), findsOneWidget);
    expect(t.widget<FilledButton>(find.byKey(const Key('saveNote'))).onPressed, isNull, reason: 'blank note cannot be saved');
    await t.enterText(find.byKey(const Key('noteText')), 'Invented: LT-101 reads high'); await t.pump();
    expect(find.textContaining('27/4000 characters'), findsOneWidget);
    await t.tap(find.byKey(const Key('mark-ACTION'))); await t.pump();
    await t.tap(find.byKey(const Key('saveNote'))); await settle();
    expect(find.text('Invented: LT-101 reads high'), findsOneWidget);
    expect(find.textContaining('Saved on phone'), findsOneWidget);
    expect(find.textContaining('ACTION'), findsWidgets);
    expect(find.textContaining('0 on PC • 1 waiting'), findsOneWidget);
    final sessions = await t.runAsync(() => q.sessions(caseId: caseA));
    expect(sessions!.single['consent']['audio_allowed'], false);
    expect((sessions.single['consent']['text_version'], sessions.single['workshop_type']), ('notes-own1', 'TEAM'));
    c.dispose(); await t.runAsync(() async { await q.close(); dir.deleteSync(recursive: true); });
  });
}
