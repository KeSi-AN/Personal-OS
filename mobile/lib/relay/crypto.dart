import 'dart:convert';

import 'package:crypto/crypto.dart' as hash;
import 'package:cryptography/cryptography.dart';

/// The relay's end-to-end encryption, the same as Personal OS's
/// `personal_os/integrations/relay.py` (docs/RELAY.md):
///
/// * token = sha256("donna-relay-token:" + secret), hex: sent to Supabase,
///   which keeps only its hash, to find your channel
/// * key = sha256("donna-relay-key:" + secret): AES-256-GCM, never sent
/// * a sealed body = base64(nonce 12 bytes + ciphertext + tag 16 bytes), with
///   its kind ("digest", "to_pc", ...) as associated data
abstract final class RelayCrypto {
  static final _aes = AesGcm.with256bits();

  static String tokenOf(List<int> secret) =>
      hash.sha256.convert([...utf8.encode('donna-relay-token:'), ...secret]).toString();

  static List<int> keyOf(List<int> secret) =>
      hash.sha256.convert([...utf8.encode('donna-relay-key:'), ...secret]).bytes;

  static Future<String> seal(List<int> key, String aad, Object? value) async {
    final nonce = _aes.newNonce();
    final box = await _aes.encrypt(
      utf8.encode(jsonEncode(value)),
      secretKey: SecretKey(key),
      nonce: nonce,
      aad: utf8.encode(aad),
    );
    return base64.encode([...nonce, ...box.cipherText, ...box.mac.bytes]);
  }

  /// The value, or throws [RelayCryptoError] if it isn't ours or was changed.
  static Future<Object?> unseal(List<int> key, String aad, String body) async {
    try {
      final raw = base64.decode(body);
      if (raw.length < 28) throw const RelayCryptoError();
      final box = SecretBox(
        raw.sublist(12, raw.length - 16),
        nonce: raw.sublist(0, 12),
        mac: Mac(raw.sublist(raw.length - 16)),
      );
      final clear = await _aes.decrypt(box, secretKey: SecretKey(key), aad: utf8.encode(aad));
      return jsonDecode(utf8.decode(clear));
    } on SecretBoxAuthenticationError {
      throw const RelayCryptoError();
    } on FormatException {
      throw const RelayCryptoError();
    }
  }
}

class RelayCryptoError implements Exception {
  const RelayCryptoError();

  @override
  String toString() => "A message that isn't ours (or was changed).";
}
