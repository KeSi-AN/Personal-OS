import 'package:donna/models.dart';
import 'package:donna/state/relay_cubit.dart';
import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:intl/intl.dart';
import 'package:material_ui/material_ui.dart';

/// Runs a tap on the PC and shows its answer at the bottom of the screen.
Future<void> runOnPc(
  BuildContext context,
  String action, [
  Map<String, Object?> args = const {},
]) async {
  final messenger = ScaffoldMessenger.of(context);
  final said = await context.read<RelayCubit>().act(action, args);
  messenger
    ..hideCurrentSnackBar()
    ..showSnackBar(SnackBar(content: Text(said)));
}

/// The PC from your phone, without asking in words: modes, a break, music,
/// volume, lock, capture, the model, projects, and quick reminders and to-dos.
class ControlsCard extends StatelessWidget {
  const ControlsCard({super.key});

  @override
  Widget build(BuildContext context) {
    return BlocBuilder<RelayCubit, RelayState>(
      builder: (context, s) {
        final now = DateTime.now();
        final st = s.status;
        if (st == null || !st.onlineAt(now)) return const SizedBox.shrink();
        final theme = Theme.of(context);
        bool busy(String a) => s.busy.contains(a);
        return Card(
          child: Padding(
            padding: const EdgeInsets.all(16),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text('Mode', style: theme.textTheme.titleSmall),
                const SizedBox(height: 8),
                SizedBox(
                  width: double.infinity,
                  child: SegmentedButton<String>(
                    segments: const [
                      ButtonSegment(
                        value: 'work',
                        label: Text('Work'),
                        icon: Icon(Icons.work_outline),
                      ),
                      ButtonSegment(
                        value: 'gaming',
                        label: Text('Gaming'),
                        icon: Icon(Icons.sports_esports_outlined),
                      ),
                      ButtonSegment(
                        value: 'chill',
                        label: Text('Chill'),
                        icon: Icon(Icons.weekend_outlined),
                      ),
                    ],
                    selected: {if (st.mode.isNotEmpty) st.mode},
                    emptySelectionAllowed: true,
                    showSelectedIcon: false,
                    onSelectionChanged: busy('set_mode')
                        ? null
                        : (v) => v.isEmpty ? null : runOnPc(context, 'set_mode', {'mode': v.first}),
                  ),
                ),
                const Divider(height: 28),
                _BreakRow(status: st, now: now, busy: busy('break') || busy('end_rest')),
                const Divider(height: 28),
                _MusicRow(status: st, busy: busy),
                const Divider(height: 28),
                Text('This PC', style: theme.textTheme.titleSmall),
                const SizedBox(height: 4),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    ActionChip(
                      avatar: const Icon(Icons.lock_outline, size: 18),
                      label: const Text('Lock'),
                      onPressed: busy('lock_screen') ? null : () => _confirmLock(context),
                    ),
                    ActionChip(
                      avatar: const Icon(Icons.sync, size: 18),
                      label: const Text('Sync projects'),
                      onPressed: busy('sync_projects')
                          ? null
                          : () => runOnPc(context, 'sync_projects'),
                    ),
                    if (st.nudgeShowing || st.mode == 'work')
                      ActionChip(
                        avatar: const Icon(Icons.notifications_paused_outlined, size: 18),
                        label: Text(
                          st.nudgesUntil != null && st.nudgesUntil!.isAfter(now)
                              ? 'Nudges off till ${DateFormat.Hm().format(st.nudgesUntil!)}'
                              : 'No nudges for 30 min',
                        ),
                        onPressed: busy('snooze_nudges')
                            ? null
                            : () => runOnPc(context, 'snooze_nudges', {'minutes': 30}),
                      ),
                    ActionChip(
                      avatar: const Icon(Icons.alarm_add_outlined, size: 18),
                      label: const Text('Reminder'),
                      onPressed: () => addReminder(context),
                    ),
                    ActionChip(
                      avatar: const Icon(Icons.add_task, size: 18),
                      label: const Text('To-do'),
                      onPressed: () => addTodo(context),
                    ),
                  ],
                ),
                SwitchListTile(
                  contentPadding: EdgeInsets.zero,
                  title: const Text('Capture my activity'),
                  subtitle: Text(
                    st.capturePaused
                        ? (st.captureUntil == null
                              ? 'Paused'
                              : 'Paused till ${DateFormat.Hm().format(st.captureUntil!)}')
                        : 'On',
                  ),
                  value: !st.capturePaused,
                  onChanged: busy('pause_capture') || busy('resume_capture')
                      ? null
                      : (on) => runOnPc(context, on ? 'resume_capture' : 'pause_capture'),
                ),
                if (st.keepOnGpu != null)
                  SwitchListTile(
                    contentPadding: EdgeInsets.zero,
                    title: const Text('Keep the model on the GPU'),
                    subtitle: const Text('Quicker answers; about 3 GB of video memory'),
                    value: st.keepOnGpu!,
                    onChanged: busy('keep_on_gpu')
                        ? null
                        : (on) => runOnPc(context, 'keep_on_gpu', {'on': on}),
                  ),
              ],
            ),
          ),
        );
      },
    );
  }

  Future<void> _confirmLock(BuildContext context) async {
    final yes = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Lock your PC?'),
        content: const Text('You will need your PIN or password to get back in.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(context, true), child: const Text('Lock')),
        ],
      ),
    );
    if (yes == true && context.mounted) await runOnPc(context, 'lock_screen');
  }
}

