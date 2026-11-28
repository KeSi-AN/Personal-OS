import 'package:donna/app.dart';
import 'package:donna/relay/store.dart';
import 'package:donna/state/relay_cubit.dart';
import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:material_ui/material_ui.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  final relay = RelayCubit(RelayStore());
  runApp(BlocProvider.value(value: relay, child: const DonnaApp()));
  relay.start();
}
