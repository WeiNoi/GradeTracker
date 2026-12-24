from __future__ import annotations

import hashlib
import html
import json
import logging
import re
import sqlite3
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlsplit, urlunsplit, urljoin, unquote
import ipaddress

LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class HomeworkRecord:
    local_key: str
    subject: str
    title: str
    description: str
    due_date: str
    lesson_date: str
    status: str
    issue_date: str = ''
    materials: tuple[str, ...] = ()
    attachments: tuple[dict[str, str], ...] = ()


TASK_KEYS = {
    'homework', 'homeworks', 'homework_text', 'homework_description',
    'homework_name', 'homework_title', 'task', 'tasks', 'task_text',
    'task_description', 'task_name', 'assignment', 'assignments',
    'assignment_text', 'assignment_name', 'assignment_description',
}
SAFE_KEYS = {
    'subject_name', 'subject', 'lesson_date', 'date', 'start_datetime',
    'end_datetime', 'homework', 'homeworks', 'homework_text',
    'homework_description', 'homework_name', 'homework_title', 'task',
    'tasks', 'task_text', 'task_description', 'task_name', 'assignment',
    'assignments', 'assignment_text', 'assignment_name',
    'assignment_description', 'title', 'description', 'text', 'content',
    'value', 'name', 'topic', 'due_date', 'deadline', 'assigned_date',
    'created_at', 'status', 'done', 'is_completed', 'completed', 'period',
    'start', 'end', 'note', 'materials', 'attachments', 'files', 'documents', 'links',
    'url', 'download_url', 'downloadurl', 'file_url', 'fileurl', 'href', 'link',
    'download_link', 'downloadlink', 'link_url', 'content_url', 'contenturl',
    'original_filename', 'display_name', 'file_name', 'filename', 'mime_type', 'content_type',
    'extension', 'size', 'file_size', 'items', 'resources', 'file', 'download',
    'data', 'result', 'result_data', 'attachments_list', 'material_list',
    'provider_url', 'provider_name', 'material_url', 'material_link', 'file_link',
    'file_download_url', 'download_uri', 'content_link', 'content_url', 'storage_url',
    'additional_content', 'metadata', 'meta', 'resource', 'resource_url',
    'material_id', 'material_ids', 'materials_id', 'homework_id', 'homework_ids',
}
LEGACY_DATE_KEYS = ('due_date', 'deadline', 'assigned_date', 'lesson_date', 'date', 'start_datetime')
TITLE_KEYS = ('title', 'homework_title', 'task_name', 'assignment_name', 'name', 'topic')
TEXT_KEYS = ('description', 'text', 'content', 'value', 'homework_text', 'task_text', 'assignment_text')
MATERIAL_LABEL_KEYS = ('file_name', 'filename', 'original_filename', 'display_name', 'name', 'title', 'caption')
MATERIAL_META_KEYS = ('mime_type', 'type', 'extension', 'size', 'file_size')
MATERIAL_URL_KEYS = (
    'download_url', 'downloadurl', 'file_url', 'fileurl', 'url', 'href', 'link',
    'download_link', 'downloadlink', 'link_url', 'content_url', 'contenturl',
    'provider_url', 'material_url', 'material_link', 'file_link',
    'file_download_url', 'download_uri', 'content_link', 'storage_url', 'resource_url',
)
MATERIAL_NESTED_KEYS = {
    'items', 'files', 'materials', 'attachments', 'documents', 'links', 'resources',
    'file', 'download', 'data', 'result', 'result_data', 'attachments_list',
    'material_list', 'additional_content', 'content', 'metadata', 'meta', 'resource',
}
MATERIAL_ID_KEYS = ('material_id', 'materials_id', 'material_ids', 'materials_ids', 'materialid')
HOMEWORK_ID_KEYS = ('homework_id', 'homeworks_id', 'student_homework_id', 'student_homeworks_id', 'homework_material_id', 'homeworks_material_id')
LESSON_ID_KEYS = ('lesson_id', 'lessons_id', 'student_lesson_id', 'student_lessons_id')
HOMEWORK_LESSON_KEYS = ('issue_lesson_id', 'ready_lesson_id', 'lesson_id', 'lessons_id')


def _material_name_ref(value: Any) -> str:
    label = _text(value).replace('\\', '/').rsplit('/', 1)[-1]
    normalized = unicodedata.normalize('NFKC', label).casefold().replace('ё', 'е')
    normalized = re.sub(r'\s+', ' ', normalized).strip()
    return '@name:' + normalized if normalized else ''


