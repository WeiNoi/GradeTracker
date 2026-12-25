# GradeTracker for Windows

A Windows desktop application for viewing grades, homework, and study performance from the Gosuslugi My School diary.

**Current version:** 0.9.2  
**Supported platforms:** Windows 10 and Windows 11 (64-bit)

## Download

Download **[GradeTracker.exe](https://github.com/WeiNoi/GradeTracker/releases/download/0.9.2/GradeTracker.exe)** from the Windows 0.9.2 release.

The executable is self-contained. Python, Qt, and other runtimes do not need to be installed separately.

## Features

- View grades grouped by date and subject.
- Search grades by subject, topic, or work type.
- See average and weighted-average results, subject statistics, and performance charts.
- Choose a chart period: week, month, quarter, or year.
- View homework with filters for all tasks, today, tomorrow, and the next week.
- Open homework details and available attachments.
- Refresh grades and homework in one operation.
- Use either the dark or light theme.
- Enable an optional PIN screen and automatic refresh.
- Import supported diary data and export grades to CSV.

## First launch

1. Download `GradeTracker.exe`.
2. Run the file.
3. Choose an installed browser and sign in to the diary when it opens.
4. Return to the app and refresh your data.

GradeTracker uses an installed browser session. It does not include a built-in browser or provide access to diary content without signing in.

Supported browsers include Yandex Browser, Google Chrome, Microsoft Edge, Firefox, Opera, and Opera GX.

## Local data

The application stores its data in:

`%LOCALAPPDATA%\\SchoolMarks`

This folder contains the local SQLite databases, settings, temporary refresh data, and browser profiles created for the app. Back it up before reinstalling Windows or removing application data.

The optional PIN protects access to the application screen. It does **not** encrypt the database files or browser profile.

## Building from source

Requirements:

- Windows 10/11, 64-bit.
- Python 3.10 or newer, 64-bit.

Run `build_exe.bat`. The script creates a local virtual environment, installs the packages from `requirements.txt`, checks the Python files, and builds the executable with PyInstaller. The result is written to `dist\\GradeTracker.exe`.

The PyInstaller configuration is in `GradeTracker.spec`. Build output and logs are not part of the source tree.

## Project files

The Python modules are kept in the repository root because the application imports them directly:

- `main.py` — application entry point.
- `qt_main.py` — Qt interface and application logic.
- `browser_connector.py` — browser connection and diary response capture.
- `grade_core.py` — grade parsing and local grade database.
- `homework_core.py` — homework and attachment data.
- `download_core.py` — attachment download handling.
- `performance_core.py` — analytics and chart data.
- `refresh_core.py` — safe replacement of local grade snapshots.
- `search_core.py` — search indexing.

## Release track

Windows development takes place in the [`pc` branch](https://github.com/WeiNoi/GradeTracker/tree/pc). Future Windows releases use tags in the format `pc-X.Y.Z` and include `GradeTracker.exe`. Android has its own independent [`android` branch](https://github.com/WeiNoi/GradeTracker/tree/android).

## Disclaimer

GradeTracker is an independent, unofficial project. It is not affiliated with or endorsed by Gosuslugi or the My School service. Availability of diary data and attachments depends on the service and the signed-in account.
