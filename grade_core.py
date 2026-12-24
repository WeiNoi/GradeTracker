from __future__ import annotations

import base64
import csv
import hashlib
import json
import math
import re
import sqlite3
import zlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable


@dataclass(slots=True)
class GradeRecord:
    api_key: str | None
    grade: float
    secondary_grade: float | None
    weight: float | None
    subject: str
    date: str
    period: str
    work_type: str
    work_kind: str
    scale: str
    topic: str = ''


def as_number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        raw = str(value).strip().replace(',', '.')
        if not raw:
            return None
        try:
            number = float(raw)
        except (TypeError, ValueError):
            return None
    return number if math.isfinite(number) else None


def clean_text(value: Any) -> str:
    if value is None:
        return ''
    if isinstance(value, (dict, list)):
        return ''
    return str(value).strip()


def _unwrap_api_scalar(value: Any) -> Any:
    """Unwrap scalar FGIS DTO wrappers such as {Value: 5} or {Text: ...}."""
    current = value
    for _ in range(4):
        if not isinstance(current, dict):
            break
        lowered = {str(key).casefold(): item for key, item in current.items()}
        replacement = next((lowered[key] for key in ('value', 'text', 'label', 'name', 'description')
                            if key in lowered and lowered[key] not in (None, '')), None)
        if replacement is None:
            break
        current = replacement
    return current


def normalise_period(value: Any) -> str:
    raw = clean_text(value)
    if not raw:
        return 'Не указан'
    match = re.search(
        r'(?<![A-Za-zА-Яа-я])\b(IV|III|II|I|[1-4])\s*(четверт\w*|полугоди\w*|триместр\w*)',
        raw,
        flags=re.IGNORECASE,
    )
    if match:
        return f"{match.group(1).upper()} {match.group(2).lower()}"
    return raw if len(raw) <= 64 else raw[-64:]


def _api_key(raw: dict[str, Any]) -> str | None:
    local_key = clean_text(raw.get('_local_key'))
    if re.fullmatch(r'[0-9a-fA-F]{64}', local_key):
        return local_key.lower()
    raw_id = raw.get('id') or raw.get('marks_id')
    if raw_id is None or str(raw_id).strip() == '':
        return None

    return hashlib.sha256(('mark:' + str(raw_id)).encode('utf-8')).hexdigest()


def normalise_record(raw: dict[str, Any]) -> GradeRecord | None:
    grade = as_number(_unwrap_api_scalar(raw.get('mark_value1')))
    if grade is None:
        return None

    weight = as_number(_unwrap_api_scalar(raw.get('weight')))
    secondary = as_number(_unwrap_api_scalar(raw.get('mark_value2')))
    subject = clean_text(_unwrap_api_scalar(raw.get('subject_name'))) or 'Предмет не указан'
    date_value = clean_text(_unwrap_api_scalar(raw.get('mark_date') or raw.get('create_datetime') or raw.get('send_datetime')))
    date = ''
    if date_value:
        candidate = date_value[:10]
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}', candidate):
            try:
                date = datetime.strptime(candidate, '%Y-%m-%d').date().isoformat()
            except ValueError:
                date = ''
        if not date:
            try:
                date = datetime.fromisoformat(date_value.replace('Z', '+00:00')).date().isoformat()
            except ValueError:
                date = ''

    period = normalise_period(
        _unwrap_api_scalar(raw.get('period_name') or raw.get('period_description') or raw.get('period_id'))
    )



    return GradeRecord(
        api_key=_api_key(raw),
        grade=grade,
        secondary_grade=secondary,
        weight=weight,
        subject=subject,
        date=date,
        period=period,
        work_type=clean_text(raw.get('work_type_description') or raw.get('work_type_code')),
        work_kind=clean_text(raw.get('work_kind')),
        scale=clean_text(raw.get('scale_description') or raw.get('scale_code')),
        topic=next((clean_text(raw.get(key)) for key in ('topic', 'topic_name', 'theme', 'theme_name', 'lesson_topic', 'work_topic', 'lesson_name', 'lesson_title', 'topic_description', 'work_name') if clean_text(raw.get(key))), ''),
    )


