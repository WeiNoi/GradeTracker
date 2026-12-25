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
- Latest published release: **0.9.6**
- Release: [android-0.9.6](https://github.com/WeiNoi/GradeTracker/releases/tag/android-0.9.6)
- APK: [MoiZnaniya-debug.apk](https://github.com/WeiNoi/GradeTracker/releases/download/android-0.9.6/MoiZnaniya-debug.apk)
- Future release tags: `android-X.Y.Z`

### 0.9.6 highlights

- Explicit selection between Dark, Gray, and Light themes.
- Pinch-to-zoom, panning, and smooth scaling for charts.
- Built-in viewer for PDF, PNG, JPG, and JPEG attachments.
- Image zoom and pan, plus PDF page navigation and scrolling.
- Open supported attachments directly from grades, subjects, and other entries.

See the [0.9.6 release page](https://github.com/WeiNoi/GradeTracker/releases/tag/android-0.9.6) for the complete notes and APK.

### Source snapshot note

The tags `android-0.9.5` and `android-0.9.6` currently resolve to the same Git commit. Therefore, the repository snapshot attached to the 0.9.6 tag is not a verified representation of all changes described in the 0.9.6 release. The published APK is the current Android distribution; source synchronization remains separate.

## Historical versions

The [`Old_Versions/`](Old_Versions/) folder lists GitHub-generated ZIP archives for historical source snapshots. Android 0.9.5 is now archived there as the previous Android release; 0.9.4 and earlier snapshots remain available as well.

## Release rules

GitHub Releases belong to the repository, not to an individual branch, and tag names must be unique. The existing unprefixed `0.9.2` release is retained as the shared historical baseline. New platform releases must use their prefixes:

- Windows: `pc-X.Y.Z`
- Android: `android-X.Y.Z`

The Android in-app updater scans stable releases and accepts only `android-X.Y.Z` tags that contain `MoiZnaniya-debug.apk` and a SHA-256 asset digest. It ignores PC releases, drafts, prereleases, and the legacy unprefixed `0.9.2` release.

Do not upload an APK built with a different signing key if it is intended to update an existing installation. Android requires the package ID and signing certificate to match.
