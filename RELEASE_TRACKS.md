# Release tracks

This repository contains two independently versioned application tracks.

## Windows / PC

- Development branch: `pc`
- Baseline: `0.9.2`
- Future release tags: `pc-X.Y.Z`
- Release asset: `GradeTracker.exe`

## Android

- Development branch: `android`
- Current source version: `0.9.3`
- Future release tags: `android-X.Y.Z`
- Release asset: `MoiZnaniya-debug.apk`

## GitHub release rules

GitHub Releases belong to the repository, not to an individual branch, and tag names must be unique. The existing unprefixed `0.9.2` release is retained as the shared historical baseline. New PC and Android releases must use their platform prefixes so the two version tracks do not collide.

The Android in-app updater scans stable releases and accepts only `android-X.Y.Z` tags that contain `MoiZnaniya-debug.apk` with a SHA-256 asset digest. It ignores PC releases, drafts, prereleases, and the legacy unprefixed `0.9.2` release.

Do not upload an APK built from a different signing key if it is intended to update an existing installation. Android requires the package ID and signing certificate to match.
