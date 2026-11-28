import 'package:donna/models.dart';
import 'package:donna/state/relay_cubit.dart';
import 'package:donna/ui/controls.dart';
import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';

/// Your projects as Donna knows them: what each is (its README), its GitHub
/// link, when you last worked on it, where it stands and what's next.
class ProjectsPage extends StatelessWidget {
  const ProjectsPage({super.key});

  @override
  Widget build(BuildContext context) {
    return BlocBuilder<RelayCubit, RelayState>(
      builder: (context, s) {
        final now = DateTime.now();
        if (s.projects.isEmpty) {
          return const Center(child: Text('No projects from your PC yet.'));
        }
        return RefreshIndicator(
          onRefresh: context.read<RelayCubit>().refresh,
          child: ListView.separated(
            itemCount: s.projects.length,
            separatorBuilder: (_, _) => const Divider(height: 1),
            itemBuilder: (context, i) {
              final p = s.projects[i];
              final when = p.lastAt == null ? 'not recently' : ago(p.lastAt!, now);
              final week = p.weekMin > 0 ? ' · ${minutes(p.weekMin)} this week' : '';
              return ListTile(
                title: Text(p.name),
                subtitle: Text(
                  p.about.isNotEmpty
                      ? '${p.about}\nLast worked $when$week'
                      : 'Last worked $when$week',
                  maxLines: 3,
                  overflow: TextOverflow.ellipsis,
                ),
                isThreeLine: p.about.isNotEmpty,
                onTap: () =>
                    Navigator.of(context)
                        .push(MaterialPageRoute<void>(builder: (_) => ProjectPage(project: p))),
              );
            },
          ),
        );
      },
    );
  }
}

class ProjectPage extends StatelessWidget {
  const ProjectPage({required this.project, super.key});

  final ProjectCard project;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final p = project;
    final now = DateTime.now();
    Widget section(String title, List<String> items) => items.isEmpty
        ? const SizedBox.shrink()
        : Padding(
            padding: const EdgeInsets.only(top: 16),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(title, style: theme.textTheme.titleSmall),
                for (final i in items)
                  Padding(
                    padding: const EdgeInsets.only(top: 6),
                    child: Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        const Text('•  '),
                        Expanded(child: Text(i)),
                      ],
                    ),
                  ),
              ],
            ),
          );
    return Scaffold(
      appBar: AppBar(title: Text(p.name)),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          if (p.about.isNotEmpty) Text(p.about, style: theme.textTheme.bodyLarge),
          if (p.github.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 12),
              child: OutlinedButton.icon(
                onPressed: () =>
                    launchUrl(Uri.parse(p.github), mode: LaunchMode.externalApplication),
                icon: const Icon(Icons.open_in_new),
                label: Text(p.github.replaceFirst('https://', '')),
              ),
            ),
          BlocBuilder<RelayCubit, RelayState>(
            builder: (context, s) => s.status?.onlineAt(DateTime.now()) ?? false
                ? Padding(
                    padding: const EdgeInsets.only(top: 12),
                    child: Wrap(
                      spacing: 8,
                      runSpacing: 8,
                      children: [
                        ActionChip(
                          avatar: const Icon(Icons.play_circle_outline, size: 18),
                          label: const Text('Resume on PC'),
                          onPressed: s.busy.contains('project_resume')
                              ? null
                              : () => runOnPc(context, 'project_resume', {'project': p.name}),
                        ),
                        ActionChip(
                          avatar: const Icon(Icons.add_task, size: 18),
                          label: const Text('To-do'),
                          onPressed: () => addTodo(context, project: p.name),
                        ),
                        ActionChip(
                          avatar: const Icon(Icons.edit_note, size: 18),
                          label: const Text('Note'),
                          onPressed: () => addNote(context, p.name),
                        ),
                      ],
                    ),
                  )
                : const SizedBox.shrink(),
          ),
          const SizedBox(height: 16),
          Card(
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text('Last worked on', style: theme.textTheme.titleSmall),
                  const SizedBox(height: 4),
                  Text(
                    p.lastAt == null ? 'Not recently' : ago(p.lastAt!, now),
                    style: theme.textTheme.bodyLarge,
                  ),
                  if (p.lastWhat.isNotEmpty) Text(p.lastWhat),
                  if (p.weekMin > 0)
                    Text('${minutes(p.weekMin)} this week', style: theme.textTheme.bodySmall),
                ],
              ),
            ),
          ),
          section('In progress', p.inProgress),
          section('Blocked on', p.blockers),
          section("What's next", p.next),
          section('Your to-dos', p.todos),
        ],
      ),
    );
  }
}
