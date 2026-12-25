# GradeTracker

GradeTracker is an independent project with separate desktop and Android applications for viewing grades and homework from the Gosuslugi My School diary.

## Downloads

### Windows

Download **GradeTracker.exe** from the [latest release](https://github.com/WeiNoi/GradeTracker/releases/tag/0.9.2). The executable is self-contained; Python and Qt do not need to be installed separately.

### Android

Download **MoiZnaniya-debug.apk** from the [latest release](https://github.com/WeiNoi/GradeTracker/releases/tag/android-0.9.3). This is a debug build intended for testing, not a production-signed release package.

Android 0.9.3 includes an in-app GitHub updater. It checks for a newer stable release when the app is resumed, at most once every five minutes, verifies the downloaded APK against the release asset's size and SHA-256 digest, and then opens Android's system installer. The updater only considers stable Android releases tagged android-X.Y.Z, so Windows releases cannot be mistaken for Android updates. Android still requires the user to confirm installation.

## Source code

Both platform implementations are included in this repository:

| Platform | Technology | Source |
| --- | --- | --- |
| Windows | Python, PySide6, SQLite, browser automation | [Windows/](Windows/) |
| Android | Kotlin, Android WebView, SQLite | [Android/AndroidProject/](Android/AndroidProject/) |

Open Android/AndroidProject directly in Android Studio. Build requirements and instructions are in [Android/README.md](Android/README.md).

The applications have separate platform-specific implementations and local databases. They connect to the diary service independently; local data is not automatically synchronized between a Windows PC and an Android device.

## Features

- Grades grouped by subject and date, with search and filters.
- Homework lists, task details, and attachment handling.
- Average and weighted-average statistics, subject summaries, and performance charts.
- Dark and light themes.
- Optional PIN protection and automatic refresh.
- Import of supported diary JSON/HAR data and CSV export.
- Browser-based authentication on Windows and an authenticated WebView session on Android.

Feature availability can differ slightly between platforms. Check the platform-specific source and documentation for the exact implementation.

## Data and synchronization

Each platform keeps its own local data. A diary refresh targets one active diary at a time. A completed refresh replaces the local grades and homework snapshot as a single operation; incomplete or failed refreshes must not leave a mixed snapshot. Import is a separate operation and merges records by their local keys.

The optional PIN protects the application interface; it does not encrypt the local database or the browser/WebView session.

## Build from source

- **Windows:** use [Windows/build_exe.bat](Windows/build_exe.bat). Requirements and details are documented in [Windows/README.md](Windows/README.md).
- **Android:** open [Android/AndroidProject/](Android/AndroidProject/) in Android Studio, or run its Gradle Wrapper. See [Android/README.md](Android/README.md).

Generated executables, APKs, databases, logs, caches, signing keys, and build output are intentionally kept out of the source tree. Release binaries belong in GitHub Release assets.

## Project status

The Windows desktop release and an Android debug APK are available from GitHub Releases. Both platform source trees are published here. The Android APK is a debug build; test it before wider distribution.

## Disclaimer

GradeTracker is an independent, unofficial project. It is not affiliated with, endorsed by, or operated by Gosuslugi or the My School service. Available data and attachment access depend on the service and the signed-in account.
