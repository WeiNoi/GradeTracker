# Android application

The Android app is written in Kotlin. Its interface is a local WebView dashboard backed by SQLite, while authentication and diary access use the signed-in WebView session.

## Download

The latest GitHub release includes `MoiZnaniya-debug.apk`. This is a debug build for testing, not a production-signed release package.

## Requirements

- Android Studio with Android SDK Platform 35.
- JDK 17.
- Gradle 8.9.
- Android 6.0 (API 23) or newer for a device or emulator.

## Source and build status

The Android source archive has been prepared, but it is not included in this repository revision yet. Consequently, the app cannot currently be built from a clone of this repository. A production-signed APK is not published yet.

Once the source package is added, open its `AndroidProject` folder in Android Studio and allow the Gradle sync to finish. On Windows, the included `build_apk.bat` runs `gradlew.bat --no-daemon --console=plain clean :app:assembleDebug`. On macOS/Linux, run `./gradlew :app:assembleDebug`. The debug APK is written to `app/build/outputs/apk/debug/app-debug.apk`.

The app ID is `ru.schoolmarks.mobile`. The project targets Android SDK 35 and supports API 23 or newer.

## Included functionality

The prepared Android source includes grade and homework views, search and filters, analytics and performance charts, attachment opening and downloading, diary sign-in through WebView, JSON/HAR import, CSV export, dark and light themes, optional PIN protection, automatic refresh, and local SQLite storage.

A successful diary refresh replaces the active local grades-and-homework snapshot atomically. The app does not maintain separate local profiles for different diary accounts. An incomplete refresh leaves the previous complete snapshot in place. Android and Windows maintain separate local databases; there is no automatic cross-device data synchronization.

## Verification status

The prepared archive contains source and build configuration only; it does not contain an APK. Android SDK Platform 35 was not available in the preparation environment, so a clean Gradle build and device-level checks could not be completed there. Before publishing a production APK, test sign-in, back navigation, immersive mode, attachment handling, import/export, theme switching, analytics, and replacement of the local snapshot after a successful refresh.
