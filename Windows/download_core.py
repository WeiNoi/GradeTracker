from __future__ import annotations

import ipaddress
import http.client
import os
import re
import socket
import time
import http.cookiejar
import html
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024
CHUNK_SIZE = 64 * 1024


class OpenInBrowser(Exception):
    def __init__(self, url: str, reason: str = 'Ссылка ведёт на веб-страницу.'):
        super().__init__(reason)
        self.url = url


class HTTPSOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urlsplit(newurl)
        if parsed.scheme.casefold() != 'https' or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError('Ссылка перенаправила на небезопасный адрес.')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _normalise_download_url(value: str) -> str:
    # Decode only serialization escapes, not percent-encoded file tokens.
    raw = html.unescape(str(value or '').strip().strip("\"'<>"))
    raw = raw.replace('\\:', ':').replace('\\/', '/')
    if '\\' in raw:
        raise ValueError('Ссылка на вложение содержит некорректные escape-последовательности.')
    return raw


def _is_public_ip(value: str) -> bool:
    try:
        address = ipaddress.ip_address(str(value).split('%', 1)[0])
    except ValueError:
        return False
    return address.is_global


def _resolve_public_addresses(host: str, port: int) -> list[tuple[int, int, int, tuple]]:
    """Resolve once and retain only globally routable endpoints for the actual connect."""
    try:
        results = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError('Не удалось безопасно проверить DNS-адрес файла.') from exc
    safe = []
    for family, socktype, proto, canonname, sockaddr in results:
        if _is_public_ip(sockaddr[0]):
            safe.append((family, socktype, proto, sockaddr))
    if not safe:
        raise ValueError('Ссылка ведёт на локальный, приватный или зарезервированный адрес.')
    return safe


