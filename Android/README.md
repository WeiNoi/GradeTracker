# Android application

The Android app is written in Kotlin. Its interface is a local WebView dashboard backed by SQLite, while authentication and diary access use the signed-in WebView session.

## Source

The complete Android Studio project is in [AndroidProject/](AndroidProject/). Open that exact folder in Android Studio; do not open the outer Android/ documentation folder.

The project includes the Gradle Wrapper, Kotlin sources, WebView dashboard, Android manifest, app resources, and build configuration.

## Requirements

- Android Studio with Android SDK Platform 35.
- JDK 17.
- Gradle 8.9 (downloaded by the included Gradle Wrapper).
- Android 6.0 (API 23) or newer for a device or emulator.

## Build

On Windows:

1. Open Android/AndroidProject in Android Studio and allow Gradle sync to finish.
2. Install Android SDK Platform 35 if prompted.
3. Run build_apk.bat from the project folder, or run gradlew.bat --no-daemon --console=plain clean :app:assembleDebug.

On macOS or Linux, run ./gradlew --no-daemon --console=plain clean :app:assembleDebug.

The debug APK is written to app/build/outputs/apk/debug/app-debug.apk.

## Application details

- Application ID: ru.schoolmarks.mobile (debug application ID: ru.schoolmarks.mobile.debug).
- Version: 0.9.3 (version code 7; debug build adds the -debug version suffix).
- Minimum Android version: 6.0 (API 23).
- Target Android SDK: 35.
- Java/Kotlin bytecode target: 17.

## Included functionality

The Android app includes grade and homework views, search and filters, analytics and performance charts, attachment opening and downloading, diary sign-in through WebView, JSON/HAR import, CSV export, dark and light themes, optional PIN protection, automatic refresh, and local SQLite storage.

A successful diary refresh replaces the active local grades-and-homework snapshot atomically. The app does not maintain separate local profiles for different diary accounts. An incomplete refresh leaves the previous complete snapshot in place. Android and Windows maintain separate local databases; there is no automatic cross-device data synchronization.

## GitHub auto-updates

- The app checks GitHub when the main activity resumes, but makes no API request more often than once every five minutes.
- It accepts only stable releases with tags in the format android-X.Y.Z that include MoiZnaniya-debug.apk. PC releases and the legacy unprefixed 0.9.2 tag are ignored.
- Only a newer semantic version is offered. Drafts and prereleases are ignored.
- The updater downloads MoiZnaniya-debug.apk from the release, verifies the declared byte size and SHA-256 digest, and then opens Android's package installer.
- Android may ask the user to allow app installs from this source. The final installation still requires confirmation in Android's installer.
- An update can be installed over the current app only when the package ID and signing certificate match. Debug APKs built with different local debug keystores may not update over one another.
- A failed network check does not block the app from opening.

## Release status

The currently published 0.9.2 release is the baseline. This source changes the Android app to 0.9.3; publish the matching MoiZnaniya-debug.apk asset with a 0.9.3 release after building and testing it. The Android APK remains a debug build intended for testing, not a production-signed release package.
