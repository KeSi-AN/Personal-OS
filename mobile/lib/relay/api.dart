import 'dart:async';
import 'dart:convert';

import 'package:donna/relay/crypto.dart';
import 'package:donna/relay/link.dart';
import 'package:http/http.dart' as http;

/// A copy the PC keeps in Supabase ("status", "digest", "projects", "plans"),
/// still sealed: it's opened when shown, and cached as it came.
class SealedRow {
  const SealedRow(this.kind, this.body, this.updatedAt);

  factory SealedRow.fromJson(Map<String, dynamic> j) => SealedRow(
    j['kind'] as String,
    j['body'] as String,
    DateTime.parse(j['updated_at'] as String),
  );

  final String kind;
  final String body;
  final DateTime updatedAt;

  Map<String, dynamic> toJson() => {
    'kind': kind,
    'body': body,
    'updated_at': updatedAt.toIso8601String(),
  };
}

class RelayMessage {
  const RelayMessage(this.id, this.value, this.createdAt);

  final int id;
  final Map<String, dynamic>? value; // null: it didn't open
  final DateTime createdAt;
}

class RelayException implements Exception {
  const RelayException(this.message);

  final String message;

  @override
  String toString() => message;
}

/// Your Supabase project's relay functions (relay.sql), as the app uses them.
class RelayApi {
  RelayApi(this.link, {http.Client? client}) : _client = client ?? http.Client();

  final RelayLink link;
  final http.Client _client;

  Future<Object?> _rpc(String fn, Map<String, Object?> args) async {
    final headers = {'apikey': link.apiKey, 'Content-Type': 'application/json'};
    if (!link.apiKey.startsWith('sb_')) {
      headers['Authorization'] = 'Bearer ${link.apiKey}';
    }
    final http.Response r;
    try {
      r = await _client
          .post(
            Uri.parse('${link.url}/rest/v1/rpc/$fn'),
            headers: headers,
            body: jsonEncode({'p_token': link.token, ...args}),
          )
          .timeout(const Duration(seconds: 20));
    } on TimeoutException {
      throw const RelayException("Supabase didn't answer in time.");
    } on Exception {
      throw const RelayException("Can't reach Supabase: are you online?");
    }
    if (r.statusCode >= 400) {
      throw RelayException('Supabase refused (${r.statusCode}).');
    }
    return r.body.isEmpty ? null : jsonDecode(r.body);
  }

  Future<List<SealedRow>> snapshots() async {
    final rows = await _rpc('relay_get', {}) as List<dynamic>? ?? [];
    return [for (final r in rows) SealedRow.fromJson(r as Map<String, dynamic>)];
  }

  Future<Object?> open(SealedRow row) => RelayCrypto.unseal(link.key, row.kind, row.body);

  Future<int> send(Map<String, Object?> message) async {
    final body = await RelayCrypto.seal(link.key, 'to_pc', message);
    final id = await _rpc('relay_send', {'p_direction': 'to_pc', 'p_body': body});
    return (id as num).toInt();
  }

  /// Messages one way ("to_pc": what you sent, "to_phone": Donna's replies).
  Future<List<RelayMessage>> read(String direction, int after) async {
    final rows =
        await _rpc('relay_read', {'p_direction': direction, 'p_after': after}) as List<dynamic>? ??
        [];
    final out = <RelayMessage>[];
    for (final r in rows.cast<Map<String, dynamic>>()) {
      Map<String, dynamic>? value;
      try {
        final v = await RelayCrypto.unseal(link.key, direction, r['body'] as String);
        value = v is Map<String, dynamic> ? v : null;
      } on RelayCryptoError {
        value = null;
      }
      out.add(
        RelayMessage((r['id'] as num).toInt(), value, DateTime.parse(r['created_at'] as String)),
      );
    }
    return out;
  }
}