def _text(value: Any) -> str:
    # FGIS sometimes wraps scalar DTOs as {Value: ...}, {Text: ...} or {Name: ...}.
    for _ in range(4):
        if not isinstance(value, dict):
            break
        lowered = {str(key).casefold(): item for key, item in value.items()}
        replacement = next((lowered[key] for key in ('value', 'text', 'label', 'name', 'description')
                            if key in lowered and lowered[key] not in (None, '')), None)
        if replacement is None:
            return ''
        value = replacement
    if value is None or isinstance(value, (dict, list, bool)):
        return ''
    return re.sub(r'\s+', ' ', str(value)).strip()


def _first_text(source: dict[str, Any], keys: Iterable[str]) -> str:
    for key in keys:
        value = _text(source.get(key))
        if value:
            return value
    return ''


def _date_only(value: str) -> str:
    if not value:
        return ''
    value = value.strip()
    candidate = value[:10]
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', candidate):
        try:
            return date.fromisoformat(candidate).isoformat()
        except ValueError:
            return ''
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00')).date().isoformat()
    except ValueError:
        match = re.search(r'\d{4}-\d{2}-\d{2}', value)
        if not match:
            return ''
        try:
            return date.fromisoformat(match.group(0)).isoformat()
        except ValueError:
            return ''


def _lesson_date(lesson: dict[str, Any]) -> str:
    direct = _date_only(_first_text(lesson, ('lesson_date', 'date', 'start_datetime')))
    if direct:
        return direct
    period = lesson.get('period')
    if isinstance(period, dict):
        return _date_only(_first_text(period, ('start', 'end')))
    return _date_only(_text(period))


def _safe_attachment_url(value: Any) -> str:
    # API/debug exports may escape URL separators as ``https\\://`` or
    # ``https:\\/\\/``. Decode only serialization escapes and HTML entities;
    # never percent-decode the path/query because tokens and filenames must
    # remain byte-for-byte intact.
    raw = html.unescape(_text(value)).strip().strip("\"'<>")
    raw = raw.replace('\\:', ':').replace('\\/', '/')
    if not raw or len(raw) > 4096 or '\\' in raw:
        return ''
    if raw.startswith('//'):
        raw = 'https:' + raw
    elif raw.startswith('/'):
        raw = urljoin('https://www.gosuslugi.ru/', raw)
    elif raw.casefold().startswith('www.'):
        raw = 'https://' + raw
    try:
        parsed = urlsplit(raw)
        if parsed.scheme.casefold() != 'https' or not parsed.hostname:
            return ''
        if parsed.username or parsed.password:
            return ''
        host = parsed.hostname.casefold().rstrip('.')
        if host in {'localhost', 'localhost.localdomain'} or host.endswith('.local'):
            return ''
        try:
            address = ipaddress.ip_address(host)
            if address.is_private or address.is_loopback or address.is_link_local or address.is_reserved:
                return ''
        except ValueError:
            if '.' not in host:
                return ''
        return urlunsplit(('https', parsed.netloc, parsed.path, parsed.query, ''))
    except ValueError:
        return ''


