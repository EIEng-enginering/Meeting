import 'dart:convert';
import 'package:flutter/material.dart';
import '../link_controller.dart';
import '../note_queue.dart';
import '../protocol.dart';
import 'common.dart';
import 'new_session_screen.dart';

/// Typed-note editor for one explicitly selected session. Every note is saved on the phone first.
class SessionScreen extends StatefulWidget {
  final NoteQueue queue;
  final LinkController controller;
  final Obj session;
  final String caseTitle;
  const SessionScreen({
    super.key,
    required this.queue,
    required this.controller,
    required this.session,
    required this.caseTitle,
  });
  @override
  State<SessionScreen> createState() => _SessionScreenState();
}

class _SessionScreenState extends State<SessionScreen> {
  final text = TextEditingController();
  final marks = <String>{};
  List<LocalNote> notes = [];
  NoteCounts counts = const NoteCounts(0, 0, 0);
  String? error;
  bool saving = false;
  String get sid => widget.session['session_id'] as String;
  @override
  void initState() {
    super.initState();
    widget.controller.addListener(_reload);
    text.addListener(() => setState(() {}));
    _reload();
  }

  @override
  void dispose() {
    widget.controller.removeListener(_reload);
    text.dispose();
    super.dispose();
  }

  Future<void> _reload() async {
    final n = await widget.queue.notes(sid);
    final c = await widget.queue.counts(sid);
    if (mounted)
      setState(() {
        notes = n.reversed.toList();
        counts = c;
      });
  }

  Future<void> _save() async {
    setState(() {
      saving = true;
      error = null;
    });
    try {
      await widget.queue.add(widget.session, text.text, marks.toList()..sort());
      text.clear();
      marks.clear();
      await _reload();
      widget.controller.nudge();
    } catch (e) {
      setState(() => error = e is FormatException ? e.message : '$e');
    } finally {
      if (mounted) setState(() => saving = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final c = widget.controller;
    final s = widget.session;
    final wrongCase = c.client != null && !c.sessionMatchesConnection(s);
    final bytes = utf8.encode(text.text).length, chars = text.text.runes.length;
    return Scaffold(
      appBar: AppBar(
        title: Text('${meetingTypeName(s['workshop_type'])} meeting notes'),
        actions: [
          IconButton(
            key: const Key('syncNow'),
            tooltip: 'Send now',
            icon: const Icon(Icons.sync),
            onPressed: c.client == null
                ? null
                : () async {
                    await c.syncNow();
                    await _reload();
                  },
          ),
        ],
      ),
      body: Column(
        children: [
          LinkStatusTile(c),
          if (wrongCase)
            Container(
              key: const Key('wrongCaseBanner'),
              width: double.infinity,
              color: Colors.red.shade100,
              padding: const EdgeInsets.all(8),
              child: const Text(
                'The meeting connected on the PC is different from this session\'s meeting. Notes stay on this phone and will NOT be sent to it.',
                style: TextStyle(color: Colors.black),
              ),
            ),
          // One scrollable list: the editor scrolls with the notes, so nothing is hidden behind the
          // soft keyboard on small phones (found on the emulator, defect D-06).
          Expanded(
            child: ListView.builder(
              key: const Key('noteList'),
              itemCount: notes.length + 2,
              itemBuilder: (_, idx) {
                if (idx == 0)
                  return Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      Padding(
                        padding: const EdgeInsets.symmetric(horizontal: 12),
                        child: Row(
                          children: [
                            Expanded(
                              child: Text(
                                widget.caseTitle,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(
                                  fontWeight: FontWeight.bold,
                                ),
                              ),
                            ),
                            Text(
                              '${counts.stored} on PC • ${counts.pending} waiting${counts.problem > 0 ? ' • ${counts.problem} attention' : ''}',
                              key: const Key('counts'),
                            ),
                          ],
                        ),
                      ),
                      Padding(
                        padding: const EdgeInsets.all(12),
                        child: Column(
                          children: [
                            TextField(
                              key: const Key('noteText'),
                              controller: text,
                              minLines: 2,
                              maxLines: 6,
                              textCapitalization: TextCapitalization.sentences,
                              decoration: InputDecoration(
                                border: const OutlineInputBorder(),
                                labelText: 'Typed note',
                                counterText:
                                    '$chars/4000 characters • $bytes/8000 bytes',
                              ),
                            ),
                            Wrap(
                              spacing: 6,
                              children: [
                                for (final m in const [
                                  'ACTION',
                                  'PARKING',
                                  'NODE_CHANGE',
                                ])
                                  FilterChip(
                                    key: Key('mark-$m'),
                                    label: Text(
                                      m == 'NODE_CHANGE'
                                          ? 'New topic'
                                          : m == 'PARKING'
                                          ? 'Parking lot'
                                          : 'Action',
                                    ),
                                    selected: marks.contains(m),
                                    onSelected: (v) => setState(
                                      () => v ? marks.add(m) : marks.remove(m),
                                    ),
                                  ),
                              ],
                            ),
                            if (error != null)
                              Text(
                                error!,
                                key: const Key('noteError'),
                                style: const TextStyle(color: Colors.red),
                              ),
                            Align(
                              alignment: Alignment.centerRight,
                              child: FilledButton.icon(
                                key: const Key('saveNote'),
                                onPressed: saving || text.text.trim().isEmpty
                                    ? null
                                    : _save,
                                icon: const Icon(Icons.save),
                                label: const Text('Save note'),
                              ),
                            ),
                          ],
                        ),
                      ),
                    ],
                  );
                if (idx == 1) return const Divider(height: 1);
                final i = idx - 2;
                final n = notes[i];
                final (IconData icon, Color col, String st) = switch (n.state) {
                  'STORED' => (
                    Icons.check_circle,
                    Colors.green,
                    'On PC (#${n.seq})',
                  ),
                  'PENDING' => (
                    Icons.schedule,
                    Colors.orange,
                    'Saved on phone • waiting',
                  ),
                  'CONFLICT' => (
                    Icons.error,
                    Colors.red,
                    'Conflict on PC (${n.error}) — kept on phone',
                  ),
                  _ => (
                    Icons.error_outline,
                    Colors.red,
                    'PC refused (${n.error}) — kept on phone',
                  ),
                };
                return ListTile(
                  key: Key('note-${n.id}'),
                  leading: Icon(icon, color: col),
                  title: Text(
                    n.text,
                    maxLines: 3,
                    overflow: TextOverflow.ellipsis,
                  ),
                  subtitle: Text(
                    '$st${n.marks.first == 'NONE' ? '' : ' • ${n.marks.map((m) => m == 'NODE_CHANGE' ? 'NEW TOPIC' : m).join(', ')}'}',
                  ),
                  trailing: (n.state == 'CONFLICT' || n.state == 'REJECTED')
                      ? IconButton(
                          tooltip: 'Retry',
                          icon: const Icon(Icons.replay),
                          onPressed: () async {
                            await widget.queue.retryProblem(n.id);
                            await _reload();
                            widget.controller.nudge();
                          },
                        )
                      : null,
                );
              },
            ),
          ),
        ],
      ),
    );
  }
}
