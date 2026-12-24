# GradeTracker

GradeTracker is an independent project with separate desktop and Android applications for viewing grades and homework from the Gosuslugi My School diary.

## Downloads

### Windows

Download **GradeTracker.exe** from the [latest release](https://github.com/WeiNoi/GradeTracker/releases/latest). The executable is self-contained; Python and Qt do not need to be installed separately.

### Android

A debug APK, **MoiZnaniya-debug.apk**, is attached to the [latest release](https://github.com/WeiNoi/GradeTracker/releases/latest). It is intended for testing and is not a production-signed release build. Android source publication is still pending.

## Platforms

| Platform | Technology | Source / documentation |
| --- | --- | --- |
| Windows | Python, PySide6, SQLite, browser automation | [`Windows/`](Windows/) |
| Android | Kotlin, Android WebView, SQLite | [Build notes](Android/README.md) |

The applications have separate platform-specific implementations and local databases. They both connect to the diary service independently; local data is not automatically synchronized between a Windows PC and an Android device.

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

- **Windows:** use [`Windows/build_exe.bat`](Windows/build_exe.bat). Requirements and details are documented in [`Windows/README.md`](Windows/README.md).
- **Android:** the Android project uses Kotlin, Gradle, and Android Studio. See [`Android/README.md`](Android/README.md) for requirements. The Android source package is not included in this repository revision yet.

Generated executables, APKs, databases, logs, caches, signing keys, and build output are intentionally kept out of the source tree. Release binaries belong in GitHub Release assets.

## Project status

The Windows desktop release is available. An Android debug APK is available from the latest release; the Android source package and a production-signed Android build have not yet been published here.

## Disclaimer

GradeTracker is an independent, unofficial project. It is not affiliated with, endorsed by, or operated by Gosuslugi or the My School service. Available data and attachment access depend on the service and the signed-in account.