def _safe_attachments(value: Any) -> list[dict[str, str]]:
    """Find real HTTPS file links in direct fields and nested portal DTOs.

    Portal versions use different casing and names for attachment URL fields,
    so the extractor accepts url/link/href/download/uri suffixes while still
    validating every resulting address.
    """
    result: list[dict[str, str]] = []
    seen: set[str] = set()
    url_keys = set(MATERIAL_URL_KEYS) | {
        'material', 'file', 'source', 'content', 'resource', 'original',
    }

    def is_url_key(key: Any) -> bool:
        normalized = str(key).casefold().replace('-', '_')
        return (
            normalized in url_keys
            or normalized.endswith(('_url', '_uri', '_link', '_href', '_download'))
            or normalized in {'url', 'uri', 'link', 'href', 'download'}
        )

    def add(url_value: Any, label: str, metadata: dict[str, Any] | None = None) -> None:
        url = _safe_attachment_url(url_value)
        if not url or url in seen:
            return
        name = label or unquote(urlsplit(url).path.rsplit('/', 1)[-1]) or 'Файл для скачивания'
        extension = _first_text(metadata or {}, ('extension',)).lstrip('.')
        if extension and '.' not in name.rsplit('/', 1)[-1]:
            name = f'{name}.{extension}'
        attachment = {'name': name[:240], 'url': url}
        mime_type = _first_text(metadata or {}, ('mime_type', 'content_type', 'contentType'))
        size = _first_text(metadata or {}, ('size', 'file_size', 'fileSize'))
        if mime_type:
            attachment['mime_type'] = mime_type[:100]
        if size:
            attachment['size'] = size[:40]
        if bool((metadata or {}).get('open_in_portal')):
            attachment['open_in_portal'] = '1'
        result.append(attachment)
        seen.add(url)

    def walk(node: Any, depth: int = 0, parent_key: str = '', inherited_name: str = '') -> None:
        if depth > 9 or node is None:
            return
        if isinstance(node, str):
            raw = node.strip()
            if raw[:1] in '{[':
                try:
                    decoded = json.loads(raw)
                except (json.JSONDecodeError, TypeError):
                    decoded = None
                if isinstance(decoded, (dict, list)):
                    walk(decoded, depth + 1, parent_key, inherited_name)
                    return
            if is_url_key(parent_key) or raw.casefold().startswith(('https://', '//', '/')):
                add(raw, inherited_name)
            return
        if isinstance(node, list):
            for item in node:
                walk(item, depth + 1, parent_key, inherited_name)
            return
        if not isinstance(node, dict):
            return

        label = _first_text(node, MATERIAL_LABEL_KEYS) or inherited_name
        # Some DTOs wrap a primitive link in {link: {value: "https://..."}}
        # or {downloadUrl: {href: {value: "..."}}}. Resolve these wrappers
        # while the parent field is known to be URL-like.
        if is_url_key(parent_key):
            for key, child in node.items():
                if str(key).casefold() in {'value', 'url', 'href', 'uri', 'link', 'download'}:
                    if isinstance(child, str):
                        add(child, label, node)
                    elif isinstance(child, (dict, list)):
                        walk(child, depth + 1, str(key), label)
        # Read all URL-like properties case-insensitively; values may be nested
        # objects such as {download: {href: ...}} instead of plain strings.
        for key, child in node.items():
            if is_url_key(key):
                if isinstance(child, str):
                    add(child, label, node)
                elif isinstance(child, (dict, list)):
                    walk(child, depth + 1, str(key), label)
        # Traverse nested DTO structures too: e.g. additionalContent.file.link.
        for key, child in node.items():
            if isinstance(child, (dict, list)):
                walk(child, depth + 1, str(key), label)
            elif isinstance(child, str) and is_url_key(key):
                walk(child, depth + 1, str(key), label)

    walk(value)
    return result


def _safe_materials(value: Any) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()

    def walk(node: Any, depth: int = 0) -> None:
        if depth > 4:
            return
        if isinstance(node, str):
            label = _text(node)
            parsed_url = _safe_attachment_url(label)
            if parsed_url:
                label = unquote(urlsplit(parsed_url).path.rsplit('/', 1)[-1]) or 'Файл'
            if label and label.casefold() not in seen and len(label) <= 240:
                seen.add(label.casefold())
                result.append(label)
            return
        if isinstance(node, list):
            for item in node:
                walk(item, depth + 1)
            return
        if isinstance(node, dict):
            label = _first_text(node, MATERIAL_LABEL_KEYS)
            if label:
                ext = _first_text(node, ('extension',))
                if ext and not label.casefold().endswith('.' + ext.casefold().lstrip('.')):
                    label = f'{label}.{ext.lstrip(".")}'
                if label.casefold() not in seen:
                    seen.add(label.casefold())
                    result.append(label[:240])
            else:
                for key, child in node.items():
                    if str(key).casefold() in {'items', 'files', 'materials', 'attachments', 'documents'}:
                        walk(child, depth + 1)

    walk(value)
    return result


def _is_no_homework(description: str) -> bool:
    normalized = re.sub(r'[\s.,;:!?]+', ' ', description.casefold()).strip()
    return bool(normalized) and normalized.replace('без задания', '').strip() == ''


def _stable_key(raw: dict[str, Any]) -> str:
    source_id = _field(raw, ('id', 'obj_id', 'homeworks_id'))
    if _text(source_id):
        basis = 'fgis-homework:' + _text(source_id)
    else:
        basis = '|'.join((
            _text(_field(raw, ('subject_name',))),
            _date_only(_text(_field(raw, ('issue_date',)))),
            _date_only(_text(_field(raw, ('plan_ready_date', 'due_date', 'deadline')))),
            _text(_field(raw, ('description', 'homework_description', 'text'))),
        ))
    return hashlib.sha256(basis.encode('utf-8')).hexdigest()


