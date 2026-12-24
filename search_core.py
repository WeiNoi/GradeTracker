from __future__ import annotations

import unicodedata
from typing import Any, Iterable


def normalize_search_text(value: Any) -> str:
    text = unicodedata.normalize('NFKC', str(value or '')).casefold().replace('ё', 'е')
    return ' '.join(text.split())


def build_grade_search_index(records: Iterable[Any]) -> tuple[tuple[Any, str], ...]:
    """Pre-normalize record text once; keystrokes only perform substring checks."""
    index = []
    for record in records:
        text = ' '.join((
            getattr(record, 'subject', ''), getattr(record, 'topic', ''),
            getattr(record, 'work_type', ''), getattr(record, 'work_kind', ''),
            str(getattr(record, 'grade', '')),
            str(getattr(record, 'weight', '') or ''),
            getattr(record, 'period', ''),
        ))
        index.append((record, normalize_search_text(text)))
    return tuple(index)


def build_homework_search_index(records: Iterable[Any]) -> dict[str, str]:
    index: dict[str, str] = {}
    for record in records:
        names = ' '.join(str(item.get('name', '')) for item in getattr(record, 'attachments', ()))
        materials = ' '.join(getattr(record, 'materials', ()))
        text = ' '.join((
            getattr(record, 'subject', ''), getattr(record, 'title', ''),
            getattr(record, 'description', ''), materials, names,
        ))
        index[str(getattr(record, 'local_key', None) or id(record))] = normalize_search_text(text)
    return index


def search_matches(index: Iterable[tuple[Any, str]], query: str) -> list[Any]:
    needle = normalize_search_text(query)
    if not needle:
        return [record for record, _text in index]
    return [record for record, text in index if needle in text]