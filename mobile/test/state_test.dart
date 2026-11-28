import 'dart:convert';
import 'dart:io';

import 'package:donna/models.dart';
import 'package:donna/relay/api.dart';
import 'package:donna/relay/crypto.dart';
import 'package:donna/relay/link.dart';
import 'package:donna/relay/store.dart';
import 'package:donna/state/chat_cubit.dart';
import 'package:donna/state/relay_cubit.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

final secret = List<int>.generate(32, (i) => i);
final link = RelayLink(url: 'https://abc.supabase.co', apiKey: 'sb_publishable_t', secret: secret);
final pairing = link.toJson();

/// A Supabase with the PC's copies in it, sealed as the PC seals them.
class FakeSupabase {
  final rows = <Map<String, Object?>>[];
  final toPc = <Map<String, Object?>>[];
  final toPhone = <Map<String, Object?>>[];
  bool down = false;

  /// The PC: answers a tap ({"kind": "do", ...}) as Personal OS would; null:
  /// the PC is off.
  Future<Map<String, Object?>> Function(Map<String, dynamic> tap)? pc;

  Future<void> put(String kind, Object value, {DateTime? at}) async => rows.add({
    'kind': kind,
    'body': await RelayCrypto.seal(link.key, kind, value),
    'updated_at': (at ?? DateTime.now()).toUtc().toIso8601String(),
  });

  Future<void> reply(Map<String, Object?> value) async => toPhone.add({
    'id': toPhone.length + 100,
    'body': await RelayCrypto.seal(link.key, 'to_phone', value),
    'created_at': DateTime.now().toUtc().toIso8601String(),
  });

  http.Client get client => MockClient((request) async {
    if (down) throw const SocketException('offline');
    final a = jsonDecode(request.body) as Map<String, dynamic>;
    switch (request.url.pathSegments.last) {
      case 'relay_get':
        return http.Response(jsonEncode(rows), 200);
      case 'relay_send':
        toPc.add({
          'id': toPc.length + 1,
          'body': a['p_body'],
          'created_at': DateTime.now().toUtc().toIso8601String(),
        });
        final id = toPc.length;
        final sent = await RelayCrypto.unseal(link.key, 'to_pc', a['p_body'] as String);
        if (pc != null && sent is Map<String, dynamic> && sent['kind'] == 'do') {
          final answer = await pc!(sent);
          toPhone.add({
            'id': 1000 + id,
            'body': await RelayCrypto.seal(link.key, 'to_phone', {
              're': id,
              'control': sent['action'],
              ...answer,
            }),
            'created_at': DateTime.now().toUtc().toIso8601String(),
          });
        }
        return http.Response('$id', 200);
      case 'relay_read':
        final list = a['p_direction'] == 'to_pc' ? toPc : toPhone;
        return http.Response(
          jsonEncode([
            for (final m in list)
              if ((m['id']! as int) > (a['p_after'] as int)) m,
          ]),
          200,
        );
    }
    return http.Response('{}', 404);
  });
}

class MemoryStorage extends Fake implements FlutterSecureStorage {
  final data = <String, String>{};

  @override
  Future<String?> read({
    required String key,
    Object? aOptions,
    Object? iOptions,
    Object? lOptions,
    Object? mOptions,
    Object? wOptions,
    Object? webOptions,
  }) async => data[key];

  @override
  Future<void> write({
    required String key,
    required String? value,
    Object? aOptions,
    Object? iOptions,
    Object? lOptions,
    Object? mOptions,
    Object? wOptions,
    Object? webOptions,
  }) async {
    if (value != null) data[key] = value;
  }

  @override
  Future<void> delete({
    required String key,
    Object? aOptions,
    Object? iOptions,
    Object? lOptions,
    Object? mOptions,
    Object? wOptions,
    Object? webOptions,
  }) async {
    data.remove(key);
  }
}

