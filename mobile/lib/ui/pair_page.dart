import 'package:donna/state/relay_cubit.dart';
import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:material_ui/material_ui.dart';
import 'package:mobile_scanner/mobile_scanner.dart';

/// Pairing: scan the QR code Personal OS shows (Settings → Phone → Pair the
/// Donna app, or `personal-os relay pair`).
class PairPage extends StatefulWidget {
  const PairPage({super.key});

  @override
  State<PairPage> createState() => _PairPageState();
}

class _PairPageState extends State<PairPage> {
  bool _scanning = false;
  bool _busy = false;
  String? _error;

  Future<void> _pair(String text) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _scanning = false;
      _error = null;
    });
    final error = await context.read<RelayCubit>().pair(text);
    if (mounted) {
      setState(() {
        _busy = false;
        _error = error;
      });
    }
  }

  Future<void> _paste() async {
    final controller = TextEditingController();
    final text = await showDialog<String>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Paste the pairing code'),
        content: TextField(
          controller: controller,
          maxLines: 4,
          decoration: const InputDecoration(hintText: '{"v":1,"url":...}'),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancel')),
          FilledButton(
            onPressed: () => Navigator.pop(context, controller.text),
            child: const Text('Pair'),
          ),
        ],
      ),
    );
    if (text != null && text.trim().isNotEmpty) await _pair(text);
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Scaffold(
      appBar: AppBar(title: const Text('Donna')),
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(20),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (!_scanning)
                Padding(
                  padding: const EdgeInsets.only(bottom: 16),
                  child: Image.asset(
                    'assets/icon.png',
                    height: 88,
                    alignment: Alignment.centerLeft,
                  ),
                ),
              Text('Pair with your PC', style: theme.textTheme.headlineSmall),
              const SizedBox(height: 8),
              const Text(
                'On the PC, open the dashboard → Settings → Phone → Pair the Donna app '
                '(or run `personal-os relay pair`), and scan the code.\n\n'
                'Everything between your PC and this phone is encrypted with a key only '
                'they have; your Supabase project stores it scrambled.',
              ),
              const SizedBox(height: 20),
              if (_scanning)
                Expanded(
                  child: ClipRRect(
                    borderRadius: BorderRadius.circular(16),
                    child: MobileScanner(
                      onDetect: (capture) {
                        final code = capture.barcodes.firstOrNull?.rawValue;
                        if (code != null) _pair(code);
                      },
                    ),
                  ),
                )
              else
                const Spacer(),
              if (_error != null)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 12),
                  child: Text(_error!, style: TextStyle(color: theme.colorScheme.error)),
                ),
              if (_busy)
                const Padding(
                  padding: EdgeInsets.all(12),
                  child: Center(child: CircularProgressIndicator()),
                ),
              const SizedBox(height: 12),
              FilledButton.icon(
                onPressed: _busy ? null : () => setState(() => _scanning = !_scanning),
                icon: Icon(_scanning ? Icons.close : Icons.qr_code_scanner),
                label: Text(_scanning ? 'Stop scanning' : 'Scan the code'),
              ),
              TextButton(onPressed: _busy ? null : _paste, child: const Text('Paste it instead')),
            ],
          ),
        ),
      ),
    );
  }
}
