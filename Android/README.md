# Android application

The Android app is written in Kotlin. Its interface is a local WebView dashboard backed by SQLite, while authentication and diary access use the signed-in WebView session.

## Requirements

- Android Studio with Android SDK Platform 35.
- JDK 17.
- Gradle 8.9, downloaded automatically by the included Gradle Wrapper.
- Android 6.0 (API 23) or newer for a device or emulator.

## Build

1. Download and extract [`SourceProject.zip`](SourceProject.zip).
2. Open the extracted `AndroidProject` folder in Android Studio.
3. Allow the Gradle sync to finish.
4. On Windows, run `build_apk.bat` or `gradlew.bat :app:assembleDebug`. On macOS/Linux, run `./gradlew :app:assembleDebug`.
5. The debug APK is written to `app/build/outputs/apk/debug/app-debug.apk`.

The app ID is `ru.schoolmarks.mobile`. Debug builds use the `.debug` application ID suffix and can be installed alongside a release build.

## Included functionality

The Android app includes grade and homework views, search and filters, analytics and performance charts, attachment opening and downloading, diary sign-in through WebView, JSON/HAR import, CSV export, dark and light themes, optional PIN protection, automatic refresh, and local SQLite storage.

A successful diary refresh replaces the active local grades-and-homework snapshot atomically. The app does not maintain separate local profiles for different diary accounts. An incomplete refresh leaves the previous complete snapshot in place. Android and Windows maintain separate local databases; there is no automatic cross-device data synchronization.

## Verification status

The archive contains source and build configuration only; it does not contain an APK. Android SDK Platform 35 was not available in the preparation environment, so a clean Gradle build and device-level checks could not be completed there. Before publishing an APK, test sign-in, back navigation, immersive mode, attachment handling, import/export, theme switching, analytics, and replacement of the local snapshot after a successful refresh.
