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
- Prepared version: **0.9.5** (version code 9)
- Last published release: [android-0.9.4](https://github.com/WeiNoi/GradeTracker/releases/tag/android-0.9.4)
- 0.9.5 APK publication: pending a verified build and matching release asset
- Release asset name: `MoiZnaniya-debug.apk`
- Future release tags: `android-X.Y.Z`

The Android 0.9.5 update adds a full-screen interactive chart with zoom and panning, chart readability improvements, a third gray theme, and a redesigned update dialog. The Android branch currently contains the 0.9.4 source snapshot; it must be synchronized with the verified 0.9.5 source before the repository can be considered fully updated to 0.9.5.

## Historical versions

The [`Old_Versions/`](Old_Versions/) folder contains direct ZIP download links for historical source snapshots:

- 0.9.2 — original shared baseline.
- Android 0.9.3 — previous Android release.
- Android 0.9.4 — previous Android release; archived after preparation of 0.9.5.

The links point to GitHub-generated source archives for the exact tags, so the contents remain tied to the historical commits.

## Release rules

GitHub Releases belong to the repository, not to an individual branch, and tag names must be unique. The existing unprefixed `0.9.2` release is retained as the shared historical baseline. New platform releases must use their prefixes:

- Windows: `pc-X.Y.Z`
- Android: `android-X.Y.Z`

The Android in-app updater scans stable releases and accepts only `android-X.Y.Z` tags that contain `MoiZnaniya-debug.apk` and a SHA-256 asset digest. It ignores PC releases, drafts, prereleases, and the legacy unprefixed `0.9.2` release.

Do not upload an APK built with a different signing key if it is intended to update an existing installation. Android requires the package ID and signing certificate to match.