def iter_mark_objects(root: Any) -> Iterable[dict[str, Any]]:
    """Walk nested portal DTOs case-insensitively and return mark rows."""
    visited: set[int] = set()

    def walk(node: Any) -> Iterable[dict[str, Any]]:
        if isinstance(node, list):
            marker = id(node)
            if marker in visited:
                return
            visited.add(marker)
            for item in node:
                yield from walk(item)
            return

        if not isinstance(node, dict):
            return
        marker = id(node)
        if marker in visited:
            return
        visited.add(marker)

        lowered = {str(key).casefold(): value for key, value in node.items()}
        object_type = str(lowered.get('obj_type') or '').casefold()
        data = lowered.get('data')
        if object_type == 'student_marks' and isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    # Normalize field names while retaining the original values.
                    yield {str(key).casefold(): value for key, value in item.items()}
            for key, value in node.items():
                if str(key).casefold() != 'data':
                    yield from walk(value)
            return

        if (
            ('mark_value1' in lowered or 'mark_value2' in lowered)
            and 'subject_name' in lowered
        ):
            yield {str(key).casefold(): value for key, value in node.items()}
            return

        for value in node.values():
            yield from walk(value)

    yield from walk(root)


def _decode_har_text(content: Any) -> str | None:
    if not isinstance(content, dict) or not isinstance(content.get('text'), str):
        return None
    text = content['text']
    if content.get('encoding') == 'base64':
        try:
            blob = base64.b64decode(text)

            if blob.startswith(b'\x1f\x8b'):
                blob = zlib.decompress(blob, 16 + zlib.MAX_WBITS)
            elif blob.startswith(b'BZh'):
                import bz2
                blob = bz2.decompress(blob)
            return blob.decode('utf-8-sig', errors='replace')
        except Exception:
            return None
    return text


def extract_records(parsed: Any) -> list[GradeRecord]:
    mark_objects: list[dict[str, Any]] = []

    if isinstance(parsed, dict) and isinstance(parsed.get('log'), dict):
        entries = parsed['log'].get('entries', [])
        if isinstance(entries, list):
            datamart_entries = [
                entry for entry in entries
                if isinstance(entry, dict)
                and '/api/myschool/v1/datamart' in str(entry.get('request', {}).get('url', ''))
            ]
            candidates = datamart_entries or entries
            for entry in candidates:
                response = entry.get('response', {}) if isinstance(entry, dict) else {}
                body = _decode_har_text(response.get('content') if isinstance(response, dict) else None)
                if not body:
                    continue
                try:
                    response_json = json.loads(body)
                except json.JSONDecodeError:
                    continue
                mark_objects.extend(iter_mark_objects(response_json))
    else:
        if isinstance(parsed, str):

            try:
                parsed = json.loads(parsed)
            except json.JSONDecodeError:
                return []
        mark_objects.extend(iter_mark_objects(parsed))

    records: list[GradeRecord] = []
    seen_ids: set[str] = set()
    for raw in mark_objects:
        record = normalise_record(raw)
        if record is None:
            continue
        if record.api_key:
            if record.api_key in seen_ids:
                continue
            seen_ids.add(record.api_key)


        records.append(record)
    return records


def load_records_file(path: str | Path) -> tuple[list[GradeRecord], str]:
    file_path = Path(path)
    raw_bytes = file_path.read_bytes()
    digest = hashlib.sha256(raw_bytes).hexdigest()
    text = raw_bytes.decode('utf-8-sig', errors='replace')
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError('Файл не является корректным JSON/HAR. Нужен Response, а не Request Payload.') from exc
    records = extract_records(parsed)
    if not records:
        raise ValueError('В файле не найдены числовые оценки student_marks. Проверь, что сохранён ответ API datamart.')
    return records, digest


def _positive_weight(record: GradeRecord) -> float | None:
    if record.weight is None or not math.isfinite(record.weight) or record.weight <= 0:
        return None
    return record.weight


