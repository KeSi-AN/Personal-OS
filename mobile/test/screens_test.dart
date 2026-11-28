import 'dart:io';

import 'package:donna/app.dart';
import 'package:donna/relay/api.dart';
import 'package:donna/relay/store.dart';
import 'package:donna/state/relay_cubit.dart';
import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import 'state_test.dart' show FakeSupabase, MemoryStorage, pairing;

Finder tab(String label) =>
    find.descendant(of: find.byType(NavigationBar), matching: find.text(label));

void main() {
  testWidgets('every screen renders with the PC on, and chat sends', (tester) async {
    final dir = Directory.systemTemp.createTempSync('donna');
    final server = FakeSupabase();
    await tester.runAsync(() async {
      final now = DateTime.now().toUtc().toIso8601String();
      await server.put('status', {'at': now, 'pc': 'DESK', 'mode': 'work'});
      await server.put('digest', {
        'title': 'Good evening',
        'lines': ['Yesterday: shop-app and Personal OS.', 'Still open: labels.'],
        'last24': 'Most of your project time went to shop_app (3 h).',
        'active_min': 420,
        'by_category': {'building': 260, 'research': 60, 'chill': 90},
        'by_project': [
          {'id': 'shop-app', 'name': 'shop_app', 'min': 180},
        ],
      });
      await server.put('projects', [
        {
          'id': 'shop-app',
          'name': 'shop_app',
          'about': 'Offline-first billing and inventory for small Indian shops. ' * 3,
          'github': 'https://github.com/kesi-an/billin',
          'last_at': now,
          'last_what': 'Sizes on the stock screen',
          'in_progress': ['Cloud sync'],
          'next': ['Barcode labels for every size'],
          'todos': ['test printers'],
          'week_min': 400,
        },
      ]);
      await server.put('plans', {
        'reminders': [
          {'text': 'call mum', 'due': now},
        ],
        'todos': [
          {'title': 'test printers', 'project': 'shop_app'},
        ],
      });
    });
    final store = RelayStore(secure: MemoryStorage(), dir: () async => dir);
    final relay = RelayCubit(store, api: (l) => RelayApi(l, client: server.client));
    await tester.runAsync(() async {
      await relay.start();
      await relay.pair(pairing);
    });
    await tester.pumpWidget(BlocProvider.value(value: relay, child: const DonnaApp()));
    await tester.pump();
    expect(find.text('Get ready for work'), findsOneWidget);
    expect(find.textContaining('work mode'), findsWidgets);
    expect(find.text('Take a break'), findsOneWidget);
    server.pc = (tap) async => {'ok': true, 'text': 'Gaming mode.'};
    RelayCubit.replyPoll = const Duration(milliseconds: 5);
    await tester.runAsync(() async {
      await tester.tap(find.text('Gaming')); // the PC's round trip runs on real time
      await Future<void>.delayed(const Duration(milliseconds: 500));
    });
    await tester.pump();
    expect(find.text('Gaming mode.'), findsOneWidget); // the PC's answer, at the bottom
    await tester.scrollUntilVisible(find.text('Good evening'), 300);
    expect(find.text('Good evening'), findsOneWidget);
    await tester.scrollUntilVisible(find.text('Coming up'), 300);

    await tester.tap(tab('Projects'));
    await tester.pump();
    await tester.tap(find.text('shop_app').first);
    await tester.pumpAndSettle();
    expect(find.text('github.com/kesi-an/billin'), findsOneWidget);
    expect(find.text('Barcode labels for every size'), findsOneWidget);
    await tester.pageBack();
    await tester.pumpAndSettle();

    await tester.tap(tab('Donna'));
    await tester.pump();
    await tester.enterText(find.byType(TextField), 'what is shop-app');
    await tester.runAsync(() async {
      await tester.testTextInput.receiveAction(TextInputAction.send);
      await Future<void>.delayed(const Duration(milliseconds: 200));
    });
    await tester.pump();
    expect(find.text('what is shop-app'), findsOneWidget);
    expect(server.toPc, hasLength(2)); // the tap, then the chat
    await tester.pumpWidget(const SizedBox()); // stop the timers
    dir.deleteSync(recursive: true);
  });
}
