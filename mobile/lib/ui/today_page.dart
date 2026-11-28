import 'package:donna/models.dart';
import 'package:donna/state/chat_cubit.dart';
import 'package:donna/state/relay_cubit.dart';
import 'package:donna/ui/controls.dart';
import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:intl/intl.dart';
import 'package:material_ui/material_ui.dart';

/// Your PC, your day and what's coming: from the PC's latest copies, so it
/// reads the same with the PC off (the times say how old they are).
class TodayPage extends StatelessWidget {
  const TodayPage({required this.onChat, super.key});

  final VoidCallback onChat;

  @override
  Widget build(BuildContext context) {
    return BlocBuilder<RelayCubit, RelayState>(
      builder: (context, s) {
        final now = DateTime.now();
        final online = s.status?.onlineAt(now) ?? false;
        return RefreshIndicator(
          onRefresh: context.read<RelayCubit>().refresh,
          child: ListView(
            padding: const EdgeInsets.all(16),
            children: [
              _PcCard(state: s, online: online, now: now, onChat: onChat),
              if (online) ...[const SizedBox(height: 12), const ControlsCard()],
              if (s.digest != null) ...[
                const SizedBox(height: 12),
                _DigestCard(digest: s.digest!, updated: s.updated['digest'], now: now),
              ],
              if (s.plans != null) ...[
                const SizedBox(height: 12),
                _PlansCard(plans: s.plans!, online: online),
              ],
              if (s.digest == null && !s.loading)
                const Padding(
                  padding: EdgeInsets.all(24),
                  child: Text(
                    'Nothing from your PC yet. Personal OS sends its first copies within a '
                    'minute of running with the relay on.',
                    textAlign: TextAlign.center,
                  ),
                ),
            ],
          ),
        );
      },
    );
  }
}

class _PcCard extends StatelessWidget {
  const _PcCard({
    required this.state,
    required this.online,
    required this.now,
    required this.onChat,
  });

  final RelayState state;
  final bool online;
  final DateTime now;
  final VoidCallback onChat;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final st = state.status;
    final name = st?.pc.isNotEmpty == true ? st!.pc : (state.link?.pcName ?? 'Your PC');
    final seen = st?.at;
    final line = online
        ? 'On · ${st!.mode.isEmpty ? '' : '${st.mode} mode'}'
        : seen == null
        ? 'Not heard from yet'
        : 'Off or asleep · last seen ${ago(seen, now)}';
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Icon(Icons.circle, size: 12, color: online ? Colors.green : theme.disabledColor),
                const SizedBox(width: 8),
                Expanded(child: Text(name, style: theme.textTheme.titleMedium)),
                if (state.loading)
                  const SizedBox(
                    width: 16,
                    height: 16,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  ),
              ],
            ),
            const SizedBox(height: 4),
            Text(line, style: theme.textTheme.bodyMedium),
            if (online && st?.battery != null)
              Text(
                'Battery ${st!.battery}%${st.charging ? ', charging' : ''}',
                style: theme.textTheme.bodySmall,
              ),
            if (state.offline)
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Text(
                  "Showing what was saved on this phone: ${state.error ?? "Supabase can't be reached"}",
                  style: TextStyle(color: theme.colorScheme.error),
                ),
              ),
            const SizedBox(height: 12),
            Row(
              children: [
                Expanded(
                  child: FilledButton.icon(
                    onPressed: online
                        ? () {
                            context.read<ChatCubit>().ready();
                            onChat();
                          }
                        : null,
                    icon: const Icon(Icons.rocket_launch_outlined),
                    label: const Text('Get ready for work'),
                  ),
                ),
                const SizedBox(width: 8),
                IconButton.outlined(
                  tooltip: 'Ask the PC for fresh copies',
                  onPressed: online && !state.loading ? context.read<RelayCubit>().askPc : null,
                  icon: const Icon(Icons.sync),
                ),
              ],
            ),
            if (!online)
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Text(
                  'Work mode and chat need the PC on. What you see here is its last copy.',
                  style: theme.textTheme.bodySmall,
                ),
              ),
          ],
        ),
      ),
    );
  }
}

