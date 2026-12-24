from __future__ import annotations

import base64
import json
import logging
import os
import queue
import re
import socket
import subprocess
import shutil
import threading
import time
import urllib.request
import hashlib
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from grade_core import iter_mark_objects
from homework_core import sanitize_lesson_objects, extract_material_context, extract_homework_source_payload, _safe_attachment_url


MARKS_URL = 'https://www.gosuslugi.ru/school/marks'
HOMEWORK_URL = 'https://www.gosuslugi.ru/school/homework'
DATAMART_HOST = 'www.gosuslugi.ru'
DATAMART_PATH = '/api/myschool/v1/datamart'
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
LOGGER = logging.getLogger(__name__)
SAFE_FIELDS = (
    'mark_value1', 'mark_value2', 'weight', 'subject_name', 'mark_date',
    'create_datetime', 'send_datetime', 'period_id', 'period_name',
    'period_description', 'work_type_description', 'work_type_code',
    'work_kind', 'work_name', 'topic', 'topic_name', 'theme', 'theme_name', 'lesson_topic', 'work_topic', 'lesson_name', 'lesson_title', 'topic_description', 'scale_description', 'scale_code',
)


class CaptureError(RuntimeError):
    pass


@dataclass(frozen=True)
class BrowserCandidate:
    name: str
    slug: str
    executable: Path
    protocol: str




def _unwrap_api_value(value: Any) -> Any:
    """Unwrap common FGIS {value: ...} DTO fields without inventing data."""
    current = value
    for _ in range(4):
        if not isinstance(current, dict):
            break
        next_value = None
        found = False
        lowered = {str(key).casefold(): item for key, item in current.items()}
        for key in ('value', 'text', 'label', 'name', 'description'):
            if key in lowered and lowered[key] not in (None, ''):
                next_value = lowered[key]
                found = True
                break
        if not found:
            break
        current = next_value
    return current


def sanitize_datamart_payload(parsed: Any) -> list[dict[str, Any]]:
    safe_rows: list[dict[str, Any]] = []
    for raw in iter_mark_objects(parsed):
        if not isinstance(raw, dict):
            continue
        lowered = {str(key).casefold(): value for key, value in raw.items()}
        subject = _unwrap_api_value(lowered.get('subject_name'))
        grade = _unwrap_api_value(lowered.get('mark_value1'))
        if subject in (None, '') or grade in (None, ''):
            continue
        row: dict[str, Any] = {}
        for field in SAFE_FIELDS:
            value = _unwrap_api_value(lowered.get(field))
            if value is not None and value != '':
                row[field] = value
        source_id = _unwrap_api_value(lowered.get('id') or lowered.get('marks_id'))
        if source_id not in (None, ''):
            # This stable key is derived only from an actual record ID supplied
            # by the portal. When it is absent, keep the row ID-free.
            row['_local_key'] = hashlib.sha256(
                ('mark:' + str(source_id)).encode('utf-8')
            ).hexdigest()
        safe_rows.append(row)
    return safe_rows


def is_datamart_response(url: str, method: str) -> bool:
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    return (
        method.upper() == 'POST'
        and (parsed.hostname or '').lower() == DATAMART_HOST
        and parsed.path.rstrip('/') == DATAMART_PATH
    )


def is_relevant_school_api_response(url: str, method: str) -> bool:
    """Capture JSON API responses that can carry the diary's linked materials.

    Materials and Homeworks_Materials are not guaranteed to be returned in the
    exact same POST /datamart response as the visible homework. Some diary builds
    fetch them through separate GET endpoints, so limiting capture to datamart
    silently drops the actual download URL.
    """
    if is_datamart_response(url, method):
        return True
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    host = (parsed.hostname or '').casefold().rstrip('.')
    path = parsed.path.casefold()
    school_host = host == 'gosuslugi.ru' or host.endswith('.gosuslugi.ru')
    school_route = path.startswith('/api/') or any(
        token in path for token in ('/school/', '/myschool/', '/homework', '/materials', '/datamart')
    )
    return (
        method.upper() in {'GET', 'POST'}
        and school_host
        and school_route
        and not any(part in path for part in ('/download/', '/file-content/', '/stream/'))
    )


def write_sanitized_capture(inbox: Path, rows: list[dict[str, Any]],
                            homework: list[dict[str, Any]] | None = None, *,
                            replace_grades: bool = False,
                            refresh_complete: bool = False,
                            refresh_session_id: str | None = None) -> Path:
    inbox.mkdir(parents=True, exist_ok=True)
    captured = datetime.now(timezone.utc).isoformat(timespec='seconds')
    payload = {'obj_type': 'student_marks', 'captured_at': captured, 'data': rows,
               'homework_data': homework or [],
               'replace_grades': bool(replace_grades),
               'refresh_complete': bool(refresh_complete),
               'refresh_session_id': refresh_session_id}
    encoded = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    digest = hashlib.sha256(encoded).hexdigest()[:12]
    filename = f'marks_{time.time_ns()}_{digest}.json'
    destination = inbox / filename
    temporary = inbox / (filename + '.tmp')
    temporary.write_bytes(encoded)
    os.replace(temporary, destination)
    return destination


def _registered_app_path(exe_name: str) -> Path | None:
    if os.name != 'nt':
        return None
    try:
        import winreg
        locations = (
            (winreg.HKEY_CURRENT_USER, rf'Software\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}'),
            (winreg.HKEY_LOCAL_MACHINE, rf'Software\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}'),
            (winreg.HKEY_LOCAL_MACHINE, rf'SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}'),
        )
        for hive, key_path in locations:
            try:
                with winreg.OpenKey(hive, key_path) as key:
                    value, _ = winreg.QueryValueEx(key, None)
                candidate = Path(os.path.expandvars(str(value).strip().strip('"')))
                if candidate.is_file():
                    return candidate
            except OSError:
                continue
    except Exception:
        LOGGER.debug('Не удалось проверить зарегистрированный путь браузера %s', exe_name, exc_info=True)
        return None
    return None


def _default_browser_hint() -> str:
    if os.name != 'nt':
        return ''
    try:
        import winreg
        key_path = r'Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice'
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            value, _ = winreg.QueryValueEx(key, 'ProgId')
        return str(value).casefold()
    except Exception:
        return ''


