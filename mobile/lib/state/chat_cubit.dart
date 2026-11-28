import 'dart:async';

import 'package:donna/relay/api.dart';
import 'package:equatable/equatable.dart';
import 'package:flutter_bloc/flutter_bloc.dart';

class ChatItem extends Equatable {
  const ChatItem({
    required this.id,
    required this.mine,
    required this.text,
    required this.at,
    this.details = '',
    this.replyTo = 0,
    this.late = false,
    this.waiting = false,
  });

  final int id;
  final bool mine;
  final String text;
  final String details;
  final DateTime at;
  final int replyTo;
  final bool late;
  final bool waiting; // sent, no reply yet

  @override
  List<Object?> get props => [id, mine, text, waiting];
}

class ChatState extends Equatable {
  const ChatState({this.items = const [], this.sending = false, this.error});

  final List<ChatItem> items;
  final bool sending;
  final String? error;

  bool get waiting => items.any((i) => i.waiting);

  @override
  List<Object?> get props => [items, sending, error];
}

/// The conversation with Donna: what you sent (to_pc) and her replies
/// (to_phone), both kept 3 days in Supabase, merged by time. Checked every
/// few seconds while the chat is open.
class ChatCubit extends Cubit<ChatState> {
  ChatCubit(this.api) : super(const ChatState());

  final RelayApi api;
  Timer? _timer;
  final List<RelayMessage> _sent = [];
  final List<RelayMessage> _replies = [];

  void open() {
    unawaited(poll());
    _timer ??= Timer.periodic(const Duration(seconds: 3), (_) => poll());
  }

  void pause() {
    _timer?.cancel();
    _timer = null;
  }

  @override
  Future<void> close() {
    pause();
    return super.close();
  }

  Future<void> poll() async {
    try {
      final after1 = _sent.isEmpty ? 0 : _sent.last.id;
      final after2 = _replies.isEmpty ? 0 : _replies.last.id;
      final sent = await api.read('to_pc', after1);
      final replies = await api.read('to_phone', after2);
      if (sent.isEmpty && replies.isEmpty && state.error == null) return;
      _sent.addAll(sent);
      _replies.addAll(replies);
      if (!isClosed) emit(ChatState(items: _merge(), sending: state.sending));
    } on RelayException catch (e) {
      if (!isClosed) emit(ChatState(items: state.items, error: e.message));
    }
  }

  List<ChatItem> _merge() {
    final answered = {for (final r in _replies) (r.value?['re'] as num?)?.toInt() ?? 0};
    final items =
        <ChatItem>[
          for (final m in _sent)
            if (m.value != null && m.value!['kind'] != 'refresh' && m.value!['kind'] != 'do')
              ChatItem(
                id: m.id,
                mine: true,
                text: m.value!['kind'] == 'ready'
                    ? 'Get ready for work'
                    : '${m.value!['text'] ?? ''}',
                at: m.createdAt.toLocal(),
                waiting:
                    !answered.contains(m.id) &&
                    DateTime.now().difference(m.createdAt) < const Duration(minutes: 10),
              ),
          for (final r in _replies)
            if (r.value != null && r.value!['silent'] != true && r.value!['control'] == null)
              ChatItem(
                id: r.id,
                mine: false,
                text: '${r.value!['text'] ?? ''}',
                details: '${r.value!['details'] ?? ''}',
                replyTo: (r.value!['re'] as num?)?.toInt() ?? 0,
                late: r.value!['late'] == true,
                at: r.createdAt.toLocal(),
              ),
        ]..sort((a, b) {
          final t = a.at.compareTo(b.at);
          return t != 0 ? t : (a.mine ? -1 : 1);
        });
    return items;
  }

  Future<void> send(String text) => _send({'kind': 'chat', 'text': text.trim()});

  Future<void> ready() => _send({'kind': 'ready'});

  Future<void> _send(Map<String, Object?> message) async {
    if (message['kind'] == 'chat' && (message['text'] as String).isEmpty) return;
    emit(ChatState(items: state.items, sending: true));
    try {
      await api.send({...message, 'at': DateTime.now().toUtc().toIso8601String()});
      emit(ChatState(items: state.items));
      await poll();
    } on RelayException catch (e) {
      emit(ChatState(items: state.items, error: e.message));
    }
  }
}
