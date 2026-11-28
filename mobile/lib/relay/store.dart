import 'dart:convert';
import 'dart:io';

import 'package:donna/relay/api.dart';
import 'package:donna/relay/link.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:path_provider/path_provider.dart';

/// Where the app keeps things on the phone: the pairing in the Android
/// Keystore-backed secure storage, and the last copies from Supabase in a
/// file, still sealed (they open with the key, so the file alone reveals
/// nothing), to show with no internet.
class RelayStore {
  RelayStore({FlutterSecureStorage? secure, Future<Directory> Function()? dir})
    : _secure = secure ?? const FlutterSecureStorage(),
      _dir = dir ?? getApplicationSupportDirectory;

  static const _linkKey = 'relay_link';
  final FlutterSecureStorage _secure;
  final Future<Directory> Function() _dir;

  Future<RelayLink?> loadLink() async {
    final raw = await _secure.read(key: _linkKey);
    if (raw == null) return null;
    try {
      return RelayLink.parse(raw);
    } on FormatException {
      return null;
    }
  }

  Future<void> saveLink(RelayLink link) => _secure.write(key: _linkKey, value: link.toJson());

  Future<void> forget() async {
    await _secure.delete(key: _linkKey);
    final f = await _cacheFile();
    if (f.existsSync()) await f.delete();
  }

  Future<File> _cacheFile() async => File('${(await _dir()).path}/relay_cache.json');

  Future<List<SealedRow>> loadCache() async {
    final f = await _cacheFile();
    if (!f.existsSync()) return [];
    try {
      final rows = jsonDecode(await f.readAsString()) as List<dynamic>;
      return [for (final r in rows) SealedRow.fromJson(r as Map<String, dynamic>)];
    } on Object {
      return [];
    }
  }

  Future<void> saveCache(List<SealedRow> rows) async {
    final f = await _cacheFile();
    await f.writeAsString(jsonEncode([for (final r in rows) r.toJson()]));
  }
}
