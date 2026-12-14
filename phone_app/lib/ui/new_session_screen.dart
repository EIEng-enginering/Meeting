import 'package:flutter/material.dart';
import '../note_queue.dart';
import '../protocol.dart';

/// What the person reads out. The PC sends the owner's own wording when the phone pairs (PC: Settings ▸ Recording consent);
/// these are used only if it sent none.
const consentWording = 'Typed notes will be taken during this meeting to prepare draft minutes. No audio is recorded in this session.';
const audioConsentWording = 'This meeting will be recorded on this phone and copied to the meeting PC to prepare draft minutes. The sound stays on that PC. '
  'Voices may be compared on that PC to note who is speaking. The written transcript may be sent to an AI service to help draft the minutes. '
  'Please say now if you do not want to be recorded.';
const meetingTypes = {'BOARD': 'Board', 'TEAM': 'Team', 'PROJECT': 'Project', 'CLIENT': 'Client', 'OTHER': 'Other'};
/// Plain name of a session's meeting type (CUSTOM came from the earlier app).
String meetingTypeName(Object? code) => meetingTypes[code] ?? 'Other';

class NewSessionScreen extends StatefulWidget {
  final NoteQueue queue; final KnownCase knownCase; final bool audio;
  const NewSessionScreen({super.key, required this.queue, required this.knownCase, this.audio = false});
  @override State<NewSessionScreen> createState() => _NewSessionScreenState();
}
class _NewSessionScreenState extends State<NewSessionScreen> {
  final facilitator = TextEditingController(); String kind = 'TEAM'; bool informed = false; String? error; bool busy = false;
  @override void dispose() { facilitator.dispose(); super.dispose(); }
  Consent? get consent => widget.knownCase.consent;
  String get wording => widget.audio ? consent?.audio ?? audioConsentWording : consent?.notes ?? consentWording;
  String get wordingVersion => widget.audio ? consent?.audioVersion ?? 'audio-v1' : consent?.notesVersion ?? 'notes-v1';
  Future<void> _create() async {
    setState(() { busy = true; error = null; });
    try {
      final s = widget.audio
        ? await widget.queue.createAudioSession(widget.knownCase.caseId, kind, facilitator.text, textVersion: wordingVersion)
        : await widget.queue.createSession(widget.knownCase.caseId, kind, facilitator.text, textVersion: wordingVersion);
      if (mounted) Navigator.of(context).pop(s);
    } catch (e) { setState(() { busy = false; error = e is FormatException ? e.message : '$e'; }); }
  }
  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: Text(widget.audio ? 'New audio session' : 'New typed-note session')),
    // Non-lazy scroll view: every field (incl. the consent checkbox) always exists in the tree.
    body: SingleChildScrollView(padding: const EdgeInsets.all(16), child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      Text('Meeting: ${widget.knownCase.title}', style: Theme.of(context).textTheme.titleMedium),
      const SizedBox(height: 12),
      DropdownButtonFormField<String>(key: const Key('meetingType'), initialValue: kind, decoration: const InputDecoration(labelText: 'Meeting type'),
        items: [for (final t in meetingTypes.entries) DropdownMenuItem(value: t.key, child: Text(t.value))], onChanged: (v) => setState(() => kind = v ?? 'TEAM')),
      TextField(key: const Key('facilitator'), controller: facilitator, maxLength: 120, decoration: const InputDecoration(labelText: 'Your name', helperText: 'The person telling the room')),
      const SizedBox(height: 8),
      const Text('Read this to everyone present:'),
      Card(child: Padding(padding: const EdgeInsets.all(12), child: Text(wording, key: const Key('consentText')))),
      if (widget.audio) const ListTile(leading: Icon(Icons.mic), title: Text('Audio recording: ON for this session'), subtitle: Text('The microphone is used only while you press Start recording. Audio must also be switched on at the PC.'))
      else const ListTile(leading: Icon(Icons.mic_off), title: Text('Audio recording: off'), subtitle: Text('This is a typed-note session. The microphone is not used.')),
      CheckboxListTile(key: const Key('informed'), value: informed, onChanged: (v) => setState(() => informed = v == true),
        title: Text(widget.audio ? 'Everyone present has been told this meeting is being recorded, and nobody objected' : 'Those present know notes are being taken')),
      if (error != null) Text(error!, key: const Key('sessionError'), style: const TextStyle(color: Colors.red)),
      const SizedBox(height: 8),
      FilledButton(key: const Key('createSession'), onPressed: (!informed || busy) ? null : _create, child: const Text('Start session')),
    ])));
}
