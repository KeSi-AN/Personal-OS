/// What the PC sends (personal_os/integrations/relay.py: `snapshots`, `status`),
/// read leniently: a field the PC doesn't send yet is just empty.
library;

List<String> _strings(Object? v) => v is List ? [for (final x in v) '$x'] : const [];

String _str(Object? v) => v is String ? v : '';

int _int(Object? v) => v is num ? v.toInt() : 0;

DateTime? _time(Object? v) => v is String ? DateTime.tryParse(v)?.toLocal() : null;

class NowPlaying {
  const NowPlaying(this.title, this.artist, {required this.playing});

  final String title;
  final String artist;
  final bool playing;
}

class PcStatus {
  const PcStatus({
    required this.at,
    required this.pc,
    required this.mode,
    this.breakUntil,
    this.nudgesUntil,
    this.nudgeShowing = false,
    this.capturePaused = false,
    this.captureUntil,
    this.keepOnGpu,
    this.music,
    this.volume,
    this.battery,
    this.charging = false,
    this.reminders = 0,
  });

  factory PcStatus.fromJson(Map<String, dynamic> j) {
    final m = j['music'];
    final b = j['battery'];
    return PcStatus(
      at: _time(j['at']),
      pc: _str(j['pc']),
      mode: _str(j['mode']),
      breakUntil: _time(j['break_until']),
      nudgesUntil: _time(j['nudges_until']),
      nudgeShowing: j['nudge_showing'] == true,
      capturePaused: j['capture_paused'] == true,
      captureUntil: _time(j['capture_until']),
      keepOnGpu: j['keep_on_gpu'] is bool ? j['keep_on_gpu'] as bool : null,
      music: m is Map<String, dynamic> && _str(m['title']).isNotEmpty
          ? NowPlaying(_str(m['title']), _str(m['artist']), playing: m['playing'] == true)
          : null,
      volume: j['volume'] is num ? (j['volume'] as num).toInt() : null,
      battery: b is Map<String, dynamic> && b['percent'] is num ? _int(b['percent']) : null,
      charging: b is Map<String, dynamic> && b['charging'] == true,
      reminders: _int(j['reminders']),
    );
  }

  final DateTime? at;
  final String pc;
  final String mode;
  final DateTime? breakUntil; // Donna quiet, no nudges
  final DateTime? nudgesUntil;
  final bool nudgeShowing;
  final bool capturePaused;
  final DateTime? captureUntil;
  final bool? keepOnGpu;
  final NowPlaying? music;
  final int? volume;
  final int? battery;
  final bool charging;
  final int reminders;

  /// The PC says it's there every minute while Personal OS runs.
  bool onlineAt(DateTime now) => at != null && now.difference(at!) < const Duration(minutes: 3);

  bool onBreakAt(DateTime now) => breakUntil != null && breakUntil!.isAfter(now);
}

class Spent {
  const Spent(this.name, this.minutes, [this.id = '']);

  final String id;
  final String name;
  final int minutes;
}

class Digest {
  const Digest({
    required this.at,
    required this.title,
    required this.lines,
    required this.last24,
    required this.activeMin,
    required this.byCategory,
    required this.byProject,
  });

  factory Digest.fromJson(Map<String, dynamic> j) {
    final cats = j['by_category'];
    return Digest(
      at: _time(j['at']),
      title: _str(j['title']),
      lines: _strings(j['lines']),
      last24: _str(j['last24']),
      activeMin: _int(j['active_min']),
      byCategory: [
        if (cats is Map)
          for (final e in cats.entries) Spent('${e.key}', _int(e.value)),
      ]..sort((a, b) => b.minutes.compareTo(a.minutes)),
      byProject: [
        if (j['by_project'] is List)
          for (final p in (j['by_project'] as List).whereType<Map<String, dynamic>>())
            Spent(_str(p['name']), _int(p['min']), _str(p['id'])),
      ],
    );
  }

  final DateTime? at;
  final String title;
  final List<String> lines;
  final String last24;
  final int activeMin;
  final List<Spent> byCategory;
  final List<Spent> byProject;
}

class ProjectCard {
  const ProjectCard({
    required this.id,
    required this.name,
    required this.about,
    required this.github,
    required this.lastAt,
    required this.lastWhat,
    required this.inProgress,
    required this.blockers,
    required this.next,
    required this.todos,
    required this.weekMin,
    required this.status,
  });

  factory ProjectCard.fromJson(Map<String, dynamic> j) => ProjectCard(
    id: _str(j['id']),
    name: _str(j['name']),
    about: _str(j['about']),
    github: _str(j['github']),
    lastAt: _time(j['last_at']),
    lastWhat: _str(j['last_what']),
    inProgress: _strings(j['in_progress']),
    blockers: _strings(j['blockers']),
    next: _strings(j['next']),
    todos: _strings(j['todos']),
    weekMin: _int(j['week_min']),
    status: _str(j['status']),
  );

  final String id;
  final String name;
  final String about;
  final String github;
  final DateTime? lastAt;
  final String lastWhat;
  final List<String> inProgress;
  final List<String> blockers;
  final List<String> next;
  final List<String> todos;
  final int weekMin;
  final String status;
}

class Reminder {
  const Reminder(this.text, this.due);

  final String text;
  final DateTime? due;
}

class Todo {
  const Todo(this.title, this.project);

  final String title;
  final String project;
}

class Plans {
  const Plans(this.reminders, this.todos);

  factory Plans.fromJson(Map<String, dynamic> j) => Plans(
    [
      if (j['reminders'] is List)
        for (final r in (j['reminders'] as List).whereType<Map<String, dynamic>>())
          Reminder(_str(r['text']), _time(r['due'])),
    ],
    [
      if (j['todos'] is List)
        for (final t in (j['todos'] as List).whereType<Map<String, dynamic>>())
          Todo(_str(t['title']), _str(t['project'])),
    ],
  );

  final List<Reminder> reminders;
  final List<Todo> todos;
}

/// "2 h 05 m", "45 m".
String minutes(int m) => m >= 60 ? '${m ~/ 60} h ${(m % 60).toString().padLeft(2, '0')} m' : '$m m';

/// "just now", "12 min ago", "3 h ago", "2 days ago".
String ago(DateTime at, DateTime now) {
  final d = now.difference(at);
  if (d.inMinutes < 1) return 'just now';
  if (d.inMinutes < 60) return '${d.inMinutes} min ago';
  if (d.inHours < 24) return '${d.inHours} h ago';
  final days = d.inDays;
  return days == 1 ? 'yesterday' : '$days days ago';
}
