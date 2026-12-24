from __future__ import annotations

from datetime import date, datetime, timedelta
from math import ceil, floor, isfinite, log10
import logging
from typing import Any, Iterable

from grade_core import GradeRecord

MONTHS_SHORT = ('янв', 'фев', 'мар', 'апр', 'май', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек')
ALL_SUBJECTS = 'Все предметы'
_PERIOD_DAYS = {'week': 7, 'month': 30, 'quarter': 92, 'year': 365}
LOGGER = logging.getLogger(__name__)


def _parse_record_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    raw = str(value or '').strip()
    if not raw:
        return None

    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        pass

    for pattern in ('%d.%m.%Y', '%d/%m/%Y', '%Y/%m/%d', '%d-%m-%Y'):
        try:
            return datetime.strptime(raw[:10], pattern).date()
        except ValueError:
            continue

    try:
        return datetime.fromisoformat(raw.replace('Z', '+00:00')).date()
    except ValueError:
        return None


def _grade_value(value: Any) -> float | None:
    if isinstance(value, bool):
        LOGGER.debug('Пропущено логическое значение вместо оценки: %r', value)
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        LOGGER.debug('Пропущено нечисловое значение оценки: %r', value)
        return None
    if not isfinite(number) or not 0 <= number <= 100:
        LOGGER.warning('Оценка вне поддерживаемого диапазона 0..100 пропущена: %r', value)
        return None
    return number


def _month_start(value: date) -> date:
    return date(value.year, value.month, 1)


def _next_month(value: date) -> date:
    return date(value.year + (1 if value.month == 12 else 0), 1 if value.month == 12 else value.month + 1, 1)


def _axis_parameters(values: list[float]) -> tuple[float, float, list[float]]:
    if not values:
        return 1.5, 5.5, [2.0, 3.0, 4.0, 5.0]

    low = min(values)
    high = max(values)
    if 1.5 <= low and high <= 5.5:
        return 1.5, 5.5, [2.0, 3.0, 4.0, 5.0]

    spread = high - low
    margin = max(spread * 0.16, max(abs(low), abs(high), 1.0) * 0.035, 0.15)
    raw_low = low - margin
    raw_high = high + margin
    raw_step = max((raw_high - raw_low) / 4.0, 0.1)
    magnitude = 10 ** floor(log10(raw_step))
    scaled = raw_step / magnitude
    nice = 1 if scaled <= 1 else 2 if scaled <= 2 else 2.5 if scaled <= 2.5 else 5 if scaled <= 5 else 10
    step = nice * magnitude
    axis_min = floor(raw_low / step) * step
    axis_max = ceil(raw_high / step) * step
    if axis_max <= axis_min:
        axis_min, axis_max = low - 0.5, high + 0.5
    ticks: list[float] = []
    cursor = axis_min
    while cursor <= axis_max + step * 0.25 and len(ticks) < 8:
        ticks.append(round(cursor, 8))
        cursor += step
    return axis_min, axis_max, ticks


def build_performance_series(
    records: Iterable[GradeRecord],
    *,
    subject: str = ALL_SUBJECTS,
    period: str = 'month',
    today: date | None = None,
) -> dict[str, Any]:
    """Build a chronological cumulative-average line from actual mark dates.

    Week/month/year use rolling calendar windows. Quarter prefers the latest
    school-quarter value stored in GradeRecord.period; when the diary does not
    provide quarter labels it falls back to the last 92 days. A point is emitted
    for every date containing marks, never for a synthetic/interpolated date.
    The final point therefore equals the arithmetic mean of the selected marks.
    """
    today = today or date.today()
    period = period if period in _PERIOD_DAYS else 'month'
    selected = [record for record in records if subject == ALL_SUBJECTS or record.subject == subject]

    undated_count = 0
    invalid_count = 0
    dated: list[tuple[date, float, str]] = []
    for record in selected:
        mark_date = _parse_record_date(record.date)
        grade = _grade_value(record.grade)
        if mark_date is None:
            undated_count += 1
            continue
        if grade is None:
            invalid_count += 1
            continue
        period_name = str(getattr(record, 'period', '') or '').strip()
        dated.append((mark_date, grade, period_name))

    empty_result = {
        'points': [], 'average': None, 'count': 0, 'start': None, 'end': None,
        'undated_count': undated_count, 'invalid_count': invalid_count,
        'granularity': None, 'axis_min': 1.5, 'axis_max': 5.5,
        'axis_ticks': [2.0, 3.0, 4.0, 5.0], 'shifted_to_data': False,
        'period_label': '', 'quarter_fallback': False,
    }
    if not dated:
        return empty_result

    dated.sort(key=lambda item: (item[0], item[1]))
    period_label = ''
    quarter_fallback = False
    shifted_to_data = False

    if period == 'quarter':
        quarter_rows = [item for item in dated if 'четверт' in item[2].casefold()]
        if quarter_rows:
            latest_quarter = max(
                {item[2] for item in quarter_rows},
                key=lambda label: max(day for day, _, name in quarter_rows if name == label),
            )
            dated = [item for item in quarter_rows if item[2] == latest_quarter]
            start = min(day for day, _, _ in dated)
            end = max(day for day, _, _ in dated)
            period_label = latest_quarter
        else:
            quarter_fallback = True
            days = _PERIOD_DAYS['quarter']
            latest_date = max(day for day, _, _ in dated if day <= today) if any(day <= today for day, _, _ in dated) else max(day for day, _, _ in dated)
            start = today - timedelta(days=days - 1)
            end = today
            if not any(start <= day <= end for day, _, _ in dated):
                end = latest_date
                start = end - timedelta(days=days - 1)
                shifted_to_data = True
            period_label = 'Последние 92 дня (четверть не указана в данных)'
    else:
        days = _PERIOD_DAYS[period]
        latest_date = max(day for day, _, _ in dated if day <= today) if any(day <= today for day, _, _ in dated) else max(day for day, _, _ in dated)
        start = today - timedelta(days=days - 1)
        end = today
        if not any(start <= day <= end for day, _, _ in dated):
            end = latest_date
            start = end - timedelta(days=days - 1)
            shifted_to_data = True
        period_label = {'week': 'Неделя', 'month': 'Месяц', 'year': 'Год'}[period]

    grouped: dict[date, list[float]] = {}
    for mark_date, grade, _name in dated:
        if start <= mark_date <= end:
            grouped.setdefault(mark_date, []).append(grade)

    points: list[dict[str, Any]] = []
    running_sum = 0.0
    running_count = 0
    for mark_day in sorted(grouped):
        values = grouped[mark_day]
        if not values:
            continue
        bucket_sum = sum(values)
        running_sum += bucket_sum
        running_count += len(values)
        points.append({
            'date': mark_day.isoformat(),
            'label': mark_day.strftime('%d.%m'),
            'average': running_sum / running_count,
            'bucket_average': bucket_sum / len(values),
            'count': len(values),
            'cumulative_count': running_count,
        })

    all_values = [grade for day, grade, _name in dated if start <= day <= end]
    average = sum(all_values) / len(all_values) if all_values else None
    axis_values = [float(point['average']) for point in points]
    axis_min, axis_max, axis_ticks = _axis_parameters(axis_values)
    return {
        'points': points,
        'average': average,
        'count': len(all_values),
        'start': start,
        'end': end,
        'undated_count': undated_count,
        'invalid_count': invalid_count,
        'granularity': 'day',
        'axis_min': axis_min,
        'axis_max': axis_max,
        'axis_ticks': axis_ticks,
        'shifted_to_data': shifted_to_data,
        'period_label': period_label,
        'quarter_fallback': quarter_fallback,
    }
