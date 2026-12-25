# Windows application

The Windows desktop client is written in Python and PySide6. It connects to the diary through an installed browser and stores its working data locally in SQLite.

## Download

**Current version:** 0.9.2. Windows development is maintained in the [pc branch](https://github.com/WeiNoi/GradeTracker/tree/pc). The current executable is available from the [0.9.2 release](https://github.com/WeiNoi/GradeTracker/releases/download/0.9.2/GradeTracker.exe).


For normal use, download `GradeTracker.exe` from the [latest GitHub release](https://github.com/WeiNoi/GradeTracker/releases/latest). The executable is self-contained; Python and Qt do not need to be installed separately.

## Run from source

Requirements:

- Windows 10 or 11, 64-bit.
- Python 3.10 or newer, 64-bit.

Install the packages listed in `requirements.txt`, then run `python main.py`. To build the distributable executable, run `build_exe.bat`. The script creates a local virtual environment, checks the Python sources, installs dependencies, and invokes PyInstaller using `GradeTracker.spec`. The output is written to `dist/GradeTracker.exe`.

## Application data

Local data is stored in `%LOCALAPPDATA%\SchoolMarks`. This includes the SQLite databases, settings, temporary refresh data, and browser profiles created by the application. Back up this folder before removing local application data.

The optional PIN protects access to the application interface; it does not encrypt the database or browser profile.

## Source layout

- `main.py` — application entry point.
- `qt_main.py` — interface and application logic.
- `browser_connector.py` — browser connection and diary response capture.
- `grade_core.py`, `homework_core.py` — grade and homework storage and processing.
- `download_core.py` — attachment handling.
- `performance_core.py`, `search_core.py` — analytics and search helpers.
- `refresh_core.py` — staged refresh and safe local snapshot replacement.

The application is independent and unofficial. Access to diary data depends on the service and the signed-in account.