def _field(source: dict[str, Any], names: Iterable[str]) -> Any:
    """Read a field without depending on the API's key capitalization."""
    lowered = {str(key).casefold(): value for key, value in source.items()}
    for name in names:
        value = lowered.get(name.casefold())
        if value not in (None, '', [], {}):
            return value
    return None


def _iter_datamart_tables(root: Any):
    stack = [root]
    visited: set[int] = set()
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            marker = id(node)
            if marker in visited:
                continue
            visited.add(marker)
            stack.extend(reversed(node))
            continue
        if not isinstance(node, dict):
            continue
        marker = id(node)
        if marker in visited:
            continue
        visited.add(marker)
        lowered = {str(key).casefold(): value for key, value in node.items()}
        obj_type = _text(lowered.get('obj_type')).casefold()
        data = lowered.get('data')
        if obj_type and isinstance(data, list):
            yield obj_type, [row for row in data if isinstance(row, dict)]
        stack.extend(reversed([value for value in node.values() if isinstance(value, (dict, list))]))


def extract_material_context(root: Any) -> tuple[dict[str, list[dict[str, str]]], dict[str, list[str]], dict[str, list[dict[str, str]]]]:
    """Extract cross-table links from Materials, Homeworks_Materials and Homeworks_Students.

    IDs are used only for the in-memory join. They are never added to sanitized
    homework records or exported captures.
    """
    material_catalog: dict[str, list[dict[str, str]]] = {}
    homework_materials: dict[str, list[str]] = {}
    homework_links: dict[str, list[dict[str, str]]] = {}
    for obj_type, rows in _iter_datamart_tables(root):
        for row in rows:
            material_id = _text(_field(row, ('id', 'material_id', 'materials_id')))
            homework_id = _text(_field(row, HOMEWORK_ID_KEYS))
            lesson_id = _text(_field(row, LESSON_ID_KEYS))
            linked_material_id = _text(_field(row, MATERIAL_ID_KEYS))

            # Material catalog: Materials.id -> Materials.link + Materials.name.
            if 'material' in obj_type and not ('homework' in obj_type and homework_id and linked_material_id):
                attachments = _safe_attachments(row)
                if attachments:
                    catalog_keys = [material_id]
                    # Some regional feeds include only a filename in the homework
                    # row, while Materials.link is delivered in a separate table.
                    # Keep a normalized filename alias alongside the real ID.
                    for label_key in MATERIAL_LABEL_KEYS:
                        name_ref = _material_name_ref(_field(row, (label_key,)))
                        if name_ref:
                            catalog_keys.append(name_ref)
                    for catalog_key in dict.fromkeys(key for key in catalog_keys if key):
                        material_catalog.setdefault(catalog_key, [])
                        for item in attachments:
                            if item not in material_catalog[catalog_key]:
                                material_catalog[catalog_key].append(item)

            # Homeworks_Materials is a relation table; resolve it against Materials.
            if homework_id and linked_material_id:
                refs = homework_materials.setdefault(homework_id, [])
                if linked_material_id not in refs:
                    refs.append(linked_material_id)
            # Some regional feeds attach a file to the issue/ready lesson and
            # expose it through Lessons_Materials rather than Homeworks_Materials.
            if lesson_id and linked_material_id and 'lesson' in obj_type and 'material' in obj_type:
                lesson_refs = homework_materials.setdefault('lesson:' + lesson_id, [])
                if linked_material_id not in lesson_refs:
                    lesson_refs.append(linked_material_id)

            # Homeworks_Students and Additional_content may contain direct links.
            if homework_id:
                direct = _safe_attachments([
                    # Keep provider_name attached to provider_url before the
                    # generic URL field is visited; a provider URL is still a
                    # normal HTTPS resource first. The downloader tries the
                    # authenticated session and falls back to the browser only
                    # when the server actually returns an access page.
                    {'name': _field(row, ('provider_name', 'name')), 'url': _field(row, ('provider_url',))},
                    _field(row, ('link', 'url', 'download_url', 'file_url', 'provider_url')),
                    _field(row, ('additional_content',)),
                ])
                if direct:
                    target = homework_links.setdefault(homework_id, [])
                    for item in direct:
                        if item not in target:
                            target.append(item)
    return material_catalog, homework_materials, homework_links