class _DigestCard extends StatelessWidget {
  const _DigestCard({required this.digest, required this.updated, required this.now});

  final Digest digest;
  final DateTime? updated;
  final DateTime now;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final total = digest.byCategory.fold<int>(0, (a, c) => a + c.minutes);
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              digest.title.isEmpty ? 'Your day' : digest.title,
              style: theme.textTheme.titleLarge,
            ),
            if (updated != null)
              Text('From your PC, ${ago(updated!, now)}', style: theme.textTheme.bodySmall),
            const SizedBox(height: 8),
            for (final l in digest.lines)
              Padding(padding: const EdgeInsets.only(bottom: 6), child: Text(l)),
            const Divider(height: 24),
            Text('Last 24 hours', style: theme.textTheme.titleSmall),
            const SizedBox(height: 4),
            Text(digest.last24),
            if (digest.activeMin > 0) ...[
              const SizedBox(height: 4),
              Text('${minutes(digest.activeMin)} active', style: theme.textTheme.bodySmall),
            ],
            const SizedBox(height: 8),
            for (final c in digest.byCategory)
              _Bar(label: c.name, minutes: c.minutes, share: total == 0 ? 0 : c.minutes / total),
            if (digest.byProject.isNotEmpty) ...[
              const SizedBox(height: 12),
              Text('Projects', style: theme.textTheme.titleSmall),
              for (final p in digest.byProject)
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Row(
                    children: [
                      Expanded(child: Text(p.name)),
                      Text(minutes(p.minutes)),
                    ],
                  ),
                ),
            ],
          ],
        ),
      ),
    );
  }
}

class _Bar extends StatelessWidget {
  const _Bar({required this.label, required this.minutes, required this.share});

  final String label;
  final int minutes;
  final double share;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(top: 6),
      child: Row(
        children: [
          SizedBox(width: 90, child: Text(label)),
          Expanded(
            child: ClipRRect(
              borderRadius: BorderRadius.circular(4),
              child: LinearProgressIndicator(value: share, minHeight: 8),
            ),
          ),
          SizedBox(width: 70, child: Text(minutesText(minutes), textAlign: TextAlign.end)),
        ],
      ),
    );
  }
}

String minutesText(int m) => minutes(m);

class _PlansCard extends StatelessWidget {
  const _PlansCard({required this.plans, required this.online});

  final Plans plans;
  final bool online;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final fmt = DateFormat('EEE d MMM, HH:mm');
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text('Coming up', style: theme.textTheme.titleLarge),
            const SizedBox(height: 8),
            if (plans.reminders.isEmpty) const Text('No reminders set.'),
            for (final r in plans.reminders)
              ListTile(
                contentPadding: EdgeInsets.zero,
                dense: true,
                leading: const Icon(Icons.alarm),
                title: Text(r.text),
                subtitle: r.due == null ? null : Text(fmt.format(r.due!)),
                trailing: online
                    ? IconButton(
                        tooltip: 'Cancel it',
                        icon: const Icon(Icons.close),
                        onPressed: () => runOnPc(context, 'cancel_reminder', {'which': r.text}),
                      )
                    : null,
              ),
            if (plans.todos.isNotEmpty) ...[
              const Divider(height: 24),
              Text('To-dos', style: theme.textTheme.titleSmall),
              for (final t in plans.todos)
                ListTile(
                  contentPadding: EdgeInsets.zero,
                  dense: true,
                  leading: IconButton(
                    tooltip: 'Done',
                    icon: const Icon(Icons.check_box_outline_blank),
                    onPressed: online
                        ? () => runOnPc(context, 'todo_done', {
                            'which': t.title,
                            'project': t.project,
                          })
                        : null,
                  ),
                  title: Text(t.title),
                  subtitle: t.project.isEmpty ? null : Text(t.project),
                ),
            ],
          ],
        ),
      ),
    );
  }
}