def discover_browsers() -> list[BrowserCandidate]:
    env = os.environ
    local = Path(env.get('LOCALAPPDATA', str(Path.home() / 'AppData' / 'Local')))
    pf = Path(env.get('ProgramW6432') or env.get('PROGRAMFILES') or r'C:\Program Files')
    pf86 = Path(env.get('PROGRAMFILES(X86)') or r'C:\Program Files (x86)')
    candidates: list[BrowserCandidate] = []
    opera_roots = (local / 'Programs/Opera', pf / 'Opera', pf86 / 'Opera')
    opera_gx_roots = (local / 'Programs/Opera GX', pf / 'Opera GX', pf86 / 'Opera GX')
    opera_paths = tuple(
        path for root in opera_roots
        for path in (root / 'opera.exe', *sorted(root.glob('*/opera.exe'), reverse=True))
    )
    opera_gx_paths = tuple(
        path for root in opera_gx_roots
        for path in (root / 'opera.exe', *sorted(root.glob('*/opera.exe'), reverse=True))
    )

    specs = [
        ('Yandex Browser', 'yandex', 'cdp', 'browser.exe', (
            local / 'Yandex/YandexBrowser/Application/browser.exe',
            pf / 'Yandex/YandexBrowser/Application/browser.exe',
            pf86 / 'Yandex/YandexBrowser/Application/browser.exe',
        )),
        ('Google Chrome', 'chrome', 'cdp', 'chrome.exe', (
            pf / 'Google/Chrome/Application/chrome.exe',
            pf86 / 'Google/Chrome/Application/chrome.exe',
            local / 'Google/Chrome/Application/chrome.exe',
        )),
        ('Microsoft Edge', 'edge', 'cdp', 'msedge.exe', (
            pf / 'Microsoft/Edge/Application/msedge.exe',
            pf86 / 'Microsoft/Edge/Application/msedge.exe',
            local / 'Microsoft/Edge/Application/msedge.exe',
        )),
        ('Firefox', 'firefox', 'bidi', 'firefox.exe', (
            pf / 'Mozilla Firefox/firefox.exe',
            pf86 / 'Mozilla Firefox/firefox.exe',
            local / 'Programs/Mozilla Firefox/firefox.exe',
        )),
        ('Opera', 'opera', 'cdp', 'opera.exe', opera_paths),
        ('Opera GX', 'opera-gx', 'cdp', 'opera.exe', opera_gx_paths),
        ('Brave', 'brave', 'cdp', 'brave.exe', (
            local / 'BraveSoftware/Brave-Browser/Application/brave.exe',
            pf / 'BraveSoftware/Brave-Browser/Application/brave.exe',
            pf86 / 'BraveSoftware/Brave-Browser/Application/brave.exe',
        )),
        ('Vivaldi', 'vivaldi', 'cdp', 'vivaldi.exe', (
            local / 'Vivaldi/Application/vivaldi.exe',
            pf / 'Vivaldi/Application/vivaldi.exe',
            pf86 / 'Vivaldi/Application/vivaldi.exe',
        )),
    ]

    for name, slug, protocol, registered_name, paths in specs:
        found = next((path for path in paths if path.is_file()), None)
        if found is None:
            found = _registered_app_path(registered_name)
        if found is not None and found.name.casefold() == 'launcher.exe':
            alternatives = sorted(found.parent.glob('*/opera.exe'), reverse=True)
            found = alternatives[0] if alternatives else None
        if found is not None and all(item.executable != found for item in candidates):
            candidates.append(BrowserCandidate(name, slug, found, protocol))

    hint = _default_browser_hint()
    original_order = {item.slug: index for index, item in enumerate(candidates)}
    if hint:
        def rank(candidate: BrowserCandidate) -> tuple[int, int]:
            aliases = {
                'yandex': ('yandex',), 'chrome': ('chrome',), 'edge': ('edge', 'msedge'),
                'firefox': ('firefox', 'mozilla'), 'opera': ('opera',),
                'opera-gx': ('opera',), 'brave': ('brave',), 'vivaldi': ('vivaldi',),
            }
            preferred = any(token in hint for token in aliases.get(candidate.slug, (candidate.slug,)))
            return (0 if preferred else 1, original_order.get(candidate.slug, 999))
        candidates.sort(key=rank)
    return candidates


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(('127.0.0.1', 0))
        return int(sock.getsockname()[1])


def _read_json_url(url: str, timeout: float = 1.0) -> Any:
    request = urllib.request.Request(url, headers={'Accept': 'application/json'})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode('utf-8'))


def _download_snapshot(folder: Path) -> dict[str, tuple[int, int]]:
    snapshot: dict[str, tuple[int, int]] = {}
    try:
        for path in folder.iterdir():
            try:
                stat = path.stat()
                if path.is_file():
                    snapshot[path.name] = (stat.st_mtime_ns, stat.st_size)
            except OSError:
                continue
    except OSError:
        pass
    return snapshot


def _wait_for_download_file(
    folder: Path, before: dict[str, tuple[int, int]], started_ns: int, timeout: float = 45.0,
) -> Path | None:
    """Find a completed browser download; ignore temporary and HTML response files."""
    temporary_suffixes = ('.part', '.crdownload', '.download', '.tmp', '.partial')
    stable: dict[Path, tuple[int, int]] = {}
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        candidates: list[tuple[int, Path, int]] = []
        try:
            for path in folder.iterdir():
                try:
                    if not path.is_file() or path.name.casefold().endswith(temporary_suffixes):
                        continue
                    stat = path.stat()
                    previous = before.get(path.name)
                    if previous is not None and stat.st_mtime_ns <= previous[0] and stat.st_size == previous[1]:
                        continue
                    candidates.append((stat.st_mtime_ns, path, stat.st_size))
                except OSError:
                    continue
        except OSError:
            return None
        if candidates:
            candidates.sort(reverse=True, key=lambda item: item[0])
            _mtime, candidate, size = candidates[0]
            previous = stable.get(candidate)
            rounds = previous[1] + 1 if previous and previous[0] == size else 0
            stable[candidate] = (size, rounds)
            if size > 0 and rounds >= 2:
                try:
                    with candidate.open('rb') as stream:
                        signature = stream.read(1024).lstrip(b'\xef\xbb\xbf \t\r\n').lower()
                    if signature.startswith((b'<!doctype html', b'<html', b'<head', b'<body')):
                        return None
                    return candidate
                except OSError:
                    return None
        time.sleep(0.25)
    return None


def _unique_download_target(folder: Path, filename: str) -> Path:
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', Path(str(filename or 'Файл')).name).strip(' .') or 'Файл'
    target = folder / safe[:180]
    counter = 2
    while target.exists():
        target = folder / f'{Path(safe).stem} ({counter}){Path(safe).suffix}'
        counter += 1
    return target


