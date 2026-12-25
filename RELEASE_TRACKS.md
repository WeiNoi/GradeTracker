# Release tracks

This repository maintains two independently versioned applications.

## Windows / PC

- Development branch: [`pc`](https://github.com/WeiNoi/GradeTracker/tree/pc)
- Current release: **0.9.2**
- Download: [GradeTracker.exe](https://github.com/WeiNoi/GradeTracker/releases/tag/0.9.2)
- Release asset: `GradeTracker.exe`
- Future release tags: `pc-X.Y.Z`

## Android

- Development branch: [`android`](https://github.com/WeiNoi/GradeTracker/tree/android)
- Latest published release: **0.9.5**
- Release: [android-0.9.5](https://github.com/WeiNoi/GradeTracker/releases/tag/android-0.9.5)
- APK: [MoiZnaniya-debug.apk](https://github.com/WeiNoi/GradeTracker/releases/download/android-0.9.5/MoiZnaniya-debug.apk)
- Version code: **9**
- Future release tags: `android-X.Y.Z`

### 0.9.5 highlights

- Full-screen interactive chart with zoom, pinch zoom, horizontal panning and point details.
- Improved chart colors and readability.
- New Discord-inspired gray theme alongside dark and light.
- Redesigned update dialog with formatted release notes.
- Kotlin compilation fix and retained safe-area handling.

The 0.9.5 APK is published. The `android` branch source snapshot is still at 0.9.4 and needs to be synchronized with the 0.9.5 project package separately; the release tag currently points to the existing branch commit. Do not assume the branch source contains all 0.9.5 changes until that synchronization is completed.

## Historical versions

The [`Old_Versions/`](Old_Versions/) folder lists source ZIP downloads for older releases. Android 0.9.4 is retained there as the previous version.

## Release rules

GitHub Releases belong to the repository, not to an individual branch, and tag names must be unique. The existing unprefixed `0.9.2` release is retained as the shared historical baseline. New platform releases must use their prefixes:

- Windows: `pc-X.Y.Z`
- Android: `android-X.Y.Z`

The Android in-app updater scans stable releases and accepts only `android-X.Y.Z` tags that contain `MoiZnaniya-debug.apk` and a SHA-256 asset digest. It ignores PC releases, drafts, prereleases, and the legacy unprefixed `0.9.2` release.

Do not upload an APK built with a different signing key if it is intended to update an existing installation. Android requires the package ID and signing certificate to match.
