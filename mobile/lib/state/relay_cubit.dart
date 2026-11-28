import 'dart:async';

import 'package:donna/models.dart';
import 'package:donna/relay/api.dart';
import 'package:donna/relay/crypto.dart';
import 'package:donna/relay/link.dart';
import 'package:donna/relay/store.dart';
import 'package:equatable/equatable.dart';
import 'package:flutter_bloc/flutter_bloc.dart';

enum Phase { starting, unpaired, ready }

class RelayState extends Equatable {
  const RelayState({
    this.phase = Phase.starting,
    this.link,
    this.status,
    this.digest,
    this.projects = const [],
    this.plans,
    this.updated = const {},
    this.loading = false,
    this.offline = false,
    this.error,
    this.busy = const {},
  });

  final Phase phase;
  final RelayLink? link;
  final PcStatus? status;
  final Digest? digest;
  final List<ProjectCard> projects;
  final Plans? plans;
  final Map<String, DateTime> updated; // when the PC last sent each copy
  final bool loading;
  final bool offline; // showing what was saved: Supabase couldn't be reached
  final String? error;
  final Set<String> busy; // taps waiting for the PC

  RelayState copyWith({
    Phase? phase,
    RelayLink? link,
    PcStatus? status,
    Digest? digest,
    List<ProjectCard>? projects,
    Plans? plans,
    Map<String, DateTime>? updated,
    bool? loading,
    bool? offline,
    String? error,
    bool clearError = false,
    Set<String>? busy,
  }) => RelayState(
    phase: phase ?? this.phase,
    link: link ?? this.link,
    status: status ?? this.status,
    digest: digest ?? this.digest,
    projects: projects ?? this.projects,
    plans: plans ?? this.plans,
    updated: updated ?? this.updated,
    loading: loading ?? this.loading,
    offline: offline ?? this.offline,
    error: clearError ? null : (error ?? this.error),
    busy: busy ?? this.busy,
  );

  @override
  List<Object?> get props => [
    phase,
    link,
    status?.at,
    digest?.at,
    projects.length,
    updated,
    loading,
    offline,
    error,
    busy,
  ];
}

/// The pairing and the PC's copies: shown from the phone's cache at once, then
/// fetched fresh from Supabase.
class RelayCubit extends Cubit<RelayState> {
  RelayCubit(this.store, {RelayApi Function(RelayLink)? api})
    : _api = api ?? RelayApi.new,
      super(const RelayState());

  final RelayStore store;
  final RelayApi Function(RelayLink) _api;
  RelayApi? api;

  Future<void> start() async {
    final link = await store.loadLink();
    if (link == null) {
      emit(const RelayState(phase: Phase.unpaired));
      return;
    }
    api = _api(link);
    await _show(await store.loadCache(), link: link, offline: false);
    await refresh();
  }

  /// Pairs with the QR code's text; returns an error to show, or null.
  Future<String?> pair(String text) async {
    final RelayLink link;
    try {
      link = RelayLink.parse(text);
    } on FormatException catch (e) {
      return e.message;
    }
    final candidate = _api(link);
    try {
      await candidate.snapshots();
    } on RelayException catch (e) {
      return e.message;
    }
    await store.saveLink(link);
    api = candidate;
    emit(RelayState(phase: Phase.ready, link: link));
    await refresh();
    return null;
  }

  Future<void> unpair() async {
    await store.forget();
    api = null;
    emit(const RelayState(phase: Phase.unpaired));
  }

  Future<void> refresh() async {
    final a = api;
    if (a == null) return;
    emit(state.copyWith(loading: true, clearError: true));
    try {
      final rows = await a.snapshots();
      await store.saveCache(rows);
      await _show(rows, link: a.link, offline: false);
    } on RelayException catch (e) {
      emit(state.copyWith(loading: false, offline: true, error: e.message));
    }
  }

  /// A tap: asks the PC to do `action` (personal_os/integrations/remote.py)
  /// and waits for its answer; returns what to show. The PC answers within a
  /// few seconds while it's on.
  Future<String> act(String action, [Map<String, Object?> args = const {}]) async {
    final a = api;
    if (a == null) return 'Not paired.';
    emit(state.copyWith(busy: {...state.busy, action}));
    try {
      final id = await a.send({
        'kind': 'do',
        'action': action,
        'args': args,
        'at': DateTime.now().toUtc().toIso8601String(),
      });
      for (var i = 0; i < replyWaits; i++) {
        await Future<void>.delayed(replyPoll);
        for (final r in await a.read('to_phone', id)) {
          if ((r.value?['re'] as num?)?.toInt() == id) {
            await refresh();
            return '${r.value!['text'] ?? 'Done.'}';
          }
        }
      }
      return "Your PC hasn't answered: is it on?";
    } on RelayException catch (e) {
      return e.message;
    } finally {
      if (!isClosed) emit(state.copyWith(busy: {...state.busy}..remove(action)));
    }
  }

  /// How long a tap waits for the PC: 25 checks a second apart.
  static int replyWaits = 25;
  static Duration replyPoll = const Duration(seconds: 1);

  /// Asks the PC for fresh copies (if it's on), then fetches them.
  Future<void> askPc() async {
    final a = api;
    if (a == null) return;
    try {
      await a.send({'kind': 'refresh', 'at': DateTime.now().toUtc().toIso8601String()});
      await Future<void>.delayed(const Duration(seconds: 8));
    } on RelayException catch (e) {
      emit(state.copyWith(error: e.message));
    }
    await refresh();
  }

  Future<void> _show(List<SealedRow> rows, {required RelayLink link, required bool offline}) async {
    var s = state.copyWith(phase: Phase.ready, link: link, loading: false, offline: offline);
    final updated = <String, DateTime>{};
    for (final row in rows) {
      final Object? value;
      try {
        value = await RelayCrypto.unseal(link.key, row.kind, row.body);
      } on RelayCryptoError {
        continue; // from an older pairing: it can't be read, and is replaced soon
      }
      updated[row.kind] = row.updatedAt.toLocal();
      if (value is Map<String, dynamic>) {
        s = switch (row.kind) {
          'status' => s.copyWith(status: PcStatus.fromJson(value)),
          'digest' => s.copyWith(digest: Digest.fromJson(value)),
          'plans' => s.copyWith(plans: Plans.fromJson(value)),
          _ => s,
        };
      } else if (value is List && row.kind == 'projects') {
        s = s.copyWith(
          projects: [
            for (final p in value.whereType<Map<String, dynamic>>()) ProjectCard.fromJson(p),
          ],
        );
      }
    }
    emit(s.copyWith(updated: updated));
  }
}
