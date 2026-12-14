import 'package:flutter/material.dart';
import '../link_controller.dart';

class LinkStatusTile extends StatelessWidget {
  final LinkController c; const LinkStatusTile(this.c, {super.key});
  @override Widget build(BuildContext context) {
    final (IconData icon, Color color, String label) = switch (c.state) {
      LinkState.connected => (Icons.link, Colors.green, 'Connected'),
      LinkState.pairing => (Icons.sync, Colors.blue, 'Pairing'),
      LinkState.offline => (Icons.cloud_off, Colors.orange, 'PC not reachable — retrying'),
      LinkState.repairNeeded => (Icons.qr_code_scanner, Colors.red, 'Re-pair needed'),
      LinkState.notPaired => (Icons.link_off, Colors.grey, 'Not paired'),
    };
    return ListTile(key: const Key('linkStatus'), leading: Icon(icon, color: color), title: Text(label),
      subtitle: Text([if (c.connectedCaseTitle != null) 'PC meeting: ${c.connectedCaseTitle}', if (c.message != null) c.message!].join('\n')));
  }
}

String shortId(String id) => id.substring(0, 8);
