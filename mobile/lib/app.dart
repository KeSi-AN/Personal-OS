import 'package:donna/state/relay_cubit.dart';
import 'package:donna/ui/home_page.dart';
import 'package:donna/ui/pair_page.dart';
import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:material_ui/material_ui.dart';

abstract final class AppTheme {
  static const _seed = Color(0xFF3559D6); // the dashboard's blue

  static ThemeData light() => _build(Brightness.light);
  static ThemeData dark() => _build(Brightness.dark);

  static ThemeData _build(Brightness brightness) {
    final scheme = ColorScheme.fromSeed(seedColor: _seed, brightness: brightness);
    return ThemeData(
      colorScheme: scheme,
      appBarTheme: AppBarTheme(
        centerTitle: false,
        backgroundColor: scheme.surface,
        foregroundColor: scheme.onSurface,
      ),
      inputDecorationTheme: const InputDecorationTheme(border: OutlineInputBorder()),
      cardTheme: const CardThemeData(margin: EdgeInsets.zero),
    );
  }
}

class DonnaApp extends StatelessWidget {
  const DonnaApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Donna',
      debugShowCheckedModeBanner: false,
      theme: AppTheme.light(),
      darkTheme: AppTheme.dark(),
      home: BlocBuilder<RelayCubit, RelayState>(
        buildWhen: (a, b) => a.phase != b.phase,
        builder: (context, state) => switch (state.phase) {
          Phase.starting => const Scaffold(body: Center(child: CircularProgressIndicator())),
          Phase.unpaired => const PairPage(),
          Phase.ready => const HomePage(),
        },
      ),
    );
  }
}