def _collect_material_refs(value: Any, depth: int = 0) -> list[str]:
    """Collect material IDs and filename references from a homework material field."""
    if depth > 6:
        return []
    refs: list[str] = []
    if isinstance(value, list):
        for item in value:
            refs.extend(_collect_material_refs(item, depth + 1))
    elif isinstance(value, str):
        raw = _text(value)
        # Plain filenames are also valid join keys when the regional payload
        # does not expose material_id in the homework object.
        if raw and not _safe_attachment_url(raw):
            name_ref = _material_name_ref(raw)
            if name_ref:
                refs.append(name_ref)
    elif isinstance(value, dict):
        for key, child in value.items():
            normalized = str(key).casefold()
            if normalized in MATERIAL_ID_KEYS or normalized in {'material_id', 'materials_id', 'id'}:
                if isinstance(child, list):
                    refs.extend(_text(item) for item in child if _text(item))
                elif _text(child):
                    refs.append(_text(child))
            elif normalized in MATERIAL_LABEL_KEYS:
                name_ref = _material_name_ref(child)
                if name_ref:
                    refs.append(name_ref)
            elif normalized in MATERIAL_NESTED_KEYS and isinstance(child, (dict, list, str)):
                refs.extend(_collect_material_refs(child, depth + 1))
    return list(dict.fromkeys(ref for ref in refs if ref))


def _sanitize_fgis_homework(
    raw: Any,
    material_catalog: dict[str, list[dict[str, str]]] | None = None,
    homework_materials: dict[str, list[str]] | None = None,
    homework_links: dict[str, list[dict[str, str]]] | None = None,
) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    description = _text(_field(raw, ('description', 'homework_description', 'text')))
    if not description or _is_no_homework(description):
        return None
    subject = _text(_field(raw, ('subject_name', 'subject')))
    issue_date = _date_only(_text(_field(raw, ('issue_date',))))
    ready_date = _date_only(_text(_field(raw, ('plan_ready_date', 'due_date', 'deadline'))))
    if not subject or not (ready_date or issue_date):
        return None

    homework_id = _text(_field(raw, ('id', 'homework_id', 'homeworks_id')))
    catalog = material_catalog or {}
    relations = homework_materials or {}
    link_map = homework_links or {}
    attachment_sources = [
        _field(raw, ('materials',)), _field(raw, ('attachments',)), _field(raw, ('files',)),
        _field(raw, ('documents',)), _field(raw, ('links',)), _field(raw, ('link',)), _field(raw, ('url',)),
        _field(raw, ('download_url',)), _field(raw, ('file_url',)), _field(raw, ('provider_url',)),
        _field(raw, ('material_url',)), _field(raw, ('additional_content',)),
    ]
    attachments = _safe_attachments(attachment_sources)

    materials_raw = _field(raw, ('materials',))
    refs = _collect_material_refs(materials_raw)
    refs.extend(_collect_material_refs(_field(raw, ('attachments',))))
    refs.extend(_collect_material_refs(_field(raw, ('files',))))
    raw_material_ids = _field(raw, MATERIAL_ID_KEYS)
    if isinstance(raw_material_ids, list):
        refs.extend(_text(item) for item in raw_material_ids if _text(item))
    elif _text(raw_material_ids):
        refs.append(_text(raw_material_ids))
    if homework_id:
        refs.extend(relations.get(homework_id, []))
        attachments.extend(link_map.get(homework_id, []))
    for lesson_id in (
        _text(_field(raw, HOMEWORK_LESSON_KEYS)),
        _text(_field(raw, ('ready_lesson_id',))),
    ):
        if lesson_id:
            refs.extend(relations.get('lesson:' + lesson_id, []))
    for material_id in dict.fromkeys(refs):
        attachments.extend(catalog.get(material_id, []))

    unique_attachments: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for item in attachments:
        url = _safe_attachment_url(item.get('url'))
        if not url or url in seen_urls:
            continue
        safe_item = dict(item)
        safe_item['url'] = url
        seen_urls.add(url)
        unique_attachments.append(safe_item)

    materials = _safe_materials(materials_raw if materials_raw is not None else [])
    known_ids = set(refs)
    materials = [item for item in materials if item not in known_ids]
    for item in unique_attachments:
        name = _text(item.get('name'))
        if name and name.casefold() not in {value.casefold() for value in materials}:
            materials.append(name[:240])

    row: dict[str, Any] = {
        'subject_name': subject[:160],
        'description': description[:4000],
        'issue_date': issue_date,
        'plan_ready_date': ready_date,
        'materials': materials,
        'attachments': unique_attachments,
        '_local_key': _stable_key(raw),
    }
    created = _date_only(_text(_field(raw, ('create_datetime',))))
    sent = _date_only(_text(_field(raw, ('send_datetime',))))
    if created:
        row['create_date'] = created
    if sent:
        row['send_date'] = sent
    return row


