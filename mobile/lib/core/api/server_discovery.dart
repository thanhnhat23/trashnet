import 'dart:async';
import 'dart:convert';
import 'dart:io';

/// Finds the PC server on the phone's Wi-Fi: probes `http://<host>:<port>/api/v1/health`
/// on every host of each local /24 subnet and returns the first that answers `{"ok": true}`.
class ServerDiscovery {
  static const ports = [8000, 5001]; // run_server.bat, then main.py's default

  static Future<bool> isServer(String url, {Duration timeout = const Duration(milliseconds: 1500)}) async {
    final c = HttpClient()..connectionTimeout = timeout;
    try {
      final base = url.replaceAll(RegExp(r'/+$'), '');
      final rq = await c.getUrl(Uri.parse('$base/api/v1/health')).timeout(timeout);
      final rs = await rq.close().timeout(timeout);
      if (rs.statusCode != 200) return false;
      final j = jsonDecode(await rs.transform(utf8.decoder).join().timeout(timeout));
      return j is Map && j['ok'] == true;
    } catch (_) {
      return false;
    } finally {
      c.close(force: true);
    }
  }

  static Future<List<String>> _prefixes() async {
    final out = <String>{};
    try {
      for (final ni in await NetworkInterface.list(type: InternetAddressType.IPv4)) {
        for (final a in ni.addresses) {
          final p = a.address.split('.');
          if (a.isLoopback || p.length != 4 || p[0] == '169') continue;
          out.add('${p[0]}.${p[1]}.${p[2]}');
        }
      }
    } catch (_) {}
    return out.toList();
  }

  static Future<String?> find() async {
    final prefixes = await _prefixes();
    for (final port in ports) {
      final done = Completer<String?>();
      var pending = 0;
      for (final pre in prefixes) {
        for (var i = 1; i < 255; i++) {
          final url = 'http://$pre.$i:$port';
          pending++;
          isServer(url, timeout: const Duration(milliseconds: 900)).then((ok) {
            pending--;
            if (ok && !done.isCompleted) done.complete(url);
            if (pending == 0 && !done.isCompleted) done.complete(null);
          });
        }
      }
      if (pending == 0) return null;
      final hit = await done.future;
      if (hit != null) return hit;
    }
    return null;
  }
}
