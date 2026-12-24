# Android application

The Android app is written in Kotlin. Its interface is a local WebView dashboard backed by SQLite, while authentication and diary access use the signed-in WebView session.

## Source

The complete Android Studio project is in [`AndroidProject/`](AndroidProject/). Open that exact folder in Android Studio; do not open the outer `Android/` documentation folder.

The project includes the Gradle Wrapper, Kotlin sources, WebView dashboard, Android manifest, app resources, and build configuration.

## Requirements

- Android Studio with Android SDK Platform 35.
- JDK 17.
- Gradle 8.9 (downloaded by the included Gradle Wrapper).
- Android 6.0 (API 23) or newer for a device or emulator.

## Build

On Windows:

1. Open `Android/AndroidProject` in Android Studio and allow Gradle sync to finish.
2. Install Android SDK Platform 35 if prompted.
3. Run `build_apk.bat` from the project folder, or run `gradlew.bat --no-daemon --console=plain clean :app:assembleDebug`.

On macOS or Linux, run `./gradlew --no-daemon --console=plain clean :app:assembleDebug`.

The debug APK is written to `app/build/outputs/apk/debug/app-debug.apk`.

## Application details

- Application ID: `ru.schoolmarks.mobile`
- Version: `1.4.0-android-fix34` (version code 6)
- Minimum Android version: 6.0 (API 23)
- Target Android SDK: 35
- Java/Kotlin bytecode target: 17

## Included functionality

The Android app includes grade and homework views, search and filters, analytics and performance charts, attachment opening and downloading, diary sign-in through WebView, JSON/HAR import, CSV export, dark and light themes, optional PIN protection, automatic refresh, and local SQLite storage.

A successful diary refresh replaces the active local grades-and-homework snapshot atomically. The app does not maintain separate local profiles for different diary accounts. An incomplete refresh leaves the previous complete snapshot in place. Android and Windows maintain separate local databases; there is no automatic cross-device data synchronization.

## Release status

The latest GitHub release includes `MoiZnaniya-debug.apk`. It is a debug build for testing, not a production-signed release package. Before publishing a production build, test sign-in, back navigation, immersive mode, attachment handling, import/export, theme switching, analytics, and replacement of the local snapshot after a successful refresh.