def extract_homework_source_payload(parsed: Any) -> list[dict[str, Any]]:
    """Keep only task/lesson rows in memory for late material-table joins."""
    result: list[dict[str, Any]] = []
    for obj_type, rows in _iter_datamart_tables(parsed):
        if obj_type == 'student_lessons':
            selected = rows
        elif obj_type in {'student_homeworks_materials', 'student_homeworks', 'student_homeworks_students'}:
            selected = [row for row in rows if _text(_field(row, ('description',))) ]
        else:
            continue
        if selected:
            result.append({'obj_type': obj_type, 'data': selected})
    return result


def sanitize_homework_objects(
    parsed: Any,
    material_catalog: dict[str, list[dict[str, str]]] | None = None,
    homework_materials: dict[str, list[str]] | None = None,
    homework_links: dict[str, list[dict[str, str]]] | None = None,
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen_nodes: set[int] = set()
    seen_rows: set[str] = set()

    local_catalog, local_relations, local_homework_links = extract_material_context(parsed)
    merged_catalog = {key: list(value) for key, value in (material_catalog or {}).items()}
    merged_relations = {key: list(value) for key, value in (homework_materials or {}).items()}
    merged_links = {key: list(value) for key, value in (homework_links or {}).items()}
    for source, target in ((local_catalog, merged_catalog), (local_relations, merged_relations), (local_homework_links, merged_links)):
        for key, items in source.items():
            target.setdefault(key, [])
            target[key].extend(item for item in items if item not in target[key])

    def clean_legacy(node: Any, depth: int = 0) -> Any:
        if depth > 7:
            return None
        if isinstance(node, list):
            return [item for value in node if (item := clean_legacy(value, depth + 1)) is not None]
        if isinstance(node, dict):
            safe: dict[str, Any] = {}
            for key, value in node.items():
                normalized = str(key).casefold()
                if normalized not in SAFE_KEYS:
                    continue
                item = clean_legacy(value, depth + 1)
                if item not in (None, '', [], {}):
                    safe[normalized] = item
            return safe
        if isinstance(node, (str, int, float, bool)):
            return node
        return None

    def walk(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                walk(item)
            return
        if not isinstance(node, dict):
            return
        marker = id(node)
        if marker in seen_nodes:
            return
        seen_nodes.add(marker)
        lowered = {str(key).casefold(): value for key, value in node.items()}
        obj_type = str(lowered.get('obj_type') or '').casefold()
        data = lowered.get('data')
        if isinstance(data, list) and obj_type in {
            'student_homeworks_materials', 'student_homeworks', 'student_homeworks_students',
        }:
            for raw in data:
                if not isinstance(raw, dict):
                    continue
                # The student_homeworks_materials object can also contain relation
                # rows; only rows with a real task description become homework cards.
                if not _text(_field(raw, ('description', 'homework_description', 'text'))):
                    continue
                row = _sanitize_fgis_homework(
                    raw, merged_catalog, merged_relations, merged_links,
                )
                if row and row['_local_key'] not in seen_rows:
                    seen_rows.add(row['_local_key'])
                    result.append(row)
        elif obj_type == 'student_lessons' and isinstance(data, list):
            for lesson in data:
                if isinstance(lesson, dict):
                    safe = clean_legacy(lesson)
                    if isinstance(safe, dict) and safe and not _is_no_homework(
                            _first_text(safe, ('description',))):
                        # Preserve direct lesson materials where the legacy schema
                        # includes them; attachment URLs are validated again here.
                        safe['attachments'] = _safe_attachments([
                            safe.get('materials'), safe.get('attachments'), safe.get('files'),
                            safe.get('documents'), safe.get('links'), safe.get('link'),
                        ])
                        result.append(safe)
        for value in node.values():
            if isinstance(value, (dict, list)):
                walk(value)

    walk(parsed)
    return result


def sanitize_lesson_objects(
    parsed: Any,
    material_catalog: dict[str, list[dict[str, str]]] | None = None,
    homework_materials: dict[str, list[str]] | None = None,
    homework_links: dict[str, list[dict[str, str]]] | None = None,
) -> list[dict[str, Any]]:
    return sanitize_homework_objects(parsed, material_catalog, homework_materials, homework_links)


def _walk_task_values(node: Any, parent_key: str = '', depth: int = 0):
    if depth > 8:
        return
    if isinstance(node, list):
        for item in node:
            yield from _walk_task_values(item, parent_key, depth + 1)
    elif isinstance(node, dict):
        for key, value in node.items():
            normalized = str(key).casefold()
            if normalized in TASK_KEYS:
                if isinstance(value, list):
                    for item in value:
                        yield item, normalized
                elif value not in (None, ''):
                    yield value, normalized
            if isinstance(value, (dict, list)):
                yield from _walk_task_values(value, normalized, depth + 1)


def extract_homework(lesson_payload: Any) -> list[HomeworkRecord]:
    lessons = lesson_payload if isinstance(lesson_payload, list) else [lesson_payload]
    records: list[HomeworkRecord] = []
    seen: set[str] = set()
    for lesson in lessons:
        if not isinstance(lesson, dict):
            continue
        subject = _first_text(lesson, ('subject_name', 'subject')) or 'Предмет не указан'
        if 'plan_ready_date' in lesson or '_local_key' in lesson:
            description = _text(lesson.get('description'))
            if not description or _is_no_homework(description):
                continue
            issue_date = _date_only(_text(lesson.get('issue_date')))
            due_date = _date_only(_text(lesson.get('plan_ready_date')))
            materials = tuple(_safe_materials(lesson.get('materials', [])))
            title = description[:70] if description else 'Домашнее задание'
            stable = _text(lesson.get('_local_key')) or _stable_key(lesson)
            key = stable if re.fullmatch(r'[0-9a-f]{64}', stable) else hashlib.sha256(
                ('homework:' + stable).encode('utf-8')).hexdigest()
            if key in seen:
                continue
            seen.add(key)
            records.append(HomeworkRecord(
                local_key=key, subject=subject, title=title[:180],
                description=description[:4000], due_date=due_date,
                lesson_date=due_date or issue_date, status='',
                issue_date=issue_date, materials=materials,
                attachments=tuple(_safe_attachments([lesson.get('materials', []), lesson.get('attachments', []), lesson.get('files', []), lesson.get('documents', []), lesson.get('links', [])])),
            ))
            continue

        lesson_date = _lesson_date(lesson)
        for task, task_key in _walk_task_values(lesson):
            if isinstance(task, dict):
                title = _first_text(task, TITLE_KEYS)
                description = _first_text(task, TEXT_KEYS)
                due_date = _date_only(_first_text(task, LEGACY_DATE_KEYS)) or lesson_date
                status = _first_text(task, ('status',))
                completed = task.get('done') is True or task.get('is_completed') is True or task.get('completed') is True
                if completed:
                    status = 'Выполнено'
                source_id = task.get('id') or task.get('homework_id') or task.get('task_id')
            else:
                title = ''
                description = _text(task)
                due_date = lesson_date
                status = ''
                source_id = None
            if not description or _is_no_homework(description):
                continue
            if not title:
                title = description[:70] if description else 'Домашнее задание'
            stable = str(source_id) if source_id not in (None, '') else '|'.join((subject, due_date, title, description))
            key = hashlib.sha256(('homework:' + stable).encode('utf-8')).hexdigest()
            if key in seen:
                continue
            seen.add(key)
            records.append(HomeworkRecord(
                local_key=key, subject=subject, title=title[:180],
                description=description[:4000], due_date=due_date,
                lesson_date=lesson_date, status=status[:80],
                materials=tuple(_safe_materials([lesson, task])),
                attachments=tuple(_safe_attachments([
                    lesson.get('materials', []), lesson.get('attachments', []), lesson.get('files', []),
                    lesson.get('documents', []), lesson.get('links', []),
                    *([task.get(key, []) for key in ('materials', 'attachments', 'files', 'documents', 'links')]
                      if isinstance(task, dict) else []),
                ])),
            ))
    return records


class HomeworkDatabase:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute('PRAGMA journal_mode=WAL')
        self.connection.execute('''
            CREATE TABLE IF NOT EXISTS homework (
                local_key TEXT PRIMARY KEY,
                subject TEXT NOT NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                due_date TEXT NOT NULL DEFAULT '',
                lesson_date TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL,
                issue_date TEXT NOT NULL DEFAULT '',
                materials_json TEXT NOT NULL DEFAULT '[]',
                attachments_json TEXT NOT NULL DEFAULT '[]'
            )
        ''')
        columns = {row['name'] for row in self.connection.execute('PRAGMA table_info(homework)')}
        if 'issue_date' not in columns:
            self.connection.execute("ALTER TABLE homework ADD COLUMN issue_date TEXT NOT NULL DEFAULT ''")
        if 'materials_json' not in columns:
            self.connection.execute("ALTER TABLE homework ADD COLUMN materials_json TEXT NOT NULL DEFAULT '[]'")
        if 'attachments_json' not in columns:
            self.connection.execute("ALTER TABLE homework ADD COLUMN attachments_json TEXT NOT NULL DEFAULT '[]'")
        self.connection.execute('CREATE INDEX IF NOT EXISTS idx_homework_due ON homework(due_date)')
        self.connection.commit()

    def import_capture(self, path: str | Path) -> int:
        file_path = Path(path)
        try:
            parsed = json.loads(file_path.read_text(encoding='utf-8-sig'))
        except (OSError, UnicodeError) as exc:
            LOGGER.exception('Не удалось прочитать захват домашнего задания: %s', file_path)
            raise ValueError(f'Не удалось прочитать файл домашнего задания: {file_path.name}') from exc
        except json.JSONDecodeError as exc:
            LOGGER.exception('Файл захвата домашнего задания содержит некорректный JSON: %s', file_path)
            raise ValueError(f'Файл домашнего задания повреждён или содержит некорректный JSON: {file_path.name}') from exc
        source = parsed.get('homework_data', []) if isinstance(parsed, dict) else []
        if not source:
            source = sanitize_homework_objects(parsed)
        records = extract_homework(source)
        if not records:
            return 0
        now = datetime.now().isoformat(timespec='seconds')
        with self.connection:
            for record in records:
                self.connection.execute('''
                    INSERT INTO homework(local_key, subject, title, description, due_date, lesson_date,
                                         status, updated_at, issue_date, materials_json, attachments_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(local_key) DO UPDATE SET
                      subject=excluded.subject, title=excluded.title,
                      description=excluded.description, due_date=excluded.due_date,
                      lesson_date=excluded.lesson_date, status=excluded.status,
                      updated_at=excluded.updated_at, issue_date=excluded.issue_date,
                      materials_json=CASE WHEN excluded.materials_json != '[]' THEN excluded.materials_json ELSE homework.materials_json END,
                      attachments_json=CASE WHEN excluded.attachments_json != '[]' THEN excluded.attachments_json ELSE homework.attachments_json END
                ''', (record.local_key, record.subject, record.title, record.description,
                      record.due_date, record.lesson_date, record.status, now,
                      record.issue_date, json.dumps(record.materials, ensure_ascii=False),
                      json.dumps(record.attachments, ensure_ascii=False)))
        return len(records)

    def get_records(self) -> list[HomeworkRecord]:
        rows = self.connection.execute('''
            SELECT local_key, subject, title, description, due_date, lesson_date,
                   status, issue_date, materials_json, attachments_json
            FROM homework ORDER BY due_date ASC, subject COLLATE NOCASE ASC, title COLLATE NOCASE ASC
        ''').fetchall()
        records: list[HomeworkRecord] = []
        for row in rows:
            values = dict(row)
            try:
                values['materials'] = tuple(json.loads(values.pop('materials_json') or '[]'))
            except (TypeError, json.JSONDecodeError):
                values['materials'] = ()
                values.pop('materials_json', None)
            try:
                parsed_attachments = json.loads(values.pop('attachments_json') or '[]')
                values['attachments'] = tuple(
                    item for item in parsed_attachments
                    if isinstance(item, dict) and _safe_attachment_url(item.get('url'))
                )
            except (TypeError, json.JSONDecodeError):
                values['attachments'] = ()
                values.pop('attachments_json', None)
            records.append(HomeworkRecord(**values))
        return records

    def replace_records(self, records: Iterable[HomeworkRecord]) -> int:
        """Replace the current homework snapshot in one SQLite transaction."""
        rows = list(records)
        now = datetime.now().isoformat(timespec='seconds')
        with self.connection:
            self.connection.execute('DELETE FROM homework')
            for record in rows:
                self.connection.execute('''
                    INSERT INTO homework(local_key, subject, title, description, due_date, lesson_date,
                                         status, updated_at, issue_date, materials_json, attachments_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''', (record.local_key, record.subject, record.title, record.description,
                      record.due_date, record.lesson_date, record.status, now, record.issue_date,
                      json.dumps(record.materials, ensure_ascii=False),
                      json.dumps(record.attachments, ensure_ascii=False)))
        return len(rows)

    def clear(self) -> None:
        with self.connection:
            self.connection.execute('DELETE FROM homework')

    def backup_to(self, path: str | Path) -> None:
        """Create a consistent copy of the active homework database."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        destination = sqlite3.connect(target)
        try:
            self.connection.backup(destination)
        finally:
            destination.close()

    def close(self) -> None:
        self.connection.close()