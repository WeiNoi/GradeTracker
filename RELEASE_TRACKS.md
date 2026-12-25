# Release tracks

This repository maintains two independently versioned applications.

## Windows / PC

- Development branch: [`pc`](https://github.com/WeiNoi/GradeTracker/tree/pc)
- Current baseline: **0.9.2**
- Current release: [0.9.2](https://github.com/WeiNoi/GradeTracker/releases/tag/0.9.2)
- Release asset: `GradeTracker.exe`
- Future release tags: `pc-X.Y.Z`

## Android

- Development branch: [`android`](https://github.com/WeiNoi/GradeTracker/tree/android)
- Current version: **0.9.3** (version code 7)
- Current release: [android-0.9.3](https://github.com/WeiNoi/GradeTracker/releases/tag/android-0.9.3)
- Release asset: `MoiZnaniya-debug.apk`
- Future release tags: `android-X.Y.Z`

## Release rules

GitHub Releases belong to the repository, not to an individual branch, and tag names must be unique. The existing unprefixed `0.9.2` release is retained as the shared historical baseline. New platform releases must use their prefixes:

- Windows: `pc-X.Y.Z`
- Android: `android-X.Y.Z`

The Android in-app updater scans stable releases and accepts only `android-X.Y.Z` tags that contain `MoiZnaniya-debug.apk` and a SHA-256 asset digest. It ignores PC releases, drafts, prereleases, and the legacy unprefixed `0.9.2` release.

Do not upload an APK built with a different signing key if it is intended to update an existing installation. Android requires the package ID and signing certificate to match.
