# GradeTracker

GradeTracker is an independent project with separate desktop and Android applications for viewing grades and homework from the Gosuslugi My School diary.

## Downloads

### Windows

Download **GradeTracker.exe** from the [latest release](https://github.com/WeiNoi/GradeTracker/releases/latest). The executable is self-contained; Python and Qt do not need to be installed separately.

### Android

The Android application is currently distributed as source code. Open the Android project in Android Studio and build the `app` module. See [`Android/README.md`](Android/README.md) for requirements and build steps. A ready-to-install APK is not attached to the latest release yet.

## Platforms

| Platform | Technology | Source |
| --- | --- | --- |
| Windows | Python, PySide6, SQLite, browser automation | [`Windows/`](Windows/) |
| Android | Kotlin, Android WebView, SQLite | [`Android/SourceProject.zip`](Android/SourceProject.zip) |

The applications are maintained in one repository but have separate platform-specific implementations and local databases. They both connect to the diary service independently; local data is not automatically synchronized between a Windows PC and an Android device.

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
- **Android:** open the extracted Android Studio project from [`Android/SourceProject.zip`](Android/SourceProject.zip). Requirements and commands are documented in [`Android/README.md`](Android/README.md).

Generated executables, APKs, databases, logs, caches, signing keys, and build output are intentionally kept out of the source tree. Release binaries belong in GitHub Release assets.

## Project status

The Windows desktop release is available. Android source has been added for review and local builds; an Android release build still needs device-level verification before distribution.

## Disclaimer

GradeTracker is an independent, unofficial project. It is not affiliated with, endorsed by, or operated by Gosuslugi or the My School service. Available data and attachment access depend on the service and the signed-in account.
