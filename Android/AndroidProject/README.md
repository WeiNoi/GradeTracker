# GradeTracker Android project

Open this directory in Android Studio. The project uses the included Gradle Wrapper and requires JDK 17 and Android SDK Platform 35.

On Windows, run `build_apk.bat` to build the debug APK. On macOS or Linux, run `./gradlew --no-daemon --console=plain clean :app:assembleDebug`.

The APK is generated at `app/build/outputs/apk/debug/app-debug.apk`. Build output, IDE metadata, local SDK settings, signing keys, and generated packages are excluded by `.gitignore`.