void main() {
  late Directory dir;
  late FakeSupabase server;
  late RelayStore store;

  setUp(() async {
    dir = await Directory.systemTemp.createTemp('donna');
    server = FakeSupabase();
    store = RelayStore(secure: MemoryStorage(), dir: () async => dir);
  });

  tearDown(() => dir.delete(recursive: true));

  RelayCubit cubit() => RelayCubit(store, api: (l) => RelayApi(l, client: server.client));

  test('unpaired until a pairing code is scanned, then the copies show', () async {
    await server.put('status', {
      'at': DateTime.now().toUtc().toIso8601String(),
      'pc': 'DESK',
      'mode': 'work',
    });
    await server.put('digest', {
      'title': 'Good morning',
      'lines': ['Yesterday: shop-app.'],
      'last24': 'Most of it on shop-app.',
      'active_min': 300,
      'by_category': {'building': 200, 'chill': 40},
      'by_project': [
        {'id': 'shop-app', 'name': 'shop_app', 'min': 180},
      ],
    });
    await server.put('projects', [
      {
        'id': 'shop-app',
        'name': 'shop_app',
        'about': 'Billing.',
        'github': 'https://github.com/kesi-an/billin',
        'last_at': DateTime.now().toUtc().toIso8601String(),
        'next': ['Labels'],
        'week_min': 400,
      },
    ]);
    await server.put('plans', {
      'reminders': [
        {'text': 'call mum', 'due': '2026-11-28T12:30:00+00:00'},
      ],
      'todos': [],
    });
    final c = cubit();
    await c.start();
    expect(c.state.phase, Phase.unpaired);
    expect(await c.pair('not a code'), "That isn't a Donna pairing code.");
    expect(await c.pair(pairing), isNull);
    expect(c.state.phase, Phase.ready);
    expect(c.state.status!.onlineAt(DateTime.now()), isTrue);
    expect(c.state.digest!.byCategory.first.name, 'building');
    expect(c.state.projects.single.next, ['Labels']);
    expect(c.state.plans!.reminders.single.text, 'call mum');
  });

  test('with no internet the saved copies show, marked as saved', () async {
    await server.put('status', {'at': '2026-11-27T20:00:00Z', 'pc': 'DESK', 'mode': 'chill'});
    final first = cubit();
    await first.start();
    await first.pair(pairing);
    server.down = true;
    final later = cubit();
    await later.start();
    expect(later.state.phase, Phase.ready);
    expect(later.state.offline, isTrue);
    expect(later.state.status!.pc, 'DESK');
    expect(later.state.status!.onlineAt(DateTime.now()), isFalse); // last seen yesterday
  });

  test('a pairing that the PC replaced shows nothing rather than failing', () async {
    final other = RelayLink(url: link.url, apiKey: link.apiKey, secret: List.filled(32, 7));
    server.rows.add({
      'kind': 'digest',
      'body': await RelayCrypto.seal(other.key, 'digest', {'title': 'x'}),
      'updated_at': DateTime.now().toUtc().toIso8601String(),
    });
    final c = cubit();
    await c.start();
    await c.pair(pairing);
    expect(c.state.digest, isNull);
  });

  test('chat: what you sent and her replies, merged; refreshes hidden', () async {
    final api = RelayApi(link, client: server.client);
    final chat = ChatCubit(api);
    await chat.send("what's next on shop-app");
    expect(chat.state.items.single.mine, isTrue);
    expect(chat.state.waiting, isTrue);
    await api.send({'kind': 'refresh'});
    await server.reply({
      're': 1,
      'text': 'Next on shop-app: labels.',
      'details': 'shop_app\nNext: labels',
    });
    await server.reply({'re': 2, 'text': 'Up to date.', 'silent': true});
    await chat.poll();
    expect(
      [for (final i in chat.state.items) i.text],
      ["what's next on shop-app", 'Next on shop-app: labels.'],
    );
    expect(chat.state.waiting, isFalse);
    expect(chat.state.items.last.details, contains('Next: labels'));
    await chat.close();
  });

  test('a tap runs on the PC and the new state shows', () async {
    RelayCubit.replyPoll = const Duration(milliseconds: 5);
    await server.put('status', {'at': DateTime.now().toUtc().toIso8601String(), 'mode': 'work'});
    server.pc = (tap) async {
      expect(tap['action'], 'set_mode');
      server.rows.clear();
      await server.put('status', {
        'at': DateTime.now().toUtc().toIso8601String(),
        'mode': tap['args']['mode'],
        'break_until': DateTime.now().add(const Duration(minutes: 15)).toUtc().toIso8601String(),
        'music': {'title': 'bad luck', 'artist': 'x', 'playing': true},
        'volume': 30,
        'battery': {'percent': 81, 'charging': true},
      });
      return {'ok': true, 'text': 'Gaming mode.'};
    };
    final c = cubit();
    await c.start();
    await c.pair(pairing);
    expect(await c.act('set_mode', {'mode': 'gaming'}), 'Gaming mode.');
    final st = c.state.status!;
    expect(st.mode, 'gaming');
    expect(st.onBreakAt(DateTime.now()), isTrue);
    expect(st.music!.title, 'bad luck');
    expect((st.volume, st.battery, st.charging), (30, 81, true));
    expect(c.state.busy, isEmpty);
    // the tap and its answer stay out of the chat
    final chat = ChatCubit(c.api!);
    await chat.poll();
    expect(chat.state.items, isEmpty);
    await chat.close();
  });

  test("a tap the PC doesn't answer says so", () async {
    RelayCubit.replyPoll = const Duration(milliseconds: 1);
    RelayCubit.replyWaits = 3;
    final c = cubit();
    await c.start();
    await c.pair(pairing);
    expect(await c.act('lock_screen'), "Your PC hasn't answered: is it on?");
    expect(c.state.busy, isEmpty);
    RelayCubit.replyWaits = 25;
  });

  test('formatting', () {
    expect(minutes(45), '45 m');
    expect(minutes(125), '2 h 05 m');
    final now = DateTime(2026, 11, 28, 12);
    expect(ago(now.subtract(const Duration(minutes: 5)), now), '5 min ago');
    expect(ago(now.subtract(const Duration(days: 1, hours: 1)), now), 'yesterday');
  });
}
