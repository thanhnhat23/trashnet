import 'package:flutter/material.dart';

import 'core/state/app_state.dart';
import 'core/theme/app_theme.dart';
import 'core/widgets.dart';
import 'features/devices/devices_page.dart';
import 'features/history/history_page.dart';
import 'features/live/live_page.dart';
import 'features/settings/settings_page.dart';
import 'features/stats/stats_page.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  await appState.init();
  runApp(const TrashNetApp());
}

class TrashNetApp extends StatelessWidget {
  const TrashNetApp({super.key});
  @override
  Widget build(BuildContext context) => ListenableBuilder(
        listenable: appState,
        builder: (_, __) => MaterialApp(
          title: 'TrashNet',
          debugShowCheckedModeBanner: false,
          theme: tnTheme(Brightness.light),
          darkTheme: tnTheme(Brightness.dark),
          themeMode: {'light': ThemeMode.light, 'dark': ThemeMode.dark}[appState.theme] ?? ThemeMode.system,
          home: const Shell(),
        ),
      );
}

class Shell extends StatefulWidget {
  const Shell({super.key});
  @override
  State<Shell> createState() => _ShellState();
}

class _ShellState extends State<Shell> {
  int tab = 0;
  static const tabs = [
    ('Live', Icons.videocam_outlined, Icons.videocam),
    ('Lịch sử', Icons.history, Icons.history),
    ('Thống kê', Icons.bar_chart_outlined, Icons.bar_chart),
    ('Thiết bị', Icons.memory_outlined, Icons.memory),
    ('Cài đặt', Icons.settings_outlined, Icons.settings),
  ];

  Widget _page() => switch (tab) {
        0 => const LivePage(),
        1 => const HistoryPage(),
        2 => const StatsPage(),
        3 => const DevicesPage(),
        _ => const SettingsPage(),
      };

  @override
  Widget build(BuildContext context) => ListenableBuilder(
        listenable: appState,
        builder: (context, _) {
          final d = appState.devices;
          return Scaffold(
            appBar: AppBar(
              titleSpacing: 16,
              toolbarHeight: 60,
              title: const Row(mainAxisSize: MainAxisSize.min, children: [
                RecycleLogo(size: 32),
                SizedBox(width: 10),
                Flexible(child: Text('TrashNet', overflow: TextOverflow.ellipsis,
                    style: TextStyle(fontSize: 19, fontWeight: FontWeight.w700, letterSpacing: -0.2))),
              ]),
              actions: [
                Padding(
                  padding: const EdgeInsets.only(right: 12),
                  child: Wrap(spacing: 6, children: [
                    StatusPill(appState.connected, appState.mode == Mode.server ? 'Server' : 'App'),
                    StatusPill(d['cam']?['online'] == true, 'Cam'),
                    StatusPill(d['actuator']?['online'] == true, 'Act'),
                  ]),
                ),
              ],
            ),
            body: SafeArea(child: SingleChildScrollView(padding: EdgeInsets.all(tab == 0 ? 12 : 16), child: Center(
              child: ConstrainedBox(constraints: BoxConstraints(maxWidth: tab == 0 ? 1400 : 1040), child: _page())))),
            bottomNavigationBar: DecoratedBox(
              decoration: BoxDecoration(border: Border(top: BorderSide(color: paletteOf(context).line))),
              child: NavigationBar(
                selectedIndex: tab,
                onDestinationSelected: (i) => setState(() => tab = i),
                labelBehavior: NavigationDestinationLabelBehavior.alwaysShow,
                destinations: [
                  for (final t in tabs) NavigationDestination(icon: Icon(t.$2), selectedIcon: Icon(t.$3), label: t.$1),
                ],
              ),
            ),
          );
        },
      );
}