class ProtocolClient:
    def __init__(self, websocket_url: str, on_event: Callable[[dict[str, Any]], None],
                 origin: str | None = None):
        try:
            import websocket
        except Exception as exc:
            raise CaptureError('Не удалось загрузить сетевой модуль.') from exc
        options: dict[str, Any] = {'timeout': 1, 'suppress_origin': not bool(origin)}
        if origin:
            options['origin'] = origin
        self.ws = websocket.create_connection(websocket_url, **options)
        self.ws.settimeout(1)
        self.on_event = on_event
        self._counter = 0
        self._send_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending: dict[int, tuple[threading.Event, dict[str, Any]]] = {}
        self._closed = threading.Event()
        self._reader = threading.Thread(target=self._read_loop, name='JournalProtocolReader', daemon=True)
        self._reader.start()

    def call(self, method: str, params: dict[str, Any] | None = None,
             timeout: float = 15.0) -> dict[str, Any]:
        with self._pending_lock:
            self._counter += 1
            command_id = self._counter
            ready = threading.Event()
            result: dict[str, Any] = {}
            self._pending[command_id] = (ready, result)
        message = {'id': command_id, 'method': method, 'params': params or {}}
        try:
            with self._send_lock:
                self.ws.send(json.dumps(message, separators=(',', ':')))
        except Exception:
            with self._pending_lock:
                self._pending.pop(command_id, None)
            raise
        if not ready.wait(timeout):
            with self._pending_lock:
                self._pending.pop(command_id, None)
            raise CaptureError(f'Браузер не ответил на команду {method}.')
        if result.get('error'):
            error = result['error']
            raise CaptureError(str(error.get('message') or error.get('error') or method))
        return result.get('result', {})

    def _read_loop(self) -> None:
        try:
            import websocket
            timeout_error = websocket.WebSocketTimeoutException
        except Exception:
            timeout_error = TimeoutError
        while not self._closed.is_set():
            try:
                raw = self.ws.recv()
            except timeout_error:
                continue
            except Exception as exc:
                with self._pending_lock:
                    pending = list(self._pending.values())
                    self._pending.clear()
                for ready, result in pending:
                    result['error'] = {'message': str(exc) or 'Соединение с браузером закрыто.'}
                    ready.set()
                self._closed.set()
                break
            if not raw:
                self._closed.set()
                break
            try:
                message = json.loads(raw)
            except (TypeError, json.JSONDecodeError):
                continue
            command_id = message.get('id')
            if command_id is not None:
                with self._pending_lock:
                    pending = self._pending.pop(int(command_id), None)
                if pending:
                    ready, result = pending
                    result.update(message)
                    ready.set()
                continue
            if message.get('method'):
                try:
                    self.on_event(message)
                except Exception:
                    pass

    def close(self) -> None:
        self._closed.set()
        try:
            self.ws.close()
        except Exception:
            pass
        if self._reader.is_alive() and threading.current_thread() is not self._reader:
            self._reader.join(timeout=1.5)


