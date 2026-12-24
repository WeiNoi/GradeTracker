"""Atomic aggregation of grade pages into a complete local snapshot.

The portal does not expose a consistently present student identifier on every
marks page. Refresh therefore deliberately does not derive or require profile
keys: one explicit refresh replaces the currently open local dataset.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any, Iterable

from grade_core import GradeDatabase, extract_records


class GradeSnapshotBuffer:
    """Collect all grade pages for one refresh and replace the DB atomically."""

    def __init__(self) -> None:
        self._rows: dict[str, dict[str, Any]] = {}
        self._row_sequence = 0

    @property
    def row_count(self) -> int:
        return len(self._rows)

    def add_capture(self, rows: Iterable[dict[str, Any]], *_ignored: Any) -> int:
        """Append a page; legacy extra arguments are ignored, never used as IDs."""
        added = 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            clean = dict(row)
            stable = str(clean.get('_local_key') or clean.get('id') or clean.get('marks_id') or '').strip()
            if stable:
                # Deduplicate only by a real record key supplied by the portal.
                dedupe_key = 'portal-id:' + stable
                if dedupe_key not in self._rows:
                    added += 1
                self._rows[dedupe_key] = clean
            else:
                # An id-less mark stays id-less. Do not invent a hash key:
                # identical-looking rows can be distinct real assessments.
                self._row_sequence += 1
                self._rows[f'idless-row:{self._row_sequence}'] = clean
                added += 1
        return added

    def rows(self) -> list[dict[str, Any]]:
        return list(self._rows.values())

    def clear(self) -> None:
        self._rows.clear()

    def commit(self, database: GradeDatabase):
        rows = self.rows()
        if not rows:
            raise ValueError('Новое обновление не содержит оценок. Предыдущие данные сохранены.')

        database.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {'obj_type': 'student_marks', 'data': rows}
        handle = tempfile.NamedTemporaryFile(
            mode='w', encoding='utf-8', suffix='.json', prefix='.grade-snapshot-',
            dir=database.path.parent, delete=False,
        )
        snapshot_path = Path(handle.name)
        try:
            with handle:
                json.dump(payload, handle, ensure_ascii=False, separators=(',', ':'))
                handle.flush()
            expected_records = len(extract_records(payload))
            if expected_records <= 0:
                raise ValueError('В новом обновлении нет корректных числовых оценок. Предыдущие данные сохранены.')
            result = database.import_file(snapshot_path, replace=True)
            if not result.get('replaced'):
                raise RuntimeError('База не подтвердила полную замену оценок.')
            stored = database.get_records()
            if len(stored) != expected_records:
                raise RuntimeError(
                    f'Проверка базы не пройдена: ожидалось {expected_records} оценок, сохранено {len(stored)}.'
                )
            return stored
        finally:
            snapshot_path.unlink(missing_ok=True)