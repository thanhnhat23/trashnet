# Build an installable APK. Needs Flutter SDK + Android SDK. Run from the mobile\ folder.
$ErrorActionPreference = "Stop"
if (-not (Test-Path android)) { flutter create . --platforms=android --project-name trashnet --org vn.trashnet }
# one-time: add permissions + cleartext (see android_overrides\AndroidManifest.permissions.xml)
# ultralytics_yolo 0.1.x compiles against engine\android-x86\flutter.jar, which new Flutter no longer ships:
# a copy of the x64 jar is enough (compile-only, same Java classes).
$engine = Join-Path (Split-Path (Get-Command flutter).Source) "cache\artifacts\engine"
if (-not (Test-Path "$engine\android-x64\flutter.jar")) { flutter precache --android }
if (-not (Test-Path "$engine\android-x86\flutter.jar")) {
  New-Item -ItemType Directory -Force "$engine\android-x86" | Out-Null
  Copy-Item "$engine\android-x64\flutter.jar" "$engine\android-x86\flutter.jar"
}
flutter pub get
flutter analyze --no-fatal-infos --no-fatal-warnings
flutter test
flutter build apk --release --split-per-abi --target-platform android-arm,android-arm64,android-x64
Write-Host "APK: build\app\outputs\flutter-apk\app-arm64-v8a-release.apk (copy to phone and install)"
