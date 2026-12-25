# Android application

The Android edition of GradeTracker is a Kotlin application with a local WebView dashboard and SQLite storage. It connects to the Gosuslugi My School diary through an authenticated WebView session.

**Latest release:** 0.9.6  
**Minimum Android version:** Android 6.0 (API 23)  
**Target SDK:** 35

## Download

[Download MoiZnaniya-debug.apk (0.9.6)](https://github.com/WeiNoi/GradeTracker/releases/download/android-0.9.6/MoiZnaniya-debug.apk).

See the [0.9.6 release notes](https://github.com/WeiNoi/GradeTracker/releases/tag/android-0.9.6).

This is a debug build intended for testing, not a production-signed release package.

## Source branch

The maintained Android source is in the [`android` branch](https://github.com/WeiNoi/GradeTracker/tree/android), under `Android/AndroidProject/`. Open that project directory in Android Studio.

**Source synchronization note:** the `android-0.9.5` and `android-0.9.6` tags currently point to the same Git commit. The tagged source snapshot is therefore not verified to contain all changes included in the 0.9.6 APK. Use the published release APK for the 0.9.6 installation.

## Features

- Grades grouped by subject and date, with search and filters.
- Homework lists, task details, and attachment handling.
- Average and weighted-average statistics, subject summaries, and performance charts.
- Diary sign-in through an authenticated WebView session.
- JSON/HAR import and CSV export.
- Dark, gray and light themes.
- Optional PIN protection and automatic refresh.
- Local SQLite storage with atomic replacement of the active grades-and-homework snapshot after a successful refresh.

## Android 0.9.6 changes

- Added explicit selection between Dark, Gray, and Light themes.
- Added pinch-to-zoom, panning, and smooth scaling for charts.
- Added an integrated viewer for PDF, PNG, JPG, and JPEG attachments.
- Added zooming and panning for images.
- Added PDF page navigation and scrolling.
- Supported attachments can be opened directly from grades, subjects, and other entries.

## GitHub auto-updates

The Android in-app updater is connected to the public `WeiNoi/GradeTracker` GitHub repository.

- Checks for updates when the main activity resumes.
- Makes no GitHub API request more often than once every five minutes.
- Accepts only stable releases tagged `android-X.Y.Z` that contain `MoiZnaniya-debug.apk`.
- Ignores Windows releases, drafts, prereleases, and the legacy unprefixed `0.9.2` release.
- Downloads the APK and verifies its declared file size and SHA-256 digest.
- Opens Android's system package installer after verification.

Android may ask the user to allow app installs from this source. The final installation must be confirmed in Android's installer. A successful in-place update also requires the same application ID and signing certificate as the installed app.

The updater does not block normal app startup if GitHub is unavailable.

## Build from source

Requirements:

- Android Studio with Android SDK Platform 35.
- JDK 21.
- Gradle 8.9 (downloaded by the included Gradle Wrapper).

On Windows, run `build_apk.bat` from the project directory, or run:

```bat
gradlew.bat --no-daemon --console=plain clean :app:assembleDebug
```

The debug APK is written to `app/build/outputs/apk/debug/app-debug.apk`.

See the `android` branch for the committed Gradle configuration and Android source. See the source synchronization note above before treating the tagged snapshot as the 0.9.6 source.

## Data and privacy

The app works with one active diary at a time. It does not maintain separate local profiles for different diary accounts. An incomplete refresh leaves the previous complete snapshot in place. Android and Windows maintain separate local databases; there is no automatic cross-device data synchronization.

The optional PIN protects the application interface; it does not encrypt the local database or the WebView session.

## Disclaimer

Moi Znaniya is an independent, unofficial application. It is not affiliated with, endorsed by, or operated by Gosuslugi or the My School service. Data and attachment availability depend on the service and the signed-in account.