class _BreakRow extends StatelessWidget {
  const _BreakRow({required this.status, required this.now, required this.busy});

  final PcStatus status;
  final DateTime now;
  final bool busy;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    if (status.onBreakAt(now)) {
      return Row(
        children: [
          const Icon(Icons.free_breakfast_outlined),
          const SizedBox(width: 12),
          Expanded(
            child: Text(
              'On a break till ${DateFormat.Hm().format(status.breakUntil!)}',
              style: theme.textTheme.titleSmall,
            ),
          ),
          TextButton(
            onPressed: busy ? null : () => runOnPc(context, 'end_rest'),
            child: const Text("I'm back"),
          ),
        ],
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text('Take a break', style: theme.textTheme.titleSmall),
        Text("Donna goes quiet and won't nudge you", style: theme.textTheme.bodySmall),
        const SizedBox(height: 8),
        Wrap(
          spacing: 8,
          children: [
            for (final m in const [5, 15, 30, 60])
              ActionChip(
                label: Text(m < 60 ? '$m min' : '1 hour'),
                onPressed: busy ? null : () => runOnPc(context, 'break', {'minutes': m}),
              ),
          ],
        ),
      ],
    );
  }
}

class _MusicRow extends StatefulWidget {
  const _MusicRow({required this.status, required this.busy});

  final PcStatus status;
  final bool Function(String) busy;

  @override
  State<_MusicRow> createState() => _MusicRowState();
}

class _MusicRowState extends State<_MusicRow> {
  double? _dragging;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final m = widget.status.music;
    final volume = widget.status.volume;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            const Icon(Icons.music_note_outlined),
            const SizedBox(width: 12),
            Expanded(
              child: m == null
                  ? const Text('Nothing playing')
                  : Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          m.title,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: theme.textTheme.titleSmall,
                        ),
                        if (m.artist.isNotEmpty)
                          Text(
                            m.artist,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: theme.textTheme.bodySmall,
                          ),
                      ],
                    ),
            ),
            IconButton(
              tooltip: 'Previous',
              onPressed: widget.busy('music')
                  ? null
                  : () => runOnPc(context, 'music', {'action': 'previous'}),
              icon: const Icon(Icons.skip_previous),
            ),
            IconButton.filledTonal(
              tooltip: m?.playing == true ? 'Pause' : 'Play',
              onPressed: widget.busy('music')
                  ? null
                  : () => runOnPc(context, 'music', {
                      'action': m?.playing == true ? 'pause' : 'play',
                    }),
              icon: Icon(m?.playing == true ? Icons.pause : Icons.play_arrow),
            ),
            IconButton(
              tooltip: 'Next',
              onPressed: widget.busy('music')
                  ? null
                  : () => runOnPc(context, 'music', {'action': 'next'}),
              icon: const Icon(Icons.skip_next),
            ),
          ],
        ),
        if (volume != null)
          Row(
            children: [
              IconButton(
                tooltip: 'Mute',
                onPressed: widget.busy('media')
                    ? null
                    : () => runOnPc(context, 'media', {'action': 'mute'}),
                icon: Icon(volume == 0 ? Icons.volume_off_outlined : Icons.volume_up_outlined),
              ),
              Expanded(
                child: Slider(
                  value: (_dragging ?? volume.toDouble()).clamp(0, 100),
                  max: 100,
                  divisions: 20,
                  label: '${(_dragging ?? volume).round()}',
                  onChanged: widget.busy('set_volume')
                      ? null
                      : (v) => setState(() => _dragging = v),
                  onChangeEnd: (v) async {
                    await runOnPc(context, 'set_volume', {'percent': v.round()});
                    if (mounted) setState(() => _dragging = null);
                  },
                ),
              ),
              SizedBox(width: 36, child: Text('${(_dragging ?? volume).round()}')),
            ],
          ),
      ],
    );
  }
}

