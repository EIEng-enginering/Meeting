import 'package:flutter/material.dart';
import 'package:mobile_scanner/mobile_scanner.dart';
import '../link_controller.dart';
import '../protocol.dart';

/// Scan the PC's one-time QR (camera), confirm the meeting shown on the PC, then pair.
/// The manual text path exists only in debug builds for synthetic emulator testing.
class PairScreen extends StatefulWidget {
  final LinkController controller; final bool manual;
  const PairScreen({super.key, required this.controller, this.manual = false});
  @override State<PairScreen> createState() => _PairScreenState();
}
class _PairScreenState extends State<PairScreen> {
  final scanner = MobileScannerController(formats: const [BarcodeFormat.qrCode]);
  final manualText = TextEditingController(); final deviceName = TextEditingController(text: 'Meeting phone');
  bool busy = false, confirming = false; String? error;
  @override void dispose() { scanner.dispose(); manualText.dispose(); deviceName.dispose(); super.dispose(); }

  Future<void> _handle(String raw) async {
    if (busy || confirming) return;
    Pairing p;
    try { p = Pairing.parse(raw); } on FormatException { setState(() => error = 'That is not an EIE Minutes pairing code.'); return; }
    // No progress indicator while the person is reading the confirmation: nothing is sent yet.
    setState(() { confirming = true; error = null; });
    if (!widget.manual) await scanner.stop();
    if (!mounted) return;
    final ok = await showDialog<bool>(context: context, barrierDismissible: false, builder: (ctx) => AlertDialog(
      title: const Text('Confirm the meeting'),
      content: SingleChildScrollView(child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
        const Text('Check these match the PC screen before continuing:'),
        const SizedBox(height: 8),
        Text('Meeting: ${p.caseTitle}', key: const Key('confirmCaseTitle'), style: const TextStyle(fontWeight: FontWeight.bold)),
        Text('PC address: ${p.host}:${p.port}'),
        Text('Check code: ${p.pinShort}'),
        const SizedBox(height: 12),
        TextField(key: const Key('deviceName'), controller: deviceName, maxLength: 60, decoration: const InputDecoration(labelText: 'This device name (shown on the PC)')),
      ])),
      actions: [
        TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
        FilledButton(key: const Key('confirmPair'), onPressed: () => Navigator.pop(ctx, true), child: const Text('This is the right meeting — pair')),
      ]));
    setState(() { confirming = false; busy = ok == true; });
    if (ok != true) { if (!widget.manual) await scanner.start(); return; }
    try {
      final name = deviceName.text.trim().isEmpty ? 'Meeting phone' : deviceName.text.trim();
      await widget.controller.pair(p, name);
      if (mounted) Navigator.of(context).pop(true);
    } catch (_) {
      if (!mounted) return;
      setState(() { busy = false; error = widget.controller.message ?? 'Pairing failed.'; });
      if (!widget.manual) await scanner.start();
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: Text(widget.manual ? 'Enter pairing code (debug)' : 'Scan PC pairing QR')),
    body: Column(children: [
      if (error != null) Padding(padding: const EdgeInsets.all(12), child: Text(error!, key: const Key('pairError'), style: const TextStyle(color: Colors.red))),
      if (busy) const LinearProgressIndicator(),
      Expanded(child: widget.manual
        // D-12: scrollable, so the debug pairing form cannot overflow on a normal 683 dp-high phone.
        ? SingleChildScrollView(padding: const EdgeInsets.all(16), child: Column(children: [
            const Text('Debug builds only: paste the synthetic pairing JSON shown by the development server.'),
            TextField(key: const Key('manualPairField'), controller: manualText, maxLines: 6, decoration: const InputDecoration(border: OutlineInputBorder())),
            const SizedBox(height: 8),
            FilledButton(key: const Key('manualPairSubmit'), onPressed: (busy || confirming) ? null : () => _handle(manualText.text.trim()), child: const Text('Continue')),
          ]))
        : MobileScanner(controller: scanner, onDetect: (cap) { for (final b in cap.barcodes) { final v = b.rawValue; if (v != null) { _handle(v); break; } } },
            errorBuilder: (ctx, e) => Center(child: Padding(padding: const EdgeInsets.all(24), child: Text('Camera unavailable (${e.errorCode.name}). Allow camera access for this app in Android settings.'))))),
      const Padding(padding: EdgeInsets.all(12), child: Text('The QR code is single-use and expires after 10 minutes. It only works on the same private Wi-Fi as the PC.')),
    ]));
}