def _validate_public_https(url: str) -> None:
    parsed = urlsplit(str(url or '').strip())
    if parsed.scheme.casefold() != 'https' or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError('Файл доступен только по безопасной HTTPS-ссылке.')
    host = parsed.hostname.rstrip('.').casefold()
    if host in {'localhost', 'localhost.localdomain'} or host.endswith('.local'):
        raise ValueError('Локальные адреса не разрешены.')
    try:
        ipaddress.ip_address(host)
    except ValueError:
        _resolve_public_addresses(host, parsed.port or 443)
    else:
        if not _is_public_ip(host):
            raise ValueError('Ссылка ведёт на локальный, приватный или зарезервированный адрес.')


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Connect directly to a DNS result that was checked immediately beforehand."""

    def connect(self) -> None:
        port = self.port or 443
        endpoints = _resolve_public_addresses(self.host, port)
        last_error: OSError | None = None
        for family, socktype, proto, sockaddr in endpoints:
            raw_socket = socket.socket(family, socktype, proto)
            try:
                raw_socket.settimeout(self.timeout)
                if self.source_address:
                    raw_socket.bind(self.source_address)
                # sockaddr contains the already-validated IP literal. No second
                # hostname resolution occurs between validation and connect().
                raw_socket.connect(sockaddr)
                self.sock = self._context.wrap_socket(raw_socket, server_hostname=self.host)
                return
            except OSError as exc:
                last_error = exc
                raw_socket.close()
        if last_error:
            raise last_error
        raise OSError('Не удалось установить безопасное HTTPS-соединение.')


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, request):
        # urllib.request.HTTPSHandler stores a verified SSLContext in
        # ``_context``. Python 3.13 removed the private ``_check_hostname``
        # attribute (and http.client.HTTPSConnection no longer accepts a
        # separate ``check_hostname`` argument). Passing the context alone is
        # compatible with Python 3.10+; its check_hostname and CERT_REQUIRED
        # settings continue to enforce certificate/hostname verification.
        return self.do_open(
            _PinnedHTTPSConnection, request,
            context=self._context,
        )


def _validate_response_peer(response: Any) -> None:
    """Defense in depth: reject a connection whose actual peer is not public."""
    try:
        stream = getattr(response, 'fp', None)
        # urllib.addinfourl wraps http.client.HTTPResponse, whose own fp is
        # the BufferedReader containing raw._sock.
        if stream is not None and getattr(stream, 'fp', None) is not None:
            stream = stream.fp
        raw = getattr(stream, 'raw', None)
        sock = getattr(raw, '_sock', None)
        if sock is None:
            return
        peer_ip = sock.getpeername()[0]
    except (AttributeError, OSError, TypeError, IndexError):
        # Test doubles and some wrapped responses do not expose the socket;
        # production connections are pinned by _PinnedHTTPSConnection.
        return
    if not _is_public_ip(peer_ip):
        raise ValueError('HTTPS-соединение установлено с небезопасным адресом.')


def _safe_filename(name: str, fallback: str = 'Файл') -> str:
    leaf = str(name or '').replace('\\', '/').rsplit('/', 1)[-1]
    leaf = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', leaf).strip(' .')
    return (leaf[:180] or fallback)


def _cookie_text(value: object) -> str:
    if isinstance(value, dict):
        value = value.get('value', '')
    return str(value or '')


def _cookie_jar(cookies: list[dict[str, object]] | None) -> http.cookiejar.CookieJar:
    """Build an in-memory cookie jar from the connected diary browser session."""
    jar = http.cookiejar.CookieJar()
    for item in cookies or []:
        if not isinstance(item, dict):
            continue
        name = _cookie_text(item.get('name'))
        value = _cookie_text(item.get('value'))
        domain = _cookie_text(item.get('domain')).strip()
        if not name or not domain:
            continue
        path = _cookie_text(item.get('path')) or '/'
        secure = bool(item.get('secure', True))
        expiry_value = item.get('expires', item.get('expiry'))
        try:
            expires = int(float(expiry_value)) if expiry_value not in (None, '', -1, -1.0) else None
        except (TypeError, ValueError, OverflowError):
            expires = None
        if expires is not None and expires <= int(time.time()):
            continue
        rest = {}
        if item.get('httpOnly') or item.get('http_only'):
            rest['HttpOnly'] = None
        same_site = _cookie_text(item.get('sameSite') or item.get('same_site'))
        if same_site:
            rest['SameSite'] = same_site
        normalized_domain = domain.lstrip('.').casefold()
        jar.set_cookie(http.cookiejar.Cookie(
            version=0, name=name, value=value, port=None, port_specified=False,
            domain=domain, domain_specified=True, domain_initial_dot=domain.startswith('.'),
            path=path, path_specified=True, secure=secure, expires=expires,
            discard=expires is None, comment=None, comment_url=None, rest=rest, rfc2109=False,
        ))
    return jar


def download_attachment(
    url: str,
    filename: str,
    destination: str | Path | None = None,
    *,
    cookies: list[dict[str, object]] | None = None,
    referer: str = '',
) -> Path:
    """Download a portal attachment using the active diary browser's cookies."""
    url = _normalise_download_url(url)
    _validate_public_https(url)
    folder = Path(destination) if destination else Path.home() / 'Downloads' / 'SchoolMarks'
    folder.mkdir(parents=True, exist_ok=True)
    safe_name = _safe_filename(filename)
    target = folder / safe_name
    counter = 2
    while target.exists():
        target = folder / f'{Path(safe_name).stem} ({counter}){Path(safe_name).suffix}'
        counter += 1
    temporary = target.with_name(target.name + '.part')
    headers = {'User-Agent': 'Mozilla/5.0 GradeTracker/0.9.2', 'Accept': '*/*'}
    if referer:
        try:
            _validate_public_https(referer)
            headers['Referer'] = referer
        except ValueError:
            pass
    request = urllib.request.Request(url, headers=headers)
    cookiejar = _cookie_jar(cookies)
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), HTTPSOnlyRedirectHandler(),
        urllib.request.HTTPCookieProcessor(cookiejar), _PinnedHTTPSHandler(),
    )
    total = 0
    try:
        try:
            response_context = opener.open(request, timeout=55)
        except urllib.error.HTTPError as error:
            if error.code in (401, 403, 407):
                raise OpenInBrowser(url, 'Сервер отклонил прямую загрузку (HTTP 401/403). Требуется активная браузерная сессия.') from error
            raise ValueError(f'Сервер не отдал файл (HTTP {error.code}).') from error
        with response_context as response, temporary.open('wb') as output:
            final_url = response.geturl()
            _validate_public_https(final_url)
            _validate_response_peer(response)
            content_type = str(response.headers.get('Content-Type', '')).split(';', 1)[0].strip().casefold()
            if content_type in {'text/html', 'application/xhtml+xml'} and Path(safe_name).suffix.casefold() not in {'.html', '.htm'}:
                raise OpenInBrowser(final_url, f'Сервер вернул HTML вместо файла (Content-Type: {content_type or "не указан"}).')
            length = response.headers.get('Content-Length')
            try:
                length_value = int(length) if length is not None else 0
            except (TypeError, ValueError, OverflowError):
                length_value = 0
            if length_value > MAX_DOWNLOAD_BYTES:
                raise ValueError('Файл слишком большой (лимит 100 МБ).')
            first_chunk = response.read(CHUNK_SIZE)
            signature = first_chunk.lstrip(b'\xef\xbb\xbf \t\r\n').lower()
            if (
                content_type in {'text/html', 'application/xhtml+xml'}
                or signature.startswith((b'<!doctype html', b'<html', b'<head', b'<body'))
            ) and Path(safe_name).suffix.casefold() not in {'.html', '.htm'}:
                raise OpenInBrowser(final_url, f'Содержимое ответа похоже на HTML, а не на файл (Content-Type: {content_type or "не указан"}).')
            if first_chunk:
                total = len(first_chunk)
                if total > MAX_DOWNLOAD_BYTES:
                    raise ValueError('Файл превысил лимит 100 МБ.')
                output.write(first_chunk)
            while True:
                chunk = response.read(CHUNK_SIZE)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_DOWNLOAD_BYTES:
                    raise ValueError('Файл превысил лимит 100 МБ.')
                output.write(chunk)
        if total == 0:
            raise ValueError('Сервер вернул пустой файл.')
        os.replace(temporary, target)
        return target
    except Exception:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise