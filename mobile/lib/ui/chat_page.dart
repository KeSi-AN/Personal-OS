import 'package:donna/state/chat_cubit.dart';
import 'package:donna/state/relay_cubit.dart';
import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:intl/intl.dart';
import 'package:material_ui/material_ui.dart';

/// Talking to Donna on your PC: anything you'd type on the dashboard. Her
/// replies come back in a few seconds while the PC is on.
class ChatPage extends StatefulWidget {
  const ChatPage({super.key});

  @override
  State<ChatPage> createState() => _ChatPageState();
}

class _ChatPageState extends State<ChatPage> {
  final _text = TextEditingController();
  final _scroll = ScrollController();

  @override
  void dispose() {
    _text.dispose();
    _scroll.dispose();
    super.dispose();
  }

  void _send() {
    final t = _text.text.trim();
    if (t.isEmpty) return;
    context.read<ChatCubit>().send(t);
    _text.clear();
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final online = context.select<RelayCubit, bool>(
      (c) => c.state.status?.onlineAt(DateTime.now()) ?? false,
    );
    return Column(
      children: [
        if (!online)
          MaterialBanner(
            content: const Text(
              "Your PC is off or asleep, so Donna can't answer now. Messages sent now "
              "wouldn't be acted on later.",
            ),
            actions: [
              TextButton(
                onPressed: context.read<RelayCubit>().refresh,
                child: const Text('Check again'),
              ),
            ],
          ),
        Expanded(
          child: BlocConsumer<ChatCubit, ChatState>(
            listener: (context, s) {
              WidgetsBinding.instance.addPostFrameCallback((_) {
                if (_scroll.hasClients) {
                  _scroll.animateTo(
                    _scroll.position.maxScrollExtent,
                    duration: const Duration(milliseconds: 200),
                    curve: Curves.easeOut,
                  );
                }
              });
            },
            builder: (context, s) {
              if (s.items.isEmpty) {
                return const Center(
                  child: Padding(
                    padding: EdgeInsets.all(24),
                    child: Text(
                      "Ask anything you'd ask at the desk: “what's next on shop-app”, "
                      '“catch me up on chordus”, “pause music”, “remind me at 6 to call mum”.',
                      textAlign: TextAlign.center,
                    ),
                  ),
                );
              }
              return ListView.builder(
                controller: _scroll,
                padding: const EdgeInsets.all(12),
                itemCount: s.items.length + (s.waiting ? 1 : 0),
                itemBuilder: (context, i) {
                  if (i == s.items.length) {
                    return const Padding(
                      padding: EdgeInsets.all(8),
                      child: Text('Donna is thinking…', textAlign: TextAlign.start),
                    );
                  }
                  return _Bubble(item: s.items[i]);
                },
              );
            },
          ),
        ),
        BlocBuilder<ChatCubit, ChatState>(
          buildWhen: (a, b) => a.error != b.error || a.sending != b.sending,
          builder: (context, s) => s.error == null
              ? const SizedBox.shrink()
              : Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 12),
                  child: Text(s.error!, style: TextStyle(color: theme.colorScheme.error)),
                ),
        ),
        SafeArea(
          top: false,
          child: Padding(
            padding: const EdgeInsets.fromLTRB(12, 8, 12, 12),
            child: Row(
              children: [
                Expanded(
                  child: TextField(
                    controller: _text,
                    enabled: online,
                    minLines: 1,
                    maxLines: 4,
                    textInputAction: TextInputAction.send,
                    onSubmitted: (_) => _send(),
                    decoration: InputDecoration(
                      hintText: online ? 'Message Donna' : 'Your PC is off',
                      isDense: true,
                    ),
                  ),
                ),
                const SizedBox(width: 8),
                IconButton.filled(onPressed: online ? _send : null, icon: const Icon(Icons.send)),
              ],
            ),
          ),
        ),
      ],
    );
  }
}

class _Bubble extends StatefulWidget {
  const _Bubble({required this.item});

  final ChatItem item;

  @override
  State<_Bubble> createState() => _BubbleState();
}

class _BubbleState extends State<_Bubble> {
  bool _more = false;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final i = widget.item;
    final scheme = theme.colorScheme;
    final bg = i.mine ? scheme.primaryContainer : scheme.surfaceContainerHighest;
    final fg = i.mine ? scheme.onPrimaryContainer : scheme.onSurface;
    return Align(
      alignment: i.mine ? Alignment.centerRight : Alignment.centerLeft,
      child: ConstrainedBox(
        constraints: BoxConstraints(maxWidth: MediaQuery.sizeOf(context).width * 0.82),
        child: Container(
          margin: const EdgeInsets.symmetric(vertical: 4),
          padding: const EdgeInsets.all(12),
          decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(14)),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              SelectableText(i.text, style: TextStyle(color: fg)),
              if (i.details.isNotEmpty && i.details != i.text) ...[
                if (_more)
                  Padding(
                    padding: const EdgeInsets.only(top: 8),
                    child: SelectableText(i.details, style: TextStyle(color: fg, fontSize: 13)),
                  ),
                TextButton(
                  style: TextButton.styleFrom(
                    padding: EdgeInsets.zero,
                    minimumSize: const Size(0, 32),
                  ),
                  onPressed: () => setState(() => _more = !_more),
                  child: Text(_more ? 'Less' : 'More'),
                ),
              ],
              Text(
                DateFormat('HH:mm').format(i.at),
                style: theme.textTheme.labelSmall?.copyWith(color: fg.withValues(alpha: 0.7)),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
