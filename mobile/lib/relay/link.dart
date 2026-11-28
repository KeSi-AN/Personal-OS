import 'dart:convert';

import 'package:donna/relay/crypto.dart';
import 'package:equatable/equatable.dart';

/// What pairing gives the app (the QR code on the PC): your Supabase project,
/// its publishable key, and the shared secret the token and key come from.
class RelayLink extends Equatable {
  const RelayLink({
    required this.url,
    required this.apiKey,
    required this.secret,
    this.pcName = '',
  });

  final String url;
  final String apiKey;
  final List<int> secret;
  final String pcName;

  String get token => RelayCrypto.tokenOf(secret);
  List<int> get key => RelayCrypto.keyOf(secret);

  /// Reads the QR code's text; throws [FormatException] if it isn't a pairing.
  static RelayLink parse(String text) {
    final Object? data;
    try {
      data = jsonDecode(text.trim());
    } on FormatException {
      throw const FormatException("That isn't a Donna pairing code.");
    }
    if (data is! Map<String, dynamic> || data['v'] != 1) {
      throw const FormatException("That isn't a Donna pairing code.");
    }
    final url = data['url'];
    final key = data['key'];
    final secret = data['secret'];
    if (url is! String || !url.startsWith('https://') || key is! String || secret is! String) {
      throw const FormatException('The pairing code is incomplete.');
    }
    final bytes = base64.decode(secret);
    if (bytes.length != 32) {
      throw const FormatException('The pairing code is incomplete.');
    }
    return RelayLink(
      url: url,
      apiKey: key,
      secret: bytes,
      pcName: data['name'] is String ? data['name'] as String : '',
    );
  }

  String toJson() => jsonEncode({
    'v': 1,
    'url': url,
    'key': apiKey,
    'secret': base64.encode(secret),
    'name': pcName,
  });

  @override
  List<Object?> get props => [url, apiKey, base64.encode(secret)];
}
