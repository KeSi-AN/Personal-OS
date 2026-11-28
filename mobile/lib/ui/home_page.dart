import 'dart:async';

import 'package:donna/state/chat_cubit.dart';
import 'package:donna/state/relay_cubit.dart';
import 'package:donna/ui/chat_page.dart';
import 'package:donna/ui/projects_page.dart';
import 'package:donna/ui/today_page.dart';
import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:material_ui/material_ui.dart';

/// Today on the left, Donna in the middle, Projects on the right.
const chatTab = 1;

class HomePage extends StatefulWidget {
  const HomePage({super.key});

  @override
  State<HomePage> createState() => _HomePageState();
}

class _HomePageState extends State<HomePage> with WidgetsBindingObserver {
  int _tab = 0;
  Timer? _timer;
  late final ChatCubit _chat;

  @override
  void initState() {
    super.initState();
    _chat = ChatCubit(context.read<RelayCubit>().api!);
    WidgetsBinding.instance.addObserver(this);
    _timer = Timer.periodic(const Duration(minutes: 1), (_) => _refresh());
  }

  void _refresh() => context.read<RelayCubit>().refresh();

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      _refresh();
      if (_tab == chatTab) _chat.open();
    } else if (state == AppLifecycleState.paused) {
      _chat.pause();
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _timer?.cancel();
    _chat.close();
    super.dispose();
  }

  void _select(int i) {
    setState(() => _tab = i);
    if (i == chatTab) {
      _chat.open();
    } else {
      _chat.pause();
    }
  }

  Future<void> _unpair() async {
    final yes = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Unpair this phone?'),
        content: const Text(
          'The app forgets the key and its saved copies. Pair again by scanning the '
          'code on the PC.',
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(context, true), child: const Text('Unpair')),
        ],
      ),
    );
    if (yes == true && mounted) await context.read<RelayCubit>().unpair();
  }

  @override
  Widget build(BuildContext context) {
    const titles = ['Today', 'Donna', 'Projects'];
    return BlocProvider.value(
      value: _chat,
      child: Scaffold(
        appBar: AppBar(
          title: Text(titles[_tab]),
          actions: [
            PopupMenuButton<String>(
              onSelected: (v) => v == 'unpair' ? _unpair() : null,
              itemBuilder: (_) => const [
                PopupMenuItem(value: 'unpair', child: Text('Unpair this phone')),
              ],
            ),
          ],
        ),
        body: IndexedStack(
          index: _tab,
          children: [
            TodayPage(onChat: () => _select(chatTab)),
            const ChatPage(),
            const ProjectsPage(),
          ],
        ),
        bottomNavigationBar: NavigationBar(
          selectedIndex: _tab,
          onDestinationSelected: _select,
          destinations: const [
            NavigationDestination(
              icon: Icon(Icons.today_outlined),
              selectedIcon: Icon(Icons.today),
              label: 'Today',
            ),
            NavigationDestination(
              icon: Icon(Icons.auto_awesome_outlined),
              selectedIcon: Icon(Icons.auto_awesome),
              label: 'Donna',
            ),
            NavigationDestination(
              icon: Icon(Icons.folder_outlined),
              selectedIcon: Icon(Icons.folder),
              label: 'Projects',
            ),
          ],
        ),
      ),
    );
  }
}