def calculate_metrics(records: Iterable[GradeRecord]) -> dict[str, Any]:
    items = list(records)
    plain_values = [r.grade for r in items if math.isfinite(r.grade)]
    weighted_pairs = [(r.grade, _positive_weight(r)) for r in items]
    weighted_pairs = [(grade, weight) for grade, weight in weighted_pairs if weight is not None]

    weight_sum = sum(weight for _, weight in weighted_pairs)
    weighted = (
        sum(grade * weight for grade, weight in weighted_pairs) / weight_sum
        if weight_sum > 0 else None
    )
    plain = sum(plain_values) / len(plain_values) if plain_values else None

    subjects: dict[str, list[GradeRecord]] = {}
    for record in items:
        subjects.setdefault(record.subject, []).append(record)
    subject_averages: list[float] = []
    subject_rows: list[dict[str, Any]] = []
    for name in sorted(subjects, key=str.casefold):
        group = subjects[name]
        group_pairs = [(r.grade, _positive_weight(r)) for r in group]
        group_pairs = [(g, w) for g, w in group_pairs if w is not None]
        group_weight_sum = sum(w for _, w in group_pairs)
        group_weighted = (
            sum(g * w for g, w in group_pairs) / group_weight_sum
            if group_weight_sum > 0 else None
        )
        group_plain_values = [r.grade for r in group if math.isfinite(r.grade)]
        group_plain = sum(group_plain_values) / len(group_plain_values) if group_plain_values else None
        if group_weighted is not None:
            subject_averages.append(group_weighted)
        subject_rows.append({
            'subject': name,
            'weighted': group_weighted,
            'plain': group_plain,
            'count': len(group),
            'weighted_count': len(group_pairs),
            'weight_sum': group_weight_sum,
        })

    mean_subject = sum(subject_averages) / len(subject_averages) if subject_averages else None
    # Highest weighted averages first; subjects without positive weights follow,
    # with a stable alphabetical order for equal values.
    subject_rows.sort(key=lambda row: (
        row['weighted'] is None,
        -(row['weighted'] if row['weighted'] is not None else 0.0),
        str(row['subject']).casefold(),
    ))
    return {
        'weighted': weighted,
        'mean_subject': mean_subject,
        'plain': plain,
        'count': len(items),
        'weighted_count': len(weighted_pairs),
        'weight_sum': weight_sum,
        'subject_count': len(subject_averages),
        'subjects': subject_rows,
    }