/// A reminder on the PC: Donna says it there (and it shows on this app's
/// Today).
Future<void> addReminder(BuildContext context) async {
  final text = TextEditingController();
  var minutes = 30;
  TimeOfDay? at;
  final ok = await showDialog<bool>(
    context: context,
    builder: (context) => StatefulBuilder(
      builder: (context, set) => AlertDialog(
        title: const Text('Remind me'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            TextField(
              controller: text,
              autofocus: true,
              decoration: const InputDecoration(hintText: 'Call mum'),
            ),
            const SizedBox(height: 12),
            Wrap(
              spacing: 8,
              children: [
                for (final m in const [10, 30, 60, 120])
                  ChoiceChip(
                    label: Text(m < 60 ? 'in $m min' : 'in ${m ~/ 60} h'),
                    selected: at == null && minutes == m,
                    onSelected: (_) => set(() {
                      minutes = m;
                      at = null;
                    }),
                  ),
                ActionChip(
                  avatar: const Icon(Icons.schedule, size: 18),
                  label: Text(at == null ? 'At a time' : 'at ${at!.format(context)}'),
                  onPressed: () async {
                    final t = await showTimePicker(context: context, initialTime: TimeOfDay.now());
                    if (t != null) set(() => at = t);
                  },
                ),
              ],
            ),
          ],
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(context, true), child: const Text('Set')),
        ],
      ),
    ),
  );
  if (ok != true || text.text.trim().isEmpty || !context.mounted) return;
  await runOnPc(context, 'set_reminder', {
    'text': text.text.trim(),
    if (at == null) 'minutes': minutes,
    if (at != null)
      'at': '${at!.hour.toString().padLeft(2, '0')}:${at!.minute.toString().padLeft(2, '0')}',
  });
}

/// A to-do, in a project or the inbox.
Future<void> addTodo(BuildContext context, {String project = ''}) async {
  final projects = context.read<RelayCubit>().state.projects;
  final text = TextEditingController();
  var chosen = project;
  final ok = await showDialog<bool>(
    context: context,
    builder: (context) => StatefulBuilder(
      builder: (context, set) => AlertDialog(
        title: const Text('Add a to-do'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            TextField(
              controller: text,
              autofocus: true,
              decoration: const InputDecoration(hintText: 'What to do'),
            ),
            const SizedBox(height: 12),
            DropdownButtonFormField<String>(
              initialValue: chosen,
              isExpanded: true,
              decoration: const InputDecoration(labelText: 'Project'),
              items: [
                const DropdownMenuItem(value: '', child: Text('No project (inbox)')),
                for (final p in projects) DropdownMenuItem(value: p.name, child: Text(p.name)),
              ],
              onChanged: (v) => set(() => chosen = v ?? ''),
            ),
          ],
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(context, true), child: const Text('Add')),
        ],
      ),
    ),
  );
  if (ok != true || text.text.trim().isEmpty || !context.mounted) return;
  await runOnPc(context, 'todo_add', {'text': text.text.trim(), 'project': chosen});
}

/// A note in a project, kept on the PC.
Future<void> addNote(BuildContext context, String project) async {
  final text = TextEditingController();
  final ok = await showDialog<bool>(
    context: context,
    builder: (context) => AlertDialog(
      title: Text('Note in $project'),
      content: TextField(
        controller: text,
        autofocus: true,
        maxLines: 5,
        decoration: const InputDecoration(hintText: 'Write it down…'),
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Cancel')),
        FilledButton(onPressed: () => Navigator.pop(context, true), child: const Text('Save')),
      ],
    ),
  );
  if (ok != true || text.text.trim().isEmpty || !context.mounted) return;
  await runOnPc(context, 'project_note', {'project': project, 'text': text.text.trim()});
}
