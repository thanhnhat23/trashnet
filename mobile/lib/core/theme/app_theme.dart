import 'package:flutter/material.dart';

import 'tokens.dart';

/// Green & white look for the mobile app. Spacing / font sizes still come from the shared tokens;
/// only the colours are the app's own (tokens.dart is generated for the web too, so it is left alone).
class TnGreen {
  static const light = TnPalette(
    bg: Color(0xFFF7FAF8),       // near-white page; cards are pure white on it
    surface: Color(0xFFFFFFFF),
    line: Color(0xFFE3ECE6),     // hairline borders, barely green
    text: Color(0xFF14261B),
    muted: Color(0xFF6B7F73),
    ok: Color(0xFF16A34A),
    warn: Color(0xFFD97706),
    bad: Color(0xFFDC2626));
  static const dark = TnPalette(
    bg: Color(0xFF0B1510),
    surface: Color(0xFF12211A),
    line: Color(0xFF223D2F),
    text: Color(0xFFEAF7EF),
    muted: Color(0xFF9BB7A8),
    ok: Color(0xFF4ADE80),
    warn: Color(0xFFFBBF24),
    bad: Color(0xFFF87171));
}

/// Brand green (app bar, main buttons, selected tab) and its pale tint (selected backgrounds).
const tnBrand = Color(0xFF16A34A);
const tnBrandDarkMode = Color(0xFF22C55E);
Color brandOf(BuildContext c) => Theme.of(c).brightness == Brightness.dark ? tnBrandDarkMode : tnBrand;
Color brandSoftOf(BuildContext c) =>
    Theme.of(c).brightness == Brightness.dark ? const Color(0xFF173A26) : const Color(0xFFEAF7EE);

const double tnCardRadius = 16.0;

ThemeData tnTheme(Brightness b) {
  final dark = b == Brightness.dark;
  final p = dark ? TnGreen.dark : TnGreen.light;
  final brand = dark ? tnBrandDarkMode : tnBrand;
  final onBrand = dark ? const Color(0xFF052E16) : Colors.white;
  final soft = dark ? const Color(0xFF173A26) : const Color(0xFFEAF7EE);
  final base = ThemeData(brightness: b, useMaterial3: true);
  final round = RoundedRectangleBorder(borderRadius: BorderRadius.circular(12));
  final outline = dark ? p.line : const Color(0xFFCFE3D6);
  return base.copyWith(
    scaffoldBackgroundColor: p.bg,
    colorScheme: ColorScheme.fromSeed(seedColor: brand, brightness: b).copyWith(
        surface: p.surface, primary: brand, onPrimary: onBrand, secondaryContainer: soft,
        onSecondaryContainer: p.text, outline: p.line, onSurface: p.text, error: p.bad),
    dividerColor: p.line,
    textTheme: base.textTheme.apply(bodyColor: p.text, displayColor: p.text).copyWith(
          bodyMedium: TextStyle(fontSize: tnFsMd, color: p.text, height: 1.5),
          bodySmall: TextStyle(fontSize: tnFsSm, color: p.muted),
        ),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: OutlinedButton.styleFrom(
        foregroundColor: dark ? brand : const Color(0xFF15803D), side: BorderSide(color: outline),
        backgroundColor: p.surface, shape: round,
        textStyle: const TextStyle(fontWeight: FontWeight.w600),
        padding: EdgeInsets.symmetric(horizontal: tnSpace[3], vertical: tnSpace[1]),
        minimumSize: const Size(0, 44)),
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(
        backgroundColor: brand, foregroundColor: onBrand, shape: round,
        disabledBackgroundColor: p.line, disabledForegroundColor: p.muted,
        textStyle: const TextStyle(fontWeight: FontWeight.w600),
        padding: EdgeInsets.symmetric(horizontal: tnSpace[3], vertical: tnSpace[1]),
        minimumSize: const Size(0, 44)),
    ),
    textButtonTheme: TextButtonThemeData(style: TextButton.styleFrom(foregroundColor: brand)),
    segmentedButtonTheme: SegmentedButtonThemeData(
      style: ButtonStyle(
        minimumSize: const WidgetStatePropertyAll(Size(0, 46)),
        shape: WidgetStatePropertyAll(round),
        side: WidgetStatePropertyAll(BorderSide(color: outline)),
        textStyle: const WidgetStatePropertyAll(TextStyle(fontSize: tnFsMd, fontWeight: FontWeight.w600)),
        backgroundColor: WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.selected) ? soft : p.surface),
        foregroundColor: WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.selected) ? (dark ? brand : const Color(0xFF15803D)) : p.muted),
      ),
    ),
    switchTheme: SwitchThemeData(
      thumbColor: WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.selected) ? Colors.white : p.muted),
      trackColor: WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.selected) ? brand : p.line),
      trackOutlineColor: WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.selected) ? brand : p.muted.withOpacity(0.5)),
    ),
    progressIndicatorTheme: ProgressIndicatorThemeData(color: brand),
    chipTheme: ChipThemeData(backgroundColor: soft, side: BorderSide.none, shape: StadiumBorder(side: BorderSide(color: p.line))),
    inputDecorationTheme: InputDecorationTheme(
      isDense: true,
      filled: true,
      fillColor: p.surface,
      border: OutlineInputBorder(borderRadius: BorderRadius.circular(10), borderSide: BorderSide(color: p.line)),
      enabledBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(10), borderSide: BorderSide(color: p.line)),
      focusedBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(10), borderSide: BorderSide(color: brand, width: 1.6)),
    ),
    snackBarTheme: SnackBarThemeData(
      behavior: SnackBarBehavior.floating, backgroundColor: dark ? p.surface : const Color(0xFF14532D),
      contentTextStyle: TextStyle(color: dark ? p.text : Colors.white, fontSize: tnFsMd),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
    ),
    dialogTheme: DialogThemeData(backgroundColor: p.surface, shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(tnCardRadius))),
    appBarTheme: AppBarTheme(
      backgroundColor: p.surface, foregroundColor: p.text, surfaceTintColor: Colors.transparent,
      elevation: 0, scrolledUnderElevation: 0, centerTitle: false,
      shape: Border(bottom: BorderSide(color: p.line))),
    navigationBarTheme: NavigationBarThemeData(
      backgroundColor: p.surface, indicatorColor: soft, height: 66, elevation: 0,
      surfaceTintColor: Colors.transparent,
      iconTheme: WidgetStateProperty.resolveWith((s) => IconThemeData(size: 24, color: s.contains(WidgetState.selected) ? brand : p.muted)),
      labelTextStyle: WidgetStateProperty.resolveWith((s) => TextStyle(
          fontSize: 12, color: s.contains(WidgetState.selected) ? brand : p.muted,
          fontWeight: s.contains(WidgetState.selected) ? FontWeight.w700 : FontWeight.w500)),
    ),
  );
}

TnPalette paletteOf(BuildContext c) => Theme.of(c).brightness == Brightness.dark ? TnGreen.dark : TnGreen.light;
