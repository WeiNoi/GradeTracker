# Moi Znaniya for Android

The Android edition of GradeTracker is a Kotlin application with a local WebView dashboard and SQLite storage. It connects to the Gosuslugi My School diary through an authenticated WebView session.

**Current version:** 0.9.3  
**Version code:** 7  
**Minimum Android version:** Android 6.0 (API 23)  
**Target SDK:** 35

## Download

Download **[MoiZnaniya-debug.apk](https://github.com/WeiNoi/GradeTracker/releases/download/android-0.9.3/MoiZnaniya-debug.apk)** from the Android 0.9.3 release.

This is a debug build intended for testing, not a production-signed release package.

## Features

- Grades grouped by subject and date, with search and filters.
- Homework lists, task details, and attachment handling.
- Average and weighted-average statistics, subject summaries, and performance charts.
- Diary sign-in through an authenticated WebView session.
- JSON/HAR import and CSV export.
- Dark and light themes.
- Optional PIN protection and automatic refresh.
- Local SQLite storage with atomic replacement of the active grades-and-homework snapshot after a successful refresh.

## GitHub auto-updates

Android 0.9.3 includes an in-app updater connected to the public `WeiNoi/GradeTracker` GitHub repository.

- Checks for updates when the main activity resumes.
- Makes no GitHub API request more often than once every five minutes.
- Accepts only stable releases tagged `android-X.Y.Z` that contain `MoiZnaniya-debug.apk`.
- Ignores Windows releases, drafts, prereleases, and the legacy unprefixed `0.9.2` release.
- Shows the available version and release notes before downloading.
- Downloads the APK and verifies its declared file size and SHA-256 digest.
- Opens Android's system package installer after verification.

Android may ask the user to allow app installs from this source. The final installation must be confirmed in Android's installer. A successful in-place update also requires the same application ID and signing certificate as the installed app.

The updater does not block normal app startup if GitHub is unavailable.

## Build from source

Open `Android/AndroidProject/` in Android Studio.

Requirements:

- Android Studio with Android SDK Platform 35.
- JDK 17.
- Gradle 8.9 (downloaded by the included Gradle Wrapper).

On Windows, run `build_apk.bat` from the project directory, or run:

```bat
gradlew.bat --no-daemon --console=plain clean :app:assembleDebug
```

On macOS or Linux, run:

```sh
./gradlew --no-daemon --console=plain clean :app:assembleDebug
```

The debug APK is written to `app/build/outputs/apk/debug/app-debug.apk`.

## Application details

- Application ID: `ru.schoolmarks.mobile`.
- Debug application ID: `ru.schoolmarks.mobile.debug`.
- Version: `0.9.3` (version code 7; debug builds add the `-debug` version suffix).
- Minimum Android version: Android 6.0 (API 23).
- Target Android SDK: 35.
- Java/Kotlin bytecode target: 17.

## Data and privacy

The app works with one active diary at a time. It does not maintain separate local profiles for different diary accounts. An incomplete refresh leaves the previous complete snapshot in place. Android and Windows maintain separate local databases; there is no automatic cross-device data synchronization.

The optional PIN protects the application interface; it does not encrypt the local database or the WebView session.

## Release track

Android development takes place in the [`android` branch](https://github.com/WeiNoi/GradeTracker/tree/android). Future Android releases use tags in the format `android-X.Y.Z` and include `MoiZnaniya-debug.apk`. The updater only checks this Android release track.

## Disclaimer

Moi Znaniya is an independent, unofficial application. It is not affiliated with, endorsed by, or operated by Gosuslugi or the My School service. Data and attachment availability depend on the service and the signed-in account.
