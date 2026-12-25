# GradeTracker Android project

**Current version: 0.9.4 (version code 8).**

Open this directory in Android Studio. The project uses the included Gradle Wrapper and requires JDK 17 and Android SDK Platform 35.

On Windows, run `build_apk.bat` to build the debug APK. On macOS or Linux, run `./gradlew --no-daemon --console=plain clean :app:assembleDebug`.

The APK is generated at `app/build/outputs/apk/debug/app-debug.apk`. For GitHub Releases, the uploaded asset must be named `MoiZnaniya-debug.apk` so the in-app updater can find it.

Build output, IDE metadata, local SDK settings, signing keys, and generated packages are excluded by `.gitignore`.

## Version 0.9.4 changes

- Added safe-area handling for system bars and display cutouts.
- Added intermediate chart markers at 2.5, 3.5, and 4.5.
- Added average labels to the middle and final chart points.
- Simplified the update-checking text in settings.
- Updated the app version to 0.9.4 / version code 8.
