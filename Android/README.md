# Android application

The Android edition of GradeTracker is a Kotlin application with a local WebView dashboard and SQLite storage. It connects to the Gosuslugi My School diary through an authenticated WebView session.

**Prepared Android version:** 0.9.5  
**Version code:** 9  
**Last published APK:** 0.9.4  
**Minimum Android version:** Android 6.0 (API 23)  
**Target SDK:** 35

## Download

The latest published package is [MoiZnaniya-debug.apk (0.9.4)](https://github.com/WeiNoi/GradeTracker/releases/download/android-0.9.4/MoiZnaniya-debug.apk).

Android 0.9.5 is prepared, but its APK has not yet passed the final build verification and is not published. Do not treat the 0.9.4 APK as the 0.9.5 build.

This is a debug build intended for testing, not a production-signed release package.

## Source branch

The maintained Android source is in the [`android` branch](https://github.com/WeiNoi/GradeTracker/tree/android), under `Android/AndroidProject/`. Open that project directory in Android Studio.

The currently committed source snapshot is 0.9.4. The corrected 0.9.5 source package must be synchronized to this branch after its build is verified.

## Features

- Grades grouped by subject and date, with search and filters.
- Homework lists, task details, and attachment handling.
- Average and weighted-average statistics, subject summaries, and performance charts.
- Diary sign-in through an authenticated WebView session.
- JSON/HAR import and CSV export.
- Dark and light themes; the prepared 0.9.5 version adds a Discord-inspired gray theme.
- Optional PIN protection and automatic refresh.
- Local SQLite storage with atomic replacement of the active grades-and-homework snapshot after a successful refresh.

## Android 0.9.5 changes

- Full-screen interactive chart with zoom controls, pinch zoom, horizontal panning, and point details.
- Improved chart colors, contrast, and readability.
- Added a gray theme between the dark and light themes.
- Redesigned the update notification dialog with formatted release notes.
- Fixed Kotlin compilation errors in the update dialog implementation.
- Retained safe-area handling for devices with display cutouts.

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

See the `android` branch for the committed Gradle configuration, application version, and complete Android source.

## Data and privacy

The app works with one active diary at a time. It does not maintain separate local profiles for different diary accounts. An incomplete refresh leaves the previous complete snapshot in place. Android and Windows maintain separate local databases; there is no automatic cross-device data synchronization.

The optional PIN protects the application interface; it does not encrypt the local database or the WebView session.

## Disclaimer

Moi Znaniya is an independent, unofficial application. It is not affiliated with, endorsed by, or operated by Gosuslugi or the My School service. Data and attachment availability depend on the service and the signed-in account.
