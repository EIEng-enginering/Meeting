// At-rest protection for the phone queue (Stage 3, Grok Rev A).
// KeystoreSealer: AES-256-GCM with a non-exportable Android Keystore key (native MainActivity).
// Notes, session bodies (facilitator name), case titles and receipts are stored sealed; only
// IDs, ordinals, sizes and delivery state are plaintext so the queue can be queried.
import 'package:flutter/services.dart';

abstract class Sealer {
  Future<String> seal(String plain);
  Future<String> open(String sealed);
}

class SealerFailure implements Exception {
  final String code; const SealerFailure(this.code);
  @override String toString() => 'Local storage protection failed ($code)';
}

class KeystoreSealer implements Sealer {
  static const channel = MethodChannel('au.com.eieng/minutes');
  const KeystoreSealer();
  @override
  Future<String> seal(String plain) async {
    try { final r = await channel.invokeMethod<String>('seal', {'plain': plain}); if (r == null || !r.startsWith('k1:')) throw const SealerFailure('SEAL'); return r; }
    on PlatformException catch (e) { throw SealerFailure(e.code); }
  }
  @override
  Future<String> open(String sealed) async {
    if (!sealed.startsWith('k1:')) throw const SealerFailure('FORMAT');
    try { final r = await channel.invokeMethod<String>('unseal', {'sealed': sealed}); if (r == null) throw const SealerFailure('UNSEAL'); return r; }
    on PlatformException catch (e) { throw SealerFailure(e.code); }
  }
}