class JournalConnector:
    def __init__(self, data_dir: str | Path,
                 on_status: Callable[[str], None] | None = None,
                 on_capture: Callable[[int], None] | None = None,
                 persist_session: bool = True):
        self.data_dir = Path(data_dir)
        self.profile_root = self.data_dir / 'BrowserProfiles'
        self.inbox_dir = self.data_dir / 'Inbox'
        self.on_status = on_status or (lambda _message: None)
        self.on_capture = on_capture or (lambda _count: None)
        self.persist_session = bool(persist_session)
        self._commands: queue.Queue[str] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._stop = threading.Event()
        self._state_lock = threading.RLock()
        self._process: subprocess.Popen[Any] | None = None
        self._client: ProtocolClient | None = None
        self._browser_client: ProtocolClient | None = None
        self._last_download_context = ''
        self._last_download_target: tuple[str, str] | None = None
        self._last_opened_attachment_url = ''
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix='JournalCapture')
        # Browser identity is not known until discovery completes. Non-persistent
        # profile cleanup is handled after _browser_slug has been assigned.
        self._browser_name = ''
        self._browser_slug = ''
        self._protocol = ''
        self._cdp_requests: dict[str, dict[str, Any]] = {}
        self._bidi_context = ''
        self._bidi_collector = ''
        self._fallback_opened = False
        self._refresh_all_lock = threading.Lock()
        self._refresh_all_mode = False
        self._homework_phase = False
        self._replace_grades_pending = False
        self._refresh_session_id: str | None = None
        self._material_catalog_cache: dict[str, list[dict[str, str]]] = {}
        self._homework_materials_cache: dict[str, list[str]] = {}
        self._homework_links_cache: dict[str, list[dict[str, str]]] = {}
        self._homework_source_cache: list[list[dict[str, Any]]] = []

    @property
    def is_running(self) -> bool:
        return bool(self._worker and self._worker.is_alive())

    @property
    def connected(self) -> bool:
        process_alive = self._process is not None and self._process.poll() is None
        return self._client is not None and process_alive

    @property
    def active_profile_path(self) -> Path:
        if self._browser_slug:
            return self.profile_root / self._browser_slug
        return self.profile_root

    @property
    def active_browser_name(self) -> str:
        return self._browser_name

    def set_persist_session(self, enabled: bool) -> None:
        self.persist_session = bool(enabled)

    def connect(self) -> None:
        self._submit('connect')

    def refresh(self) -> None:
        self._submit('refresh')

    @property
    def refresh_session_id(self) -> str | None:
        with self._refresh_all_lock:
            return self._refresh_session_id

    def refresh_all(self) -> None:
        with self._refresh_all_lock:
            self._refresh_session_id = uuid.uuid4().hex
            self._refresh_all_mode = True
            self._homework_phase = False
            self._replace_grades_pending = True
            self._material_catalog_cache.clear()
            self._homework_materials_cache.clear()
            self._homework_links_cache.clear()
            self._homework_source_cache.clear()
        self._submit('refresh_all')

    def reconnect(self) -> None:
        self._submit('reconnect')

    def reconnect_all(self) -> None:
        with self._refresh_all_lock:
            self._refresh_session_id = uuid.uuid4().hex
            self._refresh_all_mode = True
            self._homework_phase = False
            self._replace_grades_pending = True
            self._material_catalog_cache.clear()
            self._homework_materials_cache.clear()
            self._homework_links_cache.clear()
            self._homework_source_cache.clear()
        self._submit('reconnect_all')

    def reset_refresh_all(self) -> None:
        with self._refresh_all_lock:
            self._refresh_all_mode = False
            self._homework_phase = False
            self._replace_grades_pending = False
            # Keep the last session id on response captures after the UI cycle
            # completes. Late material catalogs can then be accepted only by
            # the UI that completed this exact session; the next refresh creates
            # a new id and automatically invalidates the previous one.

    def _submit(self, command: str) -> None:
        if self._stop.is_set():
            return
        if not self.is_running:
            self._worker = threading.Thread(target=self._worker_loop, name='JournalConnector', daemon=True)
            self._worker.start()
        self._commands.put(command)

    def _worker_loop(self) -> None:
        while not self._stop.is_set():
            try:
                command = self._commands.get(timeout=0.25)
            except queue.Empty:
                continue
            if command == 'stop':
                return
            try:
                if command in ('reconnect', 'reconnect_all'):
                    self._shutdown_browser()
                    if command == 'reconnect_all':
                        with self._refresh_all_lock:
                            self._refresh_all_mode = True
                            self._homework_phase = False
                            self._replace_grades_pending = True
                            self._material_catalog_cache.clear()
                            self._homework_materials_cache.clear()
                            self._homework_links_cache.clear()
                            self._homework_source_cache.clear()
                    self._launch_available_browser()
                    if command == 'reconnect_all':
                        self._navigate_to_marks()
                elif command == 'homework':
                    self._navigate_to_homework()
                elif command in ('connect', 'refresh', 'refresh_all'):
                    if self._client is None:
                        self._launch_available_browser()
                    self._navigate_to_marks()
            except Exception as exc:
                self.on_status(self._friendly_error(exc))

    def _launch_available_browser(self) -> None:
        candidates = discover_browsers()
        if not candidates:
            raise CaptureError('Не найден поддерживаемый браузер. Установите Chrome, Яндекс Браузер, Edge или Firefox.')
        failures: list[str] = []
        for candidate in candidates:
            if self._stop.is_set():
                return
            self.on_status(f'Подключаю {candidate.name}…')
            try:
                if candidate.protocol == 'cdp':
                    self._start_chromium(candidate)
                else:
                    self._start_firefox(candidate)
                self._browser_name = candidate.name
                self._browser_slug = candidate.slug
                self._protocol = candidate.protocol
                self.on_status(f'{candidate.name} открыт. Войдите в Госуслуги — журнал откроется автоматически.')
                return
            except Exception as exc:
                failures.append(f'{candidate.name}: {exc}')
                self._shutdown_browser()
        raise CaptureError('Не удалось подключить ни один браузер. ' + ' '.join(failures[:2]))

    def _profile_for(self, candidate: BrowserCandidate) -> Path:
        profile = self.profile_root / candidate.slug
        if not self.persist_session and profile.exists():
            shutil.rmtree(profile, ignore_errors=True)
        profile.mkdir(parents=True, exist_ok=True)
        return profile

    def _start_process(self, candidate: BrowserCandidate, args: list[str]) -> None:
        creationflags = 0
        if os.name == 'nt':
            creationflags = getattr(subprocess, 'DETACHED_PROCESS', 0) | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
        self._process = subprocess.Popen(
            [str(candidate.executable), *args],
            cwd=str(candidate.executable.parent),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=creationflags,
        )

    def _wait_cdp_endpoint(self, port: int, timeout: float = 22.0) -> tuple[str, str]:
        base = f'http://127.0.0.1:{port}'
        deadline = time.monotonic() + timeout
        last_error: Exception | None = None
        while time.monotonic() < deadline and not self._stop.is_set():
            if self._process is not None and self._process.poll() not in (None, 0):
                raise CaptureError('Браузер неожиданно закрылся при запуске.')
            try:
                _read_json_url(base + '/json/version', 0.8)
                targets = _read_json_url(base + '/json/list', 0.8)
                target = next((item for item in targets if item.get('type') == 'page'), None)
                if target and target.get('webSocketDebuggerUrl'):
                    ws_url = target['webSocketDebuggerUrl'].replace('localhost', '127.0.0.1')
                    return base, ws_url
            except Exception as exc:
                last_error = exc
            time.sleep(0.2)
        raise CaptureError('Не удалось подключиться к интерфейсу браузера.') from last_error

    @staticmethod
    def _download_folder() -> Path:
        folder = Path.home() / 'Downloads' / 'SchoolMarks'
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    @classmethod
    def _configure_chromium_downloads(cls, profile: Path) -> None:
        folder = cls._download_folder()
        folder.mkdir(parents=True, exist_ok=True)
        preferences_path = profile / 'Default' / 'Preferences'
        preferences_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            preferences = json.loads(preferences_path.read_text(encoding='utf-8')) if preferences_path.exists() else {}
        except (OSError, json.JSONDecodeError):
            preferences = {}
        preferences.setdefault('download', {}).update({
            'default_directory': str(folder), 'prompt_for_download': False, 'directory_upgrade': True,
        })
        preferences.setdefault('plugins', {})['always_open_pdf_externally'] = True
        preferences.setdefault('profile', {}).setdefault('default_content_setting_values', {})['automatic_downloads'] = 1
        temporary = preferences_path.with_suffix('.tmp')
        temporary.write_text(json.dumps(preferences, ensure_ascii=False), encoding='utf-8')
        os.replace(temporary, preferences_path)

    @classmethod
    def _configure_firefox_downloads(cls, profile: Path) -> None:
        folder = cls._download_folder()
        folder.mkdir(parents=True, exist_ok=True)
        preferences = {
            'browser.download.folderList': 2,
            'browser.download.dir': str(folder),
            'browser.download.useDownloadDir': True,
            'browser.download.always_ask_before_handling_new_types': False,
            'browser.helperApps.alwaysAsk.force': False,
            'browser.helperApps.neverAsk.saveToDisk': (
                'application/pdf,application/octet-stream,application/zip,application/x-zip-compressed,'
                'application/msword,application/vnd.ms-excel,application/vnd.openxmlformats-officedocument.wordprocessingml.document,'
                'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/vnd.openxmlformats-officedocument.presentationml.presentation,'
                'application/vnd.oasis.opendocument.text,application/vnd.oasis.opendocument.spreadsheet,'
                'application/rtf,text/csv,image/png,image/jpeg,image/webp'
            ),
            'pdfjs.disabled': True,
            'browser.download.manager.showWhenStarting': False,
        }
        path = profile / 'user.js'
        block = '\n'.join(f'user_pref({json.dumps(key)}, {json.dumps(value, ensure_ascii=False)});'
                          for key, value in preferences.items()) + '\n'
        existing = ''
        try:
            existing = path.read_text(encoding='utf-8') if path.exists() else ''
        except OSError:
            pass
        managed = set(preferences)
        kept = []
        for line in existing.splitlines():
            match = re.match(r"\s*user_pref\(\s*[\"']([^\"']+)[\"']\s*,", line)
            if not match or match.group(1) not in managed:
                kept.append(line)
        path.write_text('\n'.join(kept + [block]).strip() + '\n', encoding='utf-8')

    def _start_chromium(self, candidate: BrowserCandidate) -> None:
        profile = self._profile_for(candidate)
        self._configure_chromium_downloads(profile)
        port = _free_port()
        args = [
            f'--user-data-dir={profile}',
            f'--remote-debugging-port={port}',
            '--remote-debugging-address=127.0.0.1',
            '--remote-allow-origins=http://127.0.0.1',
            '--no-first-run',
            '--no-default-browser-check',
            '--disable-background-networking',
            '--new-window',
            'about:blank',
        ]
        self._start_process(candidate, args)
        base, websocket_url = self._wait_cdp_endpoint(port)
        # Keep a browser-level CDP connection in addition to the page target.
        # Downloads and temporary tabs are browser-scoped operations; using
        # Page.navigate on the diary target would replace the diary itself.
        try:
            version = _read_json_url(base + '/json/version', 1.5)
            browser_ws = str(version.get('webSocketDebuggerUrl') or '').replace('localhost', '127.0.0.1')
            if browser_ws:
                self._browser_client = ProtocolClient(browser_ws, self._on_cdp_event, 'http://127.0.0.1')
        except Exception as exc:
            LOGGER.debug('Browser-level CDP connection unavailable: %s', exc)
            self._browser_client = None
        self._client = ProtocolClient(websocket_url, self._on_cdp_event, 'http://127.0.0.1')
        self._client.call('Network.enable', {
            'maxTotalBufferSize': MAX_RESPONSE_BYTES * 2,
            'maxResourceBufferSize': MAX_RESPONSE_BYTES,
        })
        self._client.call('Page.enable')
        self._client.call('Runtime.enable')
        self._client.call('Page.navigate', {'url': MARKS_URL})

    def _wait_firefox_endpoint(self, port: int, timeout: float = 22.0) -> str:
        try:
            import websocket
        except Exception as exc:
            raise CaptureError('Не найден сетевой модуль для подключения к Firefox.') from exc
        url = f'ws://127.0.0.1:{port}/session'
        deadline = time.monotonic() + timeout
        last_error: Exception | None = None
        while time.monotonic() < deadline and not self._stop.is_set():
            if self._process is not None and self._process.poll() not in (None, 0):
                raise CaptureError('Firefox неожиданно закрылся при запуске.')
            try:
                test = websocket.create_connection(url, timeout=1, suppress_origin=True)
                test.close()
                return url
            except Exception as exc:
                last_error = exc
                time.sleep(0.25)
        raise CaptureError('Firefox не включил интерфейс WebDriver BiDi. Обновите браузер.') from last_error

    def _start_firefox(self, candidate: BrowserCandidate) -> None:
        profile = self._profile_for(candidate)
        self._configure_firefox_downloads(profile)
        port = _free_port()
        args = [
            '--no-remote',
            '--new-instance',
            '--remote-debugging-port', str(port),
            '-profile', str(profile),
            'about:blank',
        ]
        self._start_process(candidate, args)
        websocket_url = self._wait_firefox_endpoint(port)
        self._client = ProtocolClient(websocket_url, self._on_bidi_event)
        self._client.call('session.new', {'capabilities': {}}, timeout=20)
        tree = self._client.call('browsingContext.getTree')
        contexts = tree.get('contexts') or []
        if not contexts:
            raise CaptureError('Firefox не создал окно для дневника.')
        self._bidi_context = contexts[0].get('context', '')
        if not self._bidi_context:
            raise CaptureError('Firefox не вернул идентификатор страницы.')
        collector = self._client.call('network.addDataCollector', {
            'dataTypes': ['response'],
            'maxEncodedDataSize': MAX_RESPONSE_BYTES,
            'contexts': [self._bidi_context],
        }, timeout=20)
        self._bidi_collector = str(collector.get('collector', ''))
        self._client.call('session.subscribe', {
            'events': ['network.responseCompleted'],
            'contexts': [self._bidi_context],
        }, timeout=20)
        self._client.call('browsingContext.navigate', {
            'context': self._bidi_context,
            'url': MARKS_URL,
            'wait': 'none',
        }, timeout=20)

    def _navigate_to_marks(self) -> None:
        if self._client is None:
            self._launch_available_browser()
            return
        if self._protocol == 'cdp':
            self._client.call('Page.navigate', {'url': MARKS_URL}, timeout=20)
        elif self._protocol == 'bidi':
            self._client.call('browsingContext.navigate', {
                'context': self._bidi_context,
                'url': MARKS_URL,
                'wait': 'none',
            }, timeout=20)
        self.on_status('Обновляю оценки. Ожидаю ответ дневника…')

    @staticmethod
    def _cookie_value_text(value: Any) -> str:
        if isinstance(value, dict):
            return str(value.get('value') or '')
        return str(value or '')

    @staticmethod
    def _cookie_matches_url(cookie: dict[str, Any], url: str) -> bool:
        try:
            parsed = urlsplit(url)
            host = (parsed.hostname or '').casefold().rstrip('.')
            path = parsed.path or '/'
            domain = str(cookie.get('domain') or '').casefold().lstrip('.').rstrip('.')
            cookie_path = str(cookie.get('path') or '/')
            if not host or not domain or not (host == domain or host.endswith('.' + domain)):
                return False
            if not path.startswith(cookie_path):
                return False
            if bool(cookie.get('secure', False)) and parsed.scheme.casefold() != 'https':
                return False
            expiry = cookie.get('expires', cookie.get('expiry'))
            if expiry not in (None, '', -1, -1.0):
                try:
                    if float(expiry) <= time.time():
                        return False
                except (TypeError, ValueError):
                    pass
            return bool(cookie.get('name'))
        except ValueError:
            return False

    def attachment_auth(self, url: str) -> dict[str, Any]:
        """Return only URL-matching cookies and the current page referrer.

        Secrets remain in memory and are never written to logs or capture files.
        """
        url = _safe_attachment_url(url)
        if not url:
            return {'cookies': [], 'referer': ''}
        parsed = urlsplit(url)
        if parsed.scheme.casefold() != 'https' or not parsed.hostname:
            return {'cookies': [], 'referer': ''}
        client = self._client
        if client is None:
            return {'cookies': [], 'referer': ''}

        raw_cookies: list[dict[str, Any]] = []
        try:
            if self._protocol == 'cdp':
                response = client.call('Network.getAllCookies', {}, timeout=12)
                raw_cookies = [item for item in response.get('cookies', []) if isinstance(item, dict)]
            elif self._protocol == 'bidi':
                response = client.call('storage.getCookies', {}, timeout=12)
                raw_cookies = [item for item in response.get('cookies', []) if isinstance(item, dict)]
        except Exception:
            raw_cookies = []

        cookies: list[dict[str, Any]] = []
        for item in raw_cookies:
            if not self._cookie_matches_url(item, url):
                continue
            cookie = dict(item)
            cookie['value'] = self._cookie_value_text(item.get('value'))
            if cookie['value']:
                cookies.append(cookie)

        referer = ''
        try:
            if self._protocol == 'cdp':
                result = client.call('Runtime.evaluate', {
                    'expression': 'location.href', 'returnByValue': True,
                }, timeout=5)
                remote = result.get('result') or {}
                referer = str(remote.get('value') or '')
            elif self._protocol == 'bidi':
                result = client.call('script.evaluate', {
                    'expression': 'location.href',
                    'target': {'context': self._bidi_context},
                    'resultOwnership': 'none',
                }, timeout=5)
                remote = result.get('result') or {}
                referer = str((remote.get('value') or {}).get('value') or '')
        except Exception:
            referer = ''
        if urlsplit(referer).scheme.casefold() != 'https':
            referer = ''
        return {'cookies': cookies, 'referer': referer}

    def _prepare_browser_download(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        if self._protocol == 'cdp' and self._browser_client is not None:
            try:
                self._browser_client.call('Browser.setDownloadBehavior', {
                    'behavior': 'allow', 'downloadPath': str(folder), 'eventsEnabled': True,
                }, timeout=8)
                return
            except Exception as exc:
                LOGGER.debug('Browser-level download behavior unavailable; trying page-level: %s', exc)
        if self._client is None:
            raise CaptureError('Браузер дневника не подключён.')
        if self._protocol == 'cdp':
            self._client.call('Page.setDownloadBehavior', {
                'behavior': 'allow', 'downloadPath': str(folder),
            }, timeout=8)
        elif self._protocol == 'bidi':
            try:
                self._client.call('browser.setDownloadBehavior', {
                    'downloadBehavior': {'type': 'allowed', 'destinationFolder': str(folder)},
                }, timeout=8)
            except Exception as exc:
                # Firefox's profile preferences are configured before launch.
                LOGGER.debug('BiDi download behavior command unavailable; using Firefox profile prefs: %s', exc)

    def _open_download_target(self, url: str) -> tuple[str, str] | None:
        """Open a temporary tab, never navigate the diary tab to a file URL."""
        client = self._client
        if client is None:
            return None
        url = _safe_attachment_url(url)
        parsed = urlsplit(url)
        if parsed.scheme.casefold() != 'https' or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError('Вложение должно иметь безопасную HTTPS-ссылку.')
        self._last_download_context = ''
        self._last_opened_attachment_url = ''
        if self._protocol == 'cdp':
            browser_client = self._browser_client
            if browser_client is not None:
                try:
                    result = browser_client.call('Target.createTarget', {
                        'url': url, 'background': False,
                    }, timeout=10)
                    target_id = str(result.get('targetId') or '')
                    if target_id:
                        return ('cdp', target_id)
                except Exception as exc:
                    LOGGER.debug('Could not create temporary CDP target; trying a popup: %s', exc)
            # Fallback for Chromium builds that do not expose a browser target
            # websocket. Runtime.evaluate is explicitly marked as a user gesture
            # and opens a second tab; the active diary page is not navigated.
            expression = "(() => { const opened = window.open(" + json.dumps(url) + ", '_blank'); window.__schoolMarksDownloadTab = opened; return !!opened; })()"
            result = client.call('Runtime.evaluate', {
                'expression': expression, 'returnByValue': True, 'userGesture': True,
            }, timeout=8)
            value = (result.get('result') or {}).get('value')
            return ('cdp-popup', '1') if value else None
        if self._protocol == 'bidi':
            result = client.call('browsingContext.create', {'type': 'tab'}, timeout=10)
            context_id = str(result.get('context') or '')
            if not context_id:
                return None
            self._last_download_context = context_id
            client.call('browsingContext.navigate', {
                'context': context_id, 'url': url, 'wait': 'none',
            }, timeout=10)
            return ('bidi', context_id)
        return None

    def _close_download_target(self, target: tuple[str, str] | None) -> None:
        if not target or self._client is None:
            return
        kind, identifier = target
        try:
            if kind == 'cdp' and self._browser_client is not None:
                self._browser_client.call('Target.closeTarget', {'targetId': identifier}, timeout=6)
            elif kind == 'cdp-popup':
                self._client.call('Runtime.evaluate', {
                    'expression': "if (window.__schoolMarksDownloadTab && !window.__schoolMarksDownloadTab.closed) window.__schoolMarksDownloadTab.close(); window.__schoolMarksDownloadTab = null;",
                    'returnByValue': True,
                }, timeout=6)
            elif kind == 'bidi':
                self._client.call('browsingContext.close', {'context': identifier}, timeout=6)
        except Exception as exc:
            LOGGER.debug('Could not close temporary attachment tab: %s', exc)

    def close_last_download_tab(self) -> None:
        target, self._last_download_target = self._last_download_target, None
        self._close_download_target(target)
        self._last_opened_attachment_url = ''

    def open_url_in_new_tab(self, url: str) -> bool:
        """Open a web-only attachment in a separate tab, preserving the diary tab."""
        target = self._open_download_target(url)
        if target is None:
            return False
        self._last_download_target = target
        self._last_opened_attachment_url = str(url)
        return True

    def download_attachment_in_session(
        self, url: str, filename: str, destination: str | Path | None = None, timeout: float = 45.0,
    ) -> Path | None:
        """Download through the authenticated browser's native download manager.

        The attachment is opened in a temporary tab, never in the diary tab. The
        browser's own profile/session handles cookies, service workers and PDF
        handling; successful downloads are renamed to the supplied filename.
        """
        url = _safe_attachment_url(url)
        parsed = urlsplit(url)
        if parsed.scheme.casefold() != 'https' or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError('Вложение должно иметь безопасную HTTPS-ссылку.')
        self._last_opened_attachment_url = ''
        if self._client is None:
            return None
        folder = Path(destination) if destination else self._download_folder()
        folder.mkdir(parents=True, exist_ok=True)
        before = _download_snapshot(folder)
        self._prepare_browser_download(folder)
        target = self._open_download_target(url)
        if target is None:
            return None
        self._last_download_target = target
        downloaded = _wait_for_download_file(folder, before, time.time_ns(), timeout=timeout)
        if downloaded is None:
            # A provider may expose an online viewer rather than a file response.
            # Keep that viewer in its own tab and leave the diary page untouched.
            self._last_download_target = target
            self._last_opened_attachment_url = url
            return None

        requested = _unique_download_target(folder, filename)
        if downloaded.name != requested.name:
            try:
                os.replace(downloaded, requested)
                downloaded = requested
            except OSError as exc:
                LOGGER.debug('Could not rename downloaded attachment: %s', exc)
        self._close_download_target(target)
        self._last_download_target = None
        self._last_opened_attachment_url = ''
        return downloaded

    def open_url_in_session(self, url: str) -> bool:
        """Compatibility alias: web-only attachments open in a separate tab."""
        return self.open_url_in_new_tab(url)

    def _navigate_to_homework(self) -> None:
        """Open the portal's verified homework route and let the API capture run.

        The old implementation tried to discover a navigation control by its
        visible Russian label. In Firefox the menu is sometimes collapsed or
        not rendered yet; that path could throw before the homework API request
        was ever made. The HAR supplied for this portal confirms the canonical
        route /school/homework, so navigate to it through the browser protocol
        directly, just as we do for the marks page.
        """
        client = self._client
        if client is None:
            self.on_status('Браузер ещё не подключён.')
            return
        try:
            if self._protocol == 'cdp':
                client.call('Page.navigate', {'url': HOMEWORK_URL}, timeout=20)
            elif self._protocol == 'bidi':
                if not self._bidi_context:
                    raise CaptureError('Firefox не вернул идентификатор страницы.')
                client.call('browsingContext.navigate', {
                    'context': self._bidi_context,
                    'url': HOMEWORK_URL,
                    'wait': 'none',
                }, timeout=20)
            else:
                raise CaptureError('Неизвестный протокол подключения к браузеру.')
            self.on_status('Открываю раздел домашних заданий. Получаю задания и вложения…')
        except Exception as exc:
            # Keep the diagnostic useful without ever logging cookies, headers,
            # or signed attachment URLs.
            reason = type(exc).__name__
            self.on_status(
                'Не удалось открыть раздел домашних заданий '
                f'({reason}). Проверьте авторизацию и повторите попытку.'
            )
            LOGGER.exception('Homework route navigation failed (%s)', reason)

    def _on_cdp_event(self, message: dict[str, Any]) -> None:
        method = message.get('method')
        params = message.get('params') or {}
        request_id = str(params.get('requestId') or '')
        if method == 'Network.requestWillBeSent' and request_id:
            request = params.get('request') or {}
            if is_relevant_school_api_response(str(request.get('url', '')), str(request.get('method', ''))):
                self._cdp_requests[request_id] = {'url': request.get('url', ''), 'method': request.get('method', '')}
        elif method == 'Network.responseReceived' and request_id and request_id in self._cdp_requests:
            response = params.get('response') or {}
            self._cdp_requests[request_id]['status'] = int(response.get('status') or 0)
            self._cdp_requests[request_id]['mime_type'] = str(response.get('mimeType') or (response.get('headers') or {}).get('content-type') or '').casefold()
        elif method == 'Network.loadingFinished' and request_id:
            tracked = self._cdp_requests.pop(request_id, None)
            if tracked and int(tracked.get('status') or 0) == 200:
                self._executor.submit(self._fetch_cdp_body, request_id)
        elif method == 'Network.loadingFailed' and request_id:
            self._cdp_requests.pop(request_id, None)
        if len(self._cdp_requests) > 2000:
            self._cdp_requests.clear()

    def _fetch_cdp_body(self, request_id: str) -> None:
        client = self._client
        if client is None or self._stop.is_set():
            return
        try:
            result = client.call('Network.getResponseBody', {'requestId': request_id}, timeout=25)
            body = result.get('body', '')
            if result.get('base64Encoded'):
                raw = base64.b64decode(body)
            else:
                raw = str(body).encode('utf-8')
            self._process_response_bytes(raw)
        except Exception:
            self.on_status('Не удалось прочитать ответ дневника. Попробуйте обновить оценки.')

    def _on_bidi_event(self, message: dict[str, Any]) -> None:
        if message.get('method') != 'network.responseCompleted':
            return
        params = message.get('params') or {}
        request = params.get('request') or {}
        response = params.get('response') or {}
        url = str(request.get('url') or response.get('url') or '')
        method = str(request.get('method') or '')
        request_id = str(request.get('request') or '')
        if not is_relevant_school_api_response(url, method):
            if request_id and self._bidi_collector:
                self._executor.submit(self._discard_bidi_body, request_id)
            return
        status = int(response.get('status') or 0)
        if status == 200 and request_id:
            self._executor.submit(self._fetch_bidi_body, request_id)
        elif status:
            self.on_status('Портал ответил ошибкой. Проверьте вход и попробуйте ещё раз.')

    def _discard_bidi_body(self, request_id: str) -> None:
        client = self._client
        collector = self._bidi_collector
        if client is None or self._stop.is_set() or not collector:
            return
        try:
            client.call('network.disownData', {
                'dataType': 'response',
                'collector': collector,
                'request': request_id,
            }, timeout=5)
        except Exception:
            pass

    def _fetch_bidi_body(self, request_id: str) -> None:
        client = self._client
        if client is None or self._stop.is_set():
            return
        try:
            result = client.call('network.getData', {
                'dataType': 'response',
                'collector': self._bidi_collector,
                'request': request_id,
                'disown': True,
            }, timeout=25)
            encoded = result.get('bytes') or {}
            if encoded.get('type') == 'base64':
                raw = base64.b64decode(encoded.get('value', ''))
            else:
                raw = str(encoded.get('value', '')).encode('utf-8')
            self._process_response_bytes(raw)
        except Exception:
            self.on_status('Не удалось прочитать ответ Firefox. Обновите Firefox и повторите попытку.')

    @staticmethod
    def _contains_obj_type(parsed: Any, wanted: str) -> bool:
        stack = [parsed]
        visited: set[int] = set()
        while stack:
            node = stack.pop()
            if isinstance(node, dict):
                marker = id(node)
                if marker in visited:
                    continue
                visited.add(marker)
                lowered = {str(key).casefold(): value for key, value in node.items()}
                if str(lowered.get('obj_type') or '').casefold() == wanted.casefold():
                    return True
                stack.extend(value for value in node.values() if isinstance(value, (dict, list)))
            elif isinstance(node, list):
                marker = id(node)
                if marker in visited:
                    continue
                visited.add(marker)
                stack.extend(value for value in node if isinstance(value, (dict, list)))
        return False

    def _process_response_bytes(self, body: bytes) -> None:
        if not body or len(body) > MAX_RESPONSE_BYTES:
            return
        try:
            parsed = json.loads(body.decode('utf-8-sig'))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        rows = sanitize_datamart_payload(parsed)
        local_catalog, local_relations, local_links = extract_material_context(parsed)
        source_payload = extract_homework_source_payload(parsed)
        has_homework_object = (
            bool(homework := sanitize_lesson_objects(
                parsed, local_catalog, local_relations, local_links,
            ))
            or self._contains_obj_type(parsed, 'student_homeworks_materials')
        )
        context_changed = False
        replace_grades = False

        with self._refresh_all_lock:
            refresh_mode_at_capture = bool(self._refresh_all_mode or self._homework_phase)
            # Every valid marks page belongs to the currently open diary session.
            # Do not require a synthetic student/profile key: a full refresh is
            # collected and replaces the single local snapshot at completion.
            has_valid_marks = bool(rows)
            if self._replace_grades_pending and has_valid_marks:
                replace_grades = True
                self._replace_grades_pending = False

            for source, target in (
                (local_catalog, self._material_catalog_cache),
                (local_relations, self._homework_materials_cache),
                (local_links, self._homework_links_cache),
            ):
                for key, items in source.items():
                    bucket = target.setdefault(key, [])
                    for item in items:
                        if item not in bucket:
                            bucket.append(item)
                            context_changed = True
            if source_payload:
                # Store only homework/lesson records, not the complete API response.
                self._homework_source_cache.append(source_payload)
                self._homework_source_cache = self._homework_source_cache[-30:]

            cached_payloads = list(self._homework_source_cache)
            material_catalog = {key: list(value) for key, value in self._material_catalog_cache.items()}
            homework_materials = {key: list(value) for key, value in self._homework_materials_cache.items()}
            homework_links = {key: list(value) for key, value in self._homework_links_cache.items()}

        # Re-run the in-memory joins when a material catalog or link arrives after
        # the homework record. The DB upsert replaces the filename-only row with
        # the resolved direct HTTPS attachment on the next inbox poll.
        homework_by_key: dict[str, dict[str, Any]] = {}
        for payload in cached_payloads:
            for record in sanitize_lesson_objects(
                payload, material_catalog, homework_materials, homework_links,
            ):
                key = str(record.get('_local_key') or '')
                if not key:
                    key = hashlib.sha256(
                        json.dumps(record, ensure_ascii=False, sort_keys=True, default=str).encode('utf-8')
                    ).hexdigest()
                homework_by_key[key] = record
        homework = list(homework_by_key.values())

        with self._refresh_all_lock:
            # Do not leave the marks page after an empty interval, an unrelated
            # student_marks envelope, or an account-ambiguous response.
            continue_homework = (
                self._refresh_all_mode and has_valid_marks
            )
            if continue_homework:
                self._refresh_all_mode = False
                self._homework_phase = True
            finish_homework = (
                self._homework_phase and has_homework_object
                and not continue_homework
            )
            if finish_homework:
                self._homework_phase = False
            refresh_session_id = self._refresh_session_id

        should_capture = bool(rows or homework or continue_homework or finish_homework or replace_grades)
        if context_changed and cached_payloads:
            should_capture = True
        if not should_capture:
            return
        write_sanitized_capture(
            self.inbox_dir, rows, homework,
            replace_grades=replace_grades,
            refresh_complete=finish_homework,
            refresh_session_id=refresh_session_id,
        )
        self.on_capture(len(rows))
        if continue_homework:
            self._commands.put('homework')

    def find_material_url_by_name(self, filename: str) -> str:
        """Resolve a filename to a real HTTPS href in the authenticated diary DOM.

        The method only inspects the rendered page; it never clicks or navigates
        the diary tab. A missing href remains missing rather than being guessed.
        """
        name = str(filename or '').strip()
        if not name or len(name) > 240 or self._client is None:
            return False
        expression = r"""(async () => {
          const wanted = __FILENAME__;
          const norm = value => String(value || '').normalize('NFKC').replace(/\s+/g, ' ').trim().toLocaleLowerCase('ru');
          const styleOf = el => (el.ownerDocument.defaultView || window).getComputedStyle(el);
          const visible = el => {
            if (!el || !el.getBoundingClientRect) return false;
            const rect = el.getBoundingClientRect();
            const style = styleOf(el);
            return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden';
          };
          const hasFrameworkClick = el => {
            for (const key of Object.keys(el)) {
              const value = el[key];
              if (key.startsWith('__reactProps$') && typeof value?.onClick === 'function') return true;
              if (key === '_vei' && typeof value?.onClick === 'function') return true;
              if (key === '__vnode' && typeof value?.props?.onClick === 'function') return true;
            }
            return false;
          };
          const hasClickBehavior = el => el.matches(selectors) || hasFrameworkClick(el) ||
            styleOf(el).cursor === 'pointer' ||
            /file|material|attach|download|document|resource/i.test(String(el.className || ''));
          const roots = [document];
          for (const frame of document.querySelectorAll('iframe')) {
            try { if (frame.contentDocument) roots.push(frame.contentDocument); } catch (_) {}
          }
          const selectors = 'a[href],button,[role="link"],[role="button"],[download],[data-href],[data-url],[data-download-url],[onclick],[tabindex]';
          const candidates = [];
          for (const root of roots) {
            for (const el of root.querySelectorAll('*')) {
              if (!visible(el)) continue;
              const text = norm(el.innerText || el.textContent || el.getAttribute('aria-label') || el.getAttribute('title') || el.getAttribute('download'));
              if (!text || !(text === wanted || text.includes(wanted))) continue;
              // Prefer the smallest exact text node/container. Clicking the
              // inner node bubbles to React/Vue handlers on its parent card.
              const exact = text === wanted;
              let clickable = false;
              let clickTarget = el;
              for (let depth = 0, parent = el; depth <= 5 && parent; depth++, parent = parent.parentElement) {
                if (hasClickBehavior(parent)) {
                  clickable = true;
                  clickTarget = parent;
                  break;
                }
              }
              let size = text.length;
              let parent = el;
              for (let depth = 0; depth < 5 && parent.parentElement; depth++) {
                parent = parent.parentElement;
                if (!visible(parent)) break;
                const parentText = norm(parent.innerText || parent.textContent);
                if (parentText === wanted && parentText.length <= 280) {
                  size = Math.min(size, parentText.length);
                  if (parent.matches(selectors) || styleOf(parent).cursor === 'pointer') break;
                }
              }
              let link = el.matches('a[href]') ? el : el.closest('a[href]');
              if (!link) link = el.querySelector('a[href]');
              const href = link?.href || el.getAttribute('data-href') || el.getAttribute('data-url') ||
                el.getAttribute('data-download-url') || '';
              candidates.push({el, link, href, exact, clickable, clickTarget, size});
            }
          }
          candidates.sort((a,b) => Number(b.exact)-Number(a.exact) || Number(b.clickable)-Number(a.clickable) || a.size-b.size);
          const best = candidates[0];
          if (!best) return 'not-found';
          if (!best.href && !best.clickable) return 'not-clickable';
          if (!best.href) return '';
          try { return new URL(best.href, best.el.ownerDocument.location.href).href; }
          catch (_) { return ''; }
        })()""".replace('__FILENAME__', json.dumps(name, ensure_ascii=False))
        try:
            if self._protocol == 'cdp':
                result = self._client.call('Runtime.evaluate', {
                    'expression': expression, 'returnByValue': True, 'awaitPromise': True,
                }, timeout=12)
                value = (result.get('result') or {}).get('value')
            elif self._protocol == 'bidi':
                result = self._client.call('script.evaluate', {
                    'expression': expression,
                    'target': {'context': self._bidi_context},
                    'awaitPromise': True,
                    'resultOwnership': 'none',
                }, timeout=12)
                remote = result.get('result') or {}
                value = (remote.get('value') or {}).get('value') if isinstance(remote, dict) else None
            else:
                value = None
            safe_value = _safe_attachment_url(value) if isinstance(value, str) else ''
            if safe_value:
                return safe_value
            return ''
        except Exception:
            return ''

    def open_material_by_name(self, filename: str) -> bool:
        """Open a resolved attachment in a temporary browser tab."""
        url = self.find_material_url_by_name(filename)
        if not url:
            return False
        target = self._open_download_target(url)
        if target is None:
            return False
        self._last_opened_attachment_url = url
        return True

    def download_material_by_name(
        self, filename: str, destination: str | Path | None = None, timeout: float = 45.0,
    ) -> Path | None:
        """Resolve a filename to a real href and download it in a temporary tab."""
        name = str(filename or '').strip()
        self._last_opened_attachment_url = ''
        if not name or len(name) > 240 or self._client is None:
            return None
        folder = Path(destination) if destination else self._download_folder()
        folder.mkdir(parents=True, exist_ok=True)
        before = _download_snapshot(folder)
        self._prepare_browser_download(folder)
        target_url = self.find_material_url_by_name(name)
        if not target_url:
            return None
        target = self._open_download_target(target_url)
        if target is None:
            return None
        self._last_download_target = target
        downloaded = _wait_for_download_file(folder, before, time.time_ns(), timeout=timeout)
        if downloaded is None:
            # Keep a web-only viewer in the temporary tab; the diary tab is
            # never navigated. The UI can accurately tell the user no file came.
            self._last_download_target = target
            self._last_opened_attachment_url = target_url
            return None
        requested = _unique_download_target(folder, name)
        if downloaded.name != requested.name:
            try:
                os.replace(downloaded, requested)
                downloaded = requested
            except OSError as exc:
                LOGGER.debug('Could not rename material download: %s', exc)
        self._close_download_target(target)
        self._last_download_target = None
        self._last_opened_attachment_url = ''
        return downloaded

    def _shutdown_browser(self) -> None:
        browser_client, self._browser_client = self._browser_client, None
        if browser_client is not None:
            try:
                browser_client.close()
            except Exception:
                pass
        self._last_download_context = ''
        self._last_download_target = None
        self._last_opened_attachment_url = ''
        client, self._client = self._client, None
        if client is not None:
            try:
                if self._protocol == 'bidi':
                    try:
                        client.call('session.end', {}, timeout=2)
                    except Exception:
                        pass
                client.close()
            except Exception:
                pass
        process, self._process = self._process, None
        if process is not None and process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=2)
            except Exception:
                try:
                    process.kill()
                except Exception:
                    pass
        if not self.persist_session and self._browser_slug:
            shutil.rmtree(self.profile_root / self._browser_slug, ignore_errors=True)
        self._browser_name = ''
        self._browser_slug = ''
        self._protocol = ''
        self._bidi_context = ''
        self._bidi_collector = ''
        self._cdp_requests.clear()
        with self._refresh_all_lock:
            self._refresh_all_mode = False
            self._homework_phase = False

    @staticmethod
    def _friendly_error(exc: Exception) -> str:
        if isinstance(exc, CaptureError):
            return str(exc)
        text = str(exc).casefold()
        if 'timeout' in text or 'timed out' in text:
            return 'Браузер не ответил вовремя. Проверьте интернет и повторите попытку.'
        if 'connection refused' in text or 'connection reset' in text:
            return 'Не удалось подключиться к браузеру. Закройте его окно и попробуйте снова.'
        return 'Не удалось подключиться к дневнику. Проверьте браузер и интернет.'

    def close(self) -> None:
        self._stop.set()
        self._commands.put('stop')
        self._shutdown_browser()
        self._executor.shutdown(wait=False, cancel_futures=True)
        if self._worker and self._worker.is_alive() and threading.current_thread() is not self._worker:
            self._worker.join(timeout=2)