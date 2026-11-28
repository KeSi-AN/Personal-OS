import 'dart:convert';
import 'dart:io';

import 'package:donna/relay/api.dart';
import 'package:donna/relay/crypto.dart';
import 'package:donna/relay/link.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

/// Sealed by Personal OS (tests/test_relay.py writes it): the app must open it.
final vector =
    jsonDecode(File('test/fixtures/relay_vector.json').readAsStringSync()) as Map<String, dynamic>;

RelayLink linkWith(List<int> secret, {String key = 'sb_publishable_test'}) =>
    RelayLink(url: 'https://abc.supabase.co', apiKey: key, secret: secret);

void main() {
  final secret = base64.decode(vector['secret'] as String);

  test('the token and key are the same as on the PC', () async {
    expect(RelayCrypto.tokenOf(secret), vector['token']);
    final opened = await RelayCrypto.unseal(
      RelayCrypto.keyOf(secret),
      vector['aad'] as String,
      vector['body'] as String,
    );
    expect(opened, vector['plain']);
  });

  test('a sealed message opens only with its key and kind', () async {
    final key = RelayCrypto.keyOf(secret);
    final body = await RelayCrypto.seal(key, 'to_pc', {'kind': 'chat', 'text': 'hi ✓'});
    expect(await RelayCrypto.unseal(key, 'to_pc', body), {'kind': 'chat', 'text': 'hi ✓'});
    expect(() => RelayCrypto.unseal(key, 'to_phone', body), throwsA(isA<RelayCryptoError>()));
    expect(
      () => RelayCrypto.unseal(RelayCrypto.keyOf(List.filled(32, 9)), 'to_pc', body),
      throwsA(isA<RelayCryptoError>()),
    );
    expect(() => RelayCrypto.unseal(key, 'to_pc', 'bm90'), throwsA(isA<RelayCryptoError>()));
    expect(await RelayCrypto.seal(key, 'x', 1), isNot(await RelayCrypto.seal(key, 'x', 1)));
  });

  test('a pairing code is read, and anything else is refused', () {
    final code = jsonEncode({
      'v': 1,
      'url': 'https://abc.supabase.co',
      'key': 'sb_publishable_x',
      'secret': vector['secret'],
      'name': 'DESKTOP-1',
    });
    final link = RelayLink.parse(code);
    expect(link.token, vector['token']);
    expect(link.pcName, 'DESKTOP-1');
    expect(RelayLink.parse(link.toJson()), link);
    expect(() => RelayLink.parse('hello'), throwsFormatException);
    expect(() => RelayLink.parse('{"v":2}'), throwsFormatException);
    expect(
      () => RelayLink.parse(jsonEncode({'v': 1, 'url': 'http://x', 'key': 'k', 'secret': 'AA=='})),
      throwsFormatException,
    );
  });

  test('the api sends the token and sealed bodies, never the text', () async {
    final seen = <http.Request>[];
    final link = linkWith(secret);
    final client = MockClient((request) async {
      seen.add(request);
      final fn = request.url.pathSegments.last;
      if (fn == 'relay_send') return http.Response('12', 200);
      if (fn == 'relay_read') {
        final body = await RelayCrypto.seal(link.key, 'to_phone', {'text': 'Done.', 're': 12});
        return http.Response(
          jsonEncode([
            {'id': 3, 'body': body, 'created_at': '2026-11-28T10:00:00+00:00'},
            {'id': 4, 'body': 'bm90IG91cnM=', 'created_at': '2026-11-28T10:00:01+00:00'},
          ]),
          200,
        );
      }
      return http.Response('[]', 200);
    });
    final api = RelayApi(link, client: client);
    expect(await api.send({'kind': 'chat', 'text': 'secret plans'}), 12);
    final replies = await api.read('to_phone', 0);
    expect(replies.first.value, {'text': 'Done.', 're': 12});
    expect(replies.last.value, isNull); // didn't open: skipped, not a crash
    final sent = jsonDecode(seen.first.body) as Map<String, dynamic>;
    expect(sent['p_token'], vector['token']);
    expect(seen.first.body.contains('secret plans'), isFalse);
    expect(seen.first.headers['apikey'], 'sb_publishable_test');
    expect(seen.first.headers.containsKey('Authorization'), isFalse);
  });

  test('an older anon key also goes as a bearer, and refusals say so', () async {
    final client = MockClient((request) async {
      expect(request.headers['Authorization'], 'Bearer eyJ.old');
      return http.Response('{"message":"nope"}', 401);
    });
    final api = RelayApi(linkWith(secret, key: 'eyJ.old'), client: client);
    expect(api.snapshots, throwsA(isA<RelayException>()));
  });
}