class GradeDatabase:
    def __init__(self, path: str | Path):
        self.path = Path(path)

        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute('PRAGMA foreign_keys = ON')
        self.connection.execute('PRAGMA journal_mode = WAL')
        self._create_schema()

    def _create_schema(self) -> None:
        self.connection.executescript('''
            CREATE TABLE IF NOT EXISTS grades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                api_key TEXT UNIQUE,
                grade REAL NOT NULL,
                secondary_grade REAL,
                weight REAL,
                subject TEXT NOT NULL,
                date TEXT NOT NULL DEFAULT '',
                period TEXT NOT NULL DEFAULT 'Не указан',
                work_type TEXT NOT NULL DEFAULT '',
                work_kind TEXT NOT NULL DEFAULT '',
                scale TEXT NOT NULL DEFAULT '',
                topic TEXT NOT NULL DEFAULT '',
                source_name TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_grades_date ON grades(date DESC);
            CREATE INDEX IF NOT EXISTS idx_grades_subject ON grades(subject);
            CREATE TABLE IF NOT EXISTS imported_files (
                file_hash TEXT PRIMARY KEY,
                file_name TEXT NOT NULL,
                imported_at TEXT NOT NULL,
                records_seen INTEGER NOT NULL DEFAULT 0
            );
        ''')
        columns = {row['name'] for row in self.connection.execute('PRAGMA table_info(grades)')}
        if 'topic' not in columns:
            self.connection.execute("ALTER TABLE grades ADD COLUMN topic TEXT NOT NULL DEFAULT ''")
        self.connection.execute('CREATE INDEX IF NOT EXISTS idx_grades_topic ON grades(topic)')
        self.connection.commit()

    def import_file(self, path: str | Path, *, replace: bool = False) -> dict[str, int | str | bool]:
        'Import a capture; replace=True makes it the complete current snapshot.'
        file_path = Path(path)
        raw_bytes = file_path.read_bytes()
        digest = hashlib.sha256(raw_bytes).hexdigest()
        try:
            parsed = json.loads(raw_bytes.decode('utf-8-sig'))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError('Файл не является корректным JSON/HAR.') from exc
        records = extract_records(parsed)
        # Never delete a previously valid snapshot because the portal returned
        # an empty/partial student_marks response. A replacement must contain
        # at least one valid, normalized grade record.
        if not records:
            raise ValueError(
                'В ответе дневника нет корректных оценок student_marks. '
                'Предыдущие оценки сохранены.'
            )

        existing_file = self.connection.execute(
            'SELECT 1 FROM imported_files WHERE file_hash = ?', (digest,)
        ).fetchone()
        if existing_file and not replace:
            return {
                'file': file_path.name, 'added': 0, 'updated': 0,
                'skipped': len(records), 'already_imported': True,
                'replaced': False,
            }

        added = 0
        updated = 0
        with self.connection:
            if replace:
                self.connection.execute('DELETE FROM grades')
                self.connection.execute('DELETE FROM imported_files')

            for record in records:
                values = (
                    record.api_key,
                    record.grade,
                    record.secondary_grade,
                    record.weight,
                    record.subject,
                    record.date,
                    record.period,
                    record.work_type,
                    record.work_kind,
                    record.scale,
                    record.topic,
                    file_path.name,
                )
                if record.api_key:
                    before = self.connection.execute(
                        'SELECT id FROM grades WHERE api_key = ?', (record.api_key,)
                    ).fetchone()
                    self.connection.execute('''
                        INSERT INTO grades (
                            api_key, grade, secondary_grade, weight, subject, date,
                            period, work_type, work_kind, scale, topic, source_name
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(api_key) DO UPDATE SET
                            grade=excluded.grade,
                            secondary_grade=excluded.secondary_grade,
                            weight=excluded.weight,
                            subject=excluded.subject,
                            date=excluded.date,
                            period=excluded.period,
                            work_type=excluded.work_type,
                            work_kind=excluded.work_kind,
                            scale=excluded.scale,
                            topic=excluded.topic,
                            source_name=excluded.source_name
                    ''', values)
                    if before:
                        updated += 1
                    else:
                        added += 1
                else:
                    self.connection.execute('''
                        INSERT INTO grades (
                            api_key, grade, secondary_grade, weight, subject, date,
                            period, work_type, work_kind, scale, topic, source_name
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ''', values)
                    added += 1
            self.connection.execute(
                'INSERT INTO imported_files(file_hash, file_name, imported_at, records_seen) VALUES (?, ?, ?, ?)',
                (digest, file_path.name, datetime.now().isoformat(timespec='seconds'), len(records)),
            )

        return {
            'file': file_path.name, 'added': added, 'updated': updated,
            'skipped': 0, 'already_imported': False, 'replaced': bool(replace),
        }


    def replace_records(self, records: Iterable[GradeRecord]) -> int:
        """Atomically replace every stored grade with a verified refresh snapshot."""
        items = list(records)
        if not items:
            raise ValueError('Новый набор оценок пуст. Предыдущие данные сохранены.')
        with self.connection:
            self.connection.execute('DELETE FROM grades')
            self.connection.execute('DELETE FROM imported_files')
            for record in items:
                self.connection.execute('''
                    INSERT INTO grades (
                        api_key, grade, secondary_grade, weight, subject, date,
                        period, work_type, work_kind, scale, topic, source_name
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(api_key) DO UPDATE SET
                        grade=excluded.grade,
                        secondary_grade=excluded.secondary_grade,
                        weight=excluded.weight,
                        subject=excluded.subject,
                        date=excluded.date,
                        period=excluded.period,
                        work_type=excluded.work_type,
                        work_kind=excluded.work_kind,
                        scale=excluded.scale,
                        topic=excluded.topic,
                        source_name=excluded.source_name
                ''', (
                    record.api_key, record.grade, record.secondary_grade, record.weight,
                    record.subject, record.date, record.period, record.work_type,
                    record.work_kind, record.scale, record.topic, 'refresh-snapshot',
                ))
        return len(items)

    def get_records(self) -> list[GradeRecord]:
        rows = self.connection.execute('''
            SELECT api_key, grade, secondary_grade, weight, subject, date, period,
                   work_type, work_kind, scale, topic
            FROM grades
            ORDER BY date DESC, subject COLLATE NOCASE ASC, id DESC
        ''').fetchall()
        return [GradeRecord(**dict(row)) for row in rows]

    def delete_all(self) -> None:
        with self.connection:
            self.connection.execute('DELETE FROM grades')
            self.connection.execute('DELETE FROM imported_files')

    def close(self) -> None:
        self.connection.close()