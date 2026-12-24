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