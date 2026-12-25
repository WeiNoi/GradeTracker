# GradeTracker

GradeTracker (Мои знания) is an independent desktop and Android application for viewing grades, homework, and study performance from the Gosuslugi My School diary.

## Current downloads

| Platform | Latest version | Download |
| --- | --- | --- |
| Windows / PC | 0.9.2 | [GradeTracker.exe](https://github.com/WeiNoi/GradeTracker/releases/tag/0.9.2) |
| Android | 0.9.5 (prepared) | APK publication pending a verified 0.9.5 build |

The Windows executable is self-contained; Python and Qt do not need to be installed separately.

Android 0.9.5 adds an expanded interactive chart view, improved chart styling, a Discord-inspired gray theme alongside dark and light themes, and a redesigned update notification dialog. The 0.9.5 source package has been prepared, but its APK has not yet been verified for publication. The last published Android APK remains [version 0.9.4](https://github.com/WeiNoi/GradeTracker/releases/tag/android-0.9.4).

## Repository structure

| Branch / folder | Purpose |
| --- | --- |
| [`pc`](https://github.com/WeiNoi/GradeTracker/tree/pc) | Windows desktop source; current release baseline 0.9.2 |
| [`android`](https://github.com/WeiNoi/GradeTracker/tree/android) | Android Studio project; published source snapshot currently 0.9.4 |
| `main` | Repository landing page and shared documentation |
| [`Old_Versions/`](Old_Versions/) | Download links for historical source ZIP snapshots |

Open the Android Studio project from the `android` branch at `Android/AndroidProject/`. Windows source files are maintained in the `pc` branch. The platform branches are the authoritative source trees; the `main` branch is used for repository-level documentation.

## Features

- Grades grouped by subject and date, with search and filters.
- Homework lists, task details, and attachment handling.
- Average and weighted-average statistics, subject summaries, and performance charts.
- Dark, gray and light themes on the prepared Android 0.9.5 version.
- Optional PIN protection and automatic refresh.
- Import of supported diary JSON/HAR data and CSV export.
- Browser-based authentication on Windows and an authenticated WebView session on Android.

Feature availability can differ slightly between platforms. See the platform-specific documentation for implementation details.

## Data and synchronization

Each platform keeps its own local data. A diary refresh targets one active diary at a time. A completed refresh replaces the local grades and homework snapshot as a single operation; incomplete or failed refreshes must not leave a mixed snapshot. Import is a separate operation and merges records by their local keys.

The Windows and Android applications maintain separate local databases. They do not automatically synchronize data between devices.

The optional PIN protects the application interface; it does not encrypt the local database or browser/WebView session.

## Release versioning

GitHub Releases belong to the repository, not to an individual branch, so platform-specific tags keep the two release tracks separate:

- Windows releases use tags in the format `pc-X.Y.Z` and include `GradeTracker.exe`.
- Android releases use tags in the format `android-X.Y.Z` and include `MoiZnaniya-debug.apk`.

The existing unprefixed `0.9.2` release is retained as the historical baseline. The Android updater only considers stable `android-X.Y.Z` releases, so Windows releases cannot be mistaken for Android updates.

See [RELEASE_TRACKS.md](RELEASE_TRACKS.md) for the release conventions and [Old_Versions/](Old_Versions/) for historical ZIP downloads.

## Disclaimer

GradeTracker is an independent, unofficial project. It is not affiliated with, endorsed by, or operated by Gosuslugi or the My School service. Available data and attachment access depend on the service and the signed-in account.
