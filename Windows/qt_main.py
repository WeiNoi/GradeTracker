from __future__ import annotations

import csv
import hashlib
import hmac
import html
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import threading
import uuid
from datetime import date, timedelta, datetime
from pathlib import Path
from urllib.parse import urlsplit, parse_qsl
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, Signal, QPropertyAnimation, QEasingCurve, QRectF, QSize, QPointF, QEvent, QUrl
from PySide6.QtGui import QColor, QPainter, QPen, QPalette, QIcon, QPixmap, QPainterPath, QLinearGradient, QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QFrame, QLabel, QPushButton, QLineEdit, QAbstractButton,
    QVBoxLayout, QHBoxLayout, QGridLayout, QStackedWidget, QScrollArea,
    QCheckBox, QAbstractSpinBox, QSpinBox, QComboBox, QFileDialog, QMessageBox, QDialog,
    QGraphicsOpacityEffect, QGraphicsDropShadowEffect, QMenu, QSystemTrayIcon, QStyle,
    QListView, QStyledItemDelegate, QAbstractItemView, QSizePolicy, QPlainTextEdit,
)

from grade_core import GradeDatabase, GradeRecord, calculate_metrics
from performance_core import build_performance_series, ALL_SUBJECTS
from homework_core import HomeworkDatabase, HomeworkRecord
from search_core import build_grade_search_index, build_homework_search_index, normalize_search_text
from download_core import download_attachment, OpenInBrowser
from browser_connector import JournalConnector

APP_NAME = 'Журнал оценок'
PIN_ITERATIONS = 310000
PAGE_SIZE = 8
THEME_DARK = True
DEFAULTS: dict[str, Any] = {
    'theme': 'dark', 'persist_session': True, 'auto_refresh': False,
    'refresh_value': 5, 'refresh_unit': 'мин', 'pin_salt': '',
    'pin_hash': '', 'pin_iterations': PIN_ITERATIONS,
}
MONTHS = (
    '', 'января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
    'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря'
)


def data_directory() -> Path:
    if os.name == 'nt':
        base = os.environ.get('LOCALAPPDATA') or str(Path.home() / 'AppData' / 'Local')
        return Path(base) / 'SchoolMarks'
    return Path.home() / '.school_marks'


def load_settings(directory: Path) -> dict[str, Any]:
    settings = DEFAULTS.copy()
    try:
        raw = json.loads((directory / 'settings.json').read_text(encoding='utf-8'))
        if isinstance(raw, dict):
            settings.update({key: value for key, value in raw.items() if key in settings})
    except (OSError, json.JSONDecodeError):
        pass
    return settings


def save_settings(directory: Path, settings: dict[str, Any]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / 'settings.json'
    temporary = target.with_suffix('.json.tmp')
    clean = {key: value for key, value in settings.items() if key in DEFAULTS}
    temporary.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(temporary, target)


def make_pin(pin: str) -> tuple[str, str]:
    if not re.fullmatch(r'\d{4,12}', pin):
        raise ValueError('PIN должен содержать от 4 до 12 цифр.')
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac('sha256', pin.encode('ascii'), salt, PIN_ITERATIONS)
    return salt.hex(), digest.hex()


def check_pin(pin: str, settings: dict[str, Any]) -> bool:
    try:
        if not re.fullmatch(r'\d{4,12}', pin):
            return False
        salt = bytes.fromhex(str(settings.get('pin_salt') or ''))
        expected = str(settings.get('pin_hash') or '')
        iterations = max(100000, min(1000000, int(settings.get('pin_iterations') or PIN_ITERATIONS)))
        actual = hashlib.pbkdf2_hmac('sha256', pin.encode('ascii'), salt, iterations).hex()
        return bool(expected) and hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def interval_ms(settings: dict[str, Any]) -> int:
    unit = 'сек' if settings.get('refresh_unit') == 'сек' else 'мин'
    value = max(15 if unit == 'сек' else 1, min(3600, int(settings.get('refresh_value') or 5)))
    return value * (1000 if unit == 'сек' else 60000)


def date_label(raw: str) -> str:
    try:
        parsed = date.fromisoformat(str(raw)[:10])
        return f'{parsed.day:02d}.{parsed.month:02d}.{parsed.year}'
    except (ValueError, TypeError):
        return str(raw or '—')


def display_date(raw: str) -> str:
    try:
        parsed = date.fromisoformat(str(raw)[:10])
        return f'{parsed.day} {MONTHS[parsed.month]} {parsed.year}'
    except (ValueError, TypeError):
        return str(raw or 'Дата не указана')


def format_grade(record: GradeRecord) -> str:
    if float(record.grade).is_integer():
        return str(int(record.grade))
    return f'{record.grade:.2f}'.replace('.', ',')


def set_ui_property(widget: QWidget, name: str, value: Any) -> None:
    widget.setProperty(name, value)
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def linked_text(value: str) -> str:
    """Escape homework text and turn HTTPS addresses into correctly encoded links."""
    raw_text = html.unescape(str(value or ''))
    pattern = re.compile(r'https://[^\s<>\"\']+', re.IGNORECASE)
    link_color = '#A9C6FF' if THEME_DARK else '#315F9A'
    parts: list[str] = []
    cursor = 0

    for match in pattern.finditer(raw_text):
        parts.append(html.escape(raw_text[cursor:match.start()]))
        raw_url = match.group(0)
        suffix = ''
        while raw_url and raw_url[-1] in '.,;:!?)]}':
            suffix = raw_url[-1] + suffix
            raw_url = raw_url[:-1]
        try:
            parsed = urlsplit(raw_url)
            valid = parsed.scheme.casefold() == 'https' and bool(parsed.hostname) and not parsed.username and not parsed.password
        except ValueError:
            valid = False
        if valid:
            safe_href = html.escape(raw_url, quote=True)
            safe_label = html.escape(raw_url)
            parts.append(
                f'<a href="{safe_href}" style="color:{link_color};text-decoration:underline">'
                f'{safe_label}</a>{html.escape(suffix)}'
            )
        else:
            parts.append(html.escape(match.group(0)))
        cursor = match.end()
    parts.append(html.escape(raw_text[cursor:]))
    body = ''.join(parts).replace('\n', '<br/>')
    return f'<html><body>{body}</body></html>'


class InteractiveCursorPolicy(QObject):
    """Apply a hand cursor to every button and interactive selector, including dialogs."""

    def eventFilter(self, watched, event) -> bool:
        if isinstance(watched, (QAbstractButton, QComboBox, QSpinBox)) and event.type() in (
            QEvent.Type.Polish, QEvent.Type.Show, QEvent.Type.Enter, QEvent.Type.EnabledChange,
        ):
            watched.setCursor(
                Qt.CursorShape.PointingHandCursor if watched.isEnabled()
                else Qt.CursorShape.ArrowCursor
            )
        return False


class MacHoverButton(QPushButton):
    """Compact toolbar button with restrained macOS-like hover motion."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._base_icon_size = QSize(18, 18)
        self.setIconSize(self._base_icon_size)
        self._shadow = QGraphicsDropShadowEffect(self)
        self._shadow.setBlurRadius(0.0)
        self._shadow.setOffset(0.0, 1.0)
        self.setGraphicsEffect(self._shadow)
        self._shadow_animation = QPropertyAnimation(self._shadow, b'blurRadius', self)
        self._shadow_animation.setDuration(190)
        self._shadow_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._icon_animation = QPropertyAnimation(self, b'iconSize', self)
        self._icon_animation.setDuration(170)
        self._icon_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._dark = THEME_DARK
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.set_theme(THEME_DARK)

    def set_theme(self, dark: bool) -> None:
        self._dark = bool(dark)
        self._shadow.setColor(QColor(210, 220, 214, 55) if dark else QColor(63, 117, 78, 42))

    def _animate_hover(self, hovered: bool) -> None:
        self._shadow_animation.stop()
        self._shadow_animation.setStartValue(self._shadow.blurRadius())
        self._shadow_animation.setEndValue(13.0 if hovered and self.isEnabled() else 0.0)
        self._shadow_animation.start()
        self._icon_animation.stop()
        self._icon_animation.setStartValue(self.iconSize())
        self._icon_animation.setEndValue(QSize(20, 20) if hovered and self.icon() else self._base_icon_size)
        self._icon_animation.start()

    def enterEvent(self, event) -> None:
        self._animate_hover(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._animate_hover(False)
        super().leaveEvent(event)

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.EnabledChange and not self.isEnabled():
            self._animate_hover(False)
        super().changeEvent(event)


class ThemeItemDelegate(QStyledItemDelegate):
    def __init__(self, dark: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.dark = dark

    def set_dark(self, dark: bool) -> None:
        self.dark = dark

    def paint(self, painter: QPainter, option, index) -> None:
        painter.save()
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        if self.dark:
            background = '#303030' if selected else ('#171717' if hovered else '#0B0B0B')
            foreground = '#FFFFFF' if selected or hovered else '#F4F4F4'
            border = '#555555' if selected else '#0B0B0B'
        else:
            background = '#E1E5EB' if selected else ('#F0F2F5' if hovered else '#FFFFFF')
            foreground = '#111318' if selected or hovered else '#17191D'
            border = '#C5CBD4' if selected else '#FFFFFF'
        painter.fillRect(option.rect, QColor(background))
        if selected:
            painter.setPen(QPen(QColor(border), 1))
            painter.drawLine(option.rect.left() + 4, option.rect.top() + 3,
                             option.rect.left() + 4, option.rect.bottom() - 3)
        painter.setPen(QColor(foreground))
        text_rect = option.rect.adjusted(13, 0, -9, 0)
        painter.drawText(text_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                         str(index.data(Qt.ItemDataRole.DisplayRole) or ''))
        painter.restore()


def make_icon(name: str, dark: bool = True, size: int = 20) -> QIcon:
    """Draw a consistent set of crisp, theme-aware 24px line icons."""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.scale(size / 24.0, size / 24.0)

    tone = QColor('#F7F9F6' if dark else ('#14251A' if name == 'back' else '#252A31'))
    pen = QPen(tone, 3.15 if name == 'back' else 1.85, Qt.PenStyle.SolidLine,
               Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    def draw_path(points: tuple[tuple[float, float], ...], *, close: bool = False) -> None:
        path = QPainterPath()
        path.moveTo(*points[0])
        for point in points[1:]:
            path.lineTo(*point)
        if close:
            path.closeSubpath()
        painter.drawPath(path)

    if name == 'brand':
        left = QPainterPath()
        left.moveTo(3.5, 5.2)
        left.cubicTo(6.7, 4.1, 9.5, 4.8, 12, 7.1)
        left.lineTo(12, 19.3)
        left.cubicTo(9.2, 17.2, 6.4, 17.1, 3.5, 18.1)
        left.closeSubpath()
        right = QPainterPath()
        right.moveTo(20.5, 5.2)
        right.cubicTo(17.3, 4.1, 14.5, 4.8, 12, 7.1)
        right.lineTo(12, 19.3)
        right.cubicTo(14.8, 17.2, 17.6, 17.1, 20.5, 18.1)
        right.closeSubpath()
        painter.drawPath(left)
        painter.drawPath(right)
        painter.drawLine(12, 7.2, 12, 19.2)
    elif name == 'info':
        painter.drawEllipse(QRectF(3.5, 3.5, 17, 17))
        painter.setBrush(tone)
        painter.drawEllipse(QRectF(11, 7.2, 2, 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawLine(12, 11, 12, 16.7)
    elif name == 'refresh':
        path = QPainterPath()
        path.moveTo(19.2, 9.3)
        path.cubicTo(18.1, 6.1, 15.3, 4.2, 12, 4.2)
        path.cubicTo(7.7, 4.2, 4.2, 7.7, 4.2, 12)
        path.cubicTo(4.2, 16.3, 7.7, 19.8, 12, 19.8)
        path.cubicTo(15, 19.8, 17.6, 18.1, 19, 15.4)
        painter.drawPath(path)
        draw_path(((16.2, 8.6), (19.5, 9.4), (20.2, 6.1)))
        draw_path(((7.8, 15.4), (4.5, 14.6), (3.8, 17.9)))
    elif name == 'connect':
        draw_path(((13.5, 4.5), (19.5, 4.5), (19.5, 10.5)))
        draw_path(((19.2, 4.8), (10.4, 13.6)))
        draw_path(((10.1, 6.6), (5.2, 6.6), (5.2, 19.1), (17.7, 19.1), (17.7, 14.6)))
    elif name == 'more':
        painter.setPen(QPen(Qt.PenStyle.NoPen))
        painter.setBrush(tone)
        for x in (5.5, 12, 18.5):
            painter.drawEllipse(QRectF(x - 1.45, 10.55, 2.9, 2.9))
    elif name == 'close':
        draw_path(((6.4, 6.4), (17.6, 17.6)))
        draw_path(((17.6, 6.4), (6.4, 17.6)))
    elif name == 'minimize':
        painter.drawLine(QPointF(5.5, 12.2), QPointF(18.5, 12.2))
    elif name == 'maximize':
        painter.drawRoundedRect(QRectF(5.2, 5.2, 13.6, 13.6), 1.8, 1.8)
    elif name == 'settings':
        # Eight-tooth gear with a clean, clearly visible center opening.
        gear = QPainterPath()
        for index in range(32):
            angle = math.radians(index * 360 / 32 - 90)
            radius = 9.8 if index % 4 in (0, 1) else 7.7
            point = QPointF(12 + math.cos(angle) * radius, 12 + math.sin(angle) * radius)
            if index == 0:
                gear.moveTo(point)
            else:
                gear.lineTo(point)
        gear.closeSubpath()
        painter.drawPath(gear)
        painter.drawEllipse(QRectF(9.0, 9.0, 6.0, 6.0))
    elif name == 'moon':
        # Solid crescent, not a thin outline: remains legible at toolbar size.
        crescent = QPainterPath()
        crescent.addEllipse(QRectF(3.0, 2.5, 18.0, 19.0))
        crescent.addEllipse(QRectF(10.3, -1.7, 17.0, 18.0))
        crescent.setFillRule(Qt.FillRule.OddEvenFill)
        painter.setPen(QPen(Qt.PenStyle.NoPen))
        painter.setBrush(tone)
        painter.drawPath(crescent)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
    elif name == 'sun':
        painter.drawEllipse(QRectF(7.5, 7.5, 9, 9))
        for angle in range(0, 360, 45):
            a = math.radians(angle)
            painter.drawLine(QPointF(12 + math.cos(a) * 6.7, 12 + math.sin(a) * 6.7),
                             QPointF(12 + math.cos(a) * 9.2, 12 + math.sin(a) * 9.2))
    elif name == 'grades':
        painter.drawRoundedRect(QRectF(4.2, 3.2, 15.6, 17.6), 2.6, 2.6)
        painter.drawRoundedRect(QRectF(8.1, 2.5, 7.8, 3.7), 1.4, 1.4)
        for y in (10, 14, 18):
            painter.drawLine(8, y, 16.5, y)
            painter.drawEllipse(QRectF(5.8, y - .8, 1.6, 1.6))
    elif name == 'homework':
        painter.drawRoundedRect(QRectF(3.7, 4.8, 16.6, 16), 2.4, 2.4)
        painter.drawLine(3.9, 9.2, 20.1, 9.2)
        painter.drawLine(8, 2.8, 8, 6.5)
        painter.drawLine(16, 2.8, 16, 6.5)
        draw_path(((7.1, 15.5), (10.1, 18.2), (16.9, 11.6)))
    elif name == 'stats':
        draw_path(((4, 4.2), (4, 20), (20.5, 20)))
        draw_path(((6.7, 15.9), (10.1, 12.5), (13.1, 14.1), (18.6, 7.9)))
        painter.drawEllipse(QRectF(5.8, 15, 1.8, 1.8))
        painter.drawEllipse(QRectF(9.2, 11.6, 1.8, 1.8))
        painter.drawEllipse(QRectF(12.2, 13.2, 1.8, 1.8))
        painter.drawEllipse(QRectF(17.7, 7, 1.8, 1.8))
    elif name == 'import':
        draw_path(((12, 3.5), (12, 15.2)))
        draw_path(((7.6, 10.8), (12, 15.3), (16.4, 10.8)))
        draw_path(((4, 17), (4, 20.4), (20, 20.4), (20, 17)))
    elif name == 'export':
        draw_path(((12, 15.8), (12, 4.1)))
        draw_path(((7.6, 8.5), (12, 4), (16.4, 8.5)))
        draw_path(((4, 17), (4, 20.4), (20, 20.4), (20, 17)))
    elif name == 'folder':
        path = QPainterPath()
        path.moveTo(3.2, 7.1)
        path.lineTo(9.1, 7.1)
        path.lineTo(11, 9.1)
        path.lineTo(20.7, 9.1)
        path.lineTo(19.2, 19)
        path.quadTo(19, 20, 17.8, 20)
        path.lineTo(4.3, 20)
        path.quadTo(3.1, 20, 3.2, 18.7)
        path.closeSubpath()
        painter.drawPath(path)
        painter.drawLine(3.2, 7.1, 3.2, 5.2)
        painter.drawLine(3.2, 5.2, 8.5, 5.2)
    elif name == 'lock':
        painter.drawRoundedRect(QRectF(4.2, 10.2, 15.6, 10.8), 2.2, 2.2)
        path = QPainterPath()
        path.moveTo(7.4, 10.2)
        path.lineTo(7.4, 7.7)
        path.cubicTo(7.4, 1.9, 16.6, 1.9, 16.6, 7.7)
        path.lineTo(16.6, 10.2)
        painter.drawPath(path)
        painter.drawEllipse(QRectF(11.1, 14, 1.8, 1.8))
        painter.drawLine(12, 15.8, 12, 17.5)
    elif name == 'back':
        draw_path(((13.7, 5.0), (6.8, 12.0), (13.7, 19.0)))
        painter.drawLine(7.0, 12.0, 18.7, 12.0)
    elif name == 'profile':
        painter.drawEllipse(QRectF(3.1, 3.1, 17.8, 17.8))
        painter.drawEllipse(QRectF(9.1, 7.1, 5.8, 5.8))
        path = QPainterPath()
        path.moveTo(6.8, 18.4)
        path.cubicTo(7.6, 14.2, 16.4, 14.2, 17.2, 18.4)
        painter.drawPath(path)
    painter.end()
    return QIcon(pixmap)


def prepare_combo(combo: QComboBox, dark: bool) -> None:
    view = combo.view()
    if not isinstance(view, QListView):
        view = QListView(combo)
        combo.setView(view)
    delegate = view.itemDelegate()
    if isinstance(delegate, ThemeItemDelegate):
        delegate.set_dark(dark)
    else:
        view.setItemDelegate(ThemeItemDelegate(dark, view))
    view.setUniformItemSizes(True)
    view.setAutoFillBackground(True)
    view.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    view.setPalette(build_palette(dark))
    view.viewport().setAutoFillBackground(True)
    view.viewport().setPalette(build_palette(dark))
    combo.setMaxVisibleItems(12)


DARK_QSS = r'''
QWidget { font-family: "Segoe UI"; font-size: 10pt; color: #F7F7F7; }
QWidget#central { background: #020202; }
QWidget#root { background: #020202; color: #F7F7F7; border: 1px solid #252525; border-radius: 22px; }
QFrame#titleBar { background: #0A0A0A; border-top-left-radius: 21px; border-top-right-radius: 21px; border-bottom: 1px solid #171717; }
QFrame#actionBar { background: #020202; border: 0; }
QFrame#toolbarCapsule { background: rgba(18, 18, 18, 232); border: 1px solid rgba(75, 75, 75, 170); border-radius: 17px; }
QFrame#contentFrame { background: #020202; border: 0; }
QFrame[glowCard="true"] { background: #080808; border: 1px solid #353535; border-radius: 17px; }
QFrame[glowCard="true"]:hover { background: #0B0B0B; border: 1px solid #686868; }
QFrame#datePill { background: #0A0A0A; border: 1px solid #333333; border-radius: 12px; }
QFrame#gradeRow { background: transparent; border: 0; border-radius: 11px; }
QFrame#gradeRow:hover { background: #0E0E0E; }
QFrame#separator { background: #202020; border: 0; max-height: 1px; min-height: 1px; }
QLabel { background: transparent; color: #F2F2F2; }
QLabel[muted="true"] { color: #929292; }
QLabel[soft="true"] { color: #DADADA; }
QLabel[eyebrow="true"] { color: #858585; font-size: 8pt; font-weight: 700; letter-spacing: 1px; }
QLabel[gradeBadge="true"] { color: #050505; background: #F4F4F4; border: 1px solid #FFFFFF; border-radius: 12px; font-size: 16pt; font-weight: 800; }
QLabel[weightBadge="true"] { color: #F2F2F2; background: #151515; border: 1px solid #454545; border-radius: 16px; font-size: 9pt; font-weight: 700; }
QLabel[metricValue="true"] { color: #F7F7F7; font-size: 22pt; font-weight: 800; }
QPushButton { background: rgba(12, 12, 12, 238); color: #E7E7E7; border: 1px solid #292929; border-radius: 12px; padding: 10px 15px; min-height: 20px; }
QPushButton:hover { background: rgba(28, 28, 28, 246); border: 1px solid #777777; }
QPushButton:pressed { background: #202020; border-color: #A0A0A0; }
QPushButton:disabled { background: #090909; color: #686868; border-color: #202020; }
QPushButton:checked { background: #151515; color: #FFFFFF; border: 1px solid #888888; font-weight: 700; }
QPushButton[primary="true"] { background: #F2F2F2; color: #070707; border: 1px solid #FFFFFF; font-weight: 700; }
QPushButton[primary="true"]:hover { background: #FFFFFF; border: 1px solid #FFFFFF; }
QPushButton[nav="true"] { background: rgba(8, 8, 8, 236); border: 1px solid #242424; border-radius: 16px; min-height: 48px; font-size: 11pt; font-weight: 600; }
QPushButton[nav="true"]:checked { background: #101010; border: 1px solid #777777; color: #FFFFFF; }
QFrame#homeworkFilterBar { background: rgba(18, 18, 18, 0.96); border: 1px solid #292929; border-radius: 14px; min-height: 52px; max-height: 52px; }
QPushButton[backButton="true"] { color: #F3F5F2; background: rgba(15, 15, 15, 245); border: 1px solid #444444; border-radius: 12px; }
QPushButton[backButton="true"]:hover { background: #252525; border-color: #9A9A9A; }
QPushButton[homeworkPeriodButton="true"] { background: rgba(15, 15, 15, 236); color: #ECECEC; border: 1px solid #333333; border-radius: 12px; padding: 8px 13px; min-height: 38px; }
QPushButton[homeworkPeriodButton="true"]:hover { background: rgba(34, 34, 34, 246); border-color: #777777; }
QPushButton[homeworkPeriodButton="true"]:checked { background: #242424; color: #FFFFFF; border: 1px solid #9A9A9A; font-weight: 700; }
QPushButton[homeworkPeriodButton="true"]:pressed { background: #303030; }
QPushButton[homeworkPeriodButton="true"]:disabled { color: #777777; background: #171717; border-color: #292929; }
QPushButton[backButton="true"] { background: rgba(20, 20, 20, 238); color: #F7F7F7; border: 1px solid #424242; border-radius: 12px; padding: 0; }
QPushButton[backButton="true"]:hover { background: #292929; border-color: #858585; }
QPushButton[attachmentButton="true"] { background: rgba(16, 16, 16, 238); color: #E8E8E8; border: 1px solid #333333; border-radius: 9px; text-align: left; padding: 8px 11px; min-height: 18px; }
QPushButton[attachmentButton="true"]:hover { background: #1A1A1A; border-color: #777777; }
QPushButton[iconOnly="true"] { qproperty-flat: true; min-width: 46px; max-width: 46px; min-height: 44px; max-height: 44px; padding: 0; font-size: 15pt; border-radius: 12px; text-align: center; }
QSpinBox { padding: 6px 27px 6px 9px; min-height: 28px; }
QSpinBox::up-button, QSpinBox::down-button { subcontrol-origin: border; subcontrol-position: right; width: 23px; border-left: 1px solid #333333; background: rgba(34, 34, 34, 210); }
QSpinBox::up-button { subcontrol-position: top right; border-top-right-radius: 10px; }
QSpinBox::down-button { subcontrol-position: bottom right; border-bottom-right-radius: 10px; }
QSpinBox::up-arrow { width: 0px; height: 0px; border-left: 4px solid transparent; border-right: 4px solid transparent; border-bottom: 5px solid #E8E8E8; }
QSpinBox::down-arrow { width: 0px; height: 0px; border-left: 4px solid transparent; border-right: 4px solid transparent; border-top: 5px solid #E8E8E8; }
QPushButton[profileButton="true"] { min-width: 40px; max-width: 40px; min-height: 38px; max-height: 38px; padding: 0; border-radius: 13px; }
QPushButton[profileButton="true"]:hover { background: #171717; border: 1px solid #777777; }
QPushButton[windowControl="true"] { background: transparent; border: 0; border-radius: 7px; color: #AFAFAF; padding: 0; min-width: 36px; max-width: 36px; min-height: 28px; max-height: 28px; text-align: center; }
QPushButton[windowControl="true"]:hover { background: #242424; color: #FFFFFF; }
QPushButton[closeControl="true"]:hover { background: #B83A3A; color: #FFFFFF; }
QLineEdit, QComboBox, QSpinBox { background: #070707; color: #F4F4F4; border: 1px solid #292929; border-radius: 12px; padding: 11px 13px; selection-background-color: #555555; selection-color: #FFFFFF; min-height: 21px; }
QSpinBox { padding: 6px 29px 6px 10px; min-height: 28px; }
QSpinBox::up-button, QSpinBox::down-button { width: 23px; height: 50%; margin: 1px 1px 1px 0; }
QSpinBox:focus { border: 1px solid #888888; }
QLineEdit:focus, QComboBox:focus { border: 1px solid #888888; }
QComboBox::drop-down { border: 0; width: 28px; }
QComboBox QAbstractItemView, QAbstractItemView, QListView, QListWidget, QTreeView, QTableView { background: #0B0B0B; color: #F4F4F4; alternate-background-color: #111111; border: 1px solid #414141; selection-background-color: #292929; selection-color: #FFFFFF; outline: 0; show-decoration-selected: 0; }
QAbstractItemView::item, QListView::item, QListWidget::item, QTreeView::item, QTableView::item { background: #0B0B0B; color: #F4F4F4; padding: 8px 10px; min-height: 26px; border: 0; }
QAbstractItemView::item:hover, QListView::item:hover, QListWidget::item:hover, QTreeView::item:hover, QTableView::item:hover { background: #171717; color: #FFFFFF; }
QAbstractItemView::item:selected, QListView::item:selected, QListWidget::item:selected, QTreeView::item:selected, QTableView::item:selected { background: #303030; color: #FFFFFF; }
QHeaderView::section { background: #101010; color: #EAEAEA; border: 0; border-bottom: 1px solid #383838; padding: 8px; font-weight: 700; }
QComboBox QAbstractItemView::item { color: #F4F4F4; background: #0B0B0B; padding: 8px 10px; min-height: 28px; }
QComboBox QAbstractItemView::item:selected { background: #303030; color: #FFFFFF; }
QCheckBox { spacing: 10px; color: #EAEAEA; }
QCheckBox::indicator { width: 18px; height: 18px; border: 1px solid #666666; border-radius: 6px; background: #0A0A0A; }
QCheckBox::indicator:checked { background: #F3F3F3; border: 1px solid #FFFFFF; }
QCheckBox:focus { outline: none; }
QScrollArea { border: 0; background: #020202; }
QAbstractScrollArea::viewport { background: #020202; }
QWidget#gradeContent, QWidget#homeworkContent, QWidget#statsContent, QWidget#settingsContent, QWidget#performanceContent { background: #020202; color: #F7F7F7; }
QScrollBar:vertical { width: 8px; background: transparent; margin: 3px 1px; }
QScrollBar::handle:vertical { background: #363636; border-radius: 4px; min-height: 32px; }
QScrollBar::handle:vertical:hover { background: #727272; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QMenu { background: #0B0B0B; color: #F2F2F2; border: 1px solid #3A3A3A; border-radius: 12px; padding: 6px; }
QMenu::item { padding: 9px 24px 9px 12px; border-radius: 7px; }
QMenu::item:selected { background: #242424; }
QLabel[uiRole="pinHeading"] { font-size: 20pt; font-weight: 800; color: #FFFFFF; }
QLabel[uiRole="logo"] { font-family: "Segoe UI Symbol"; font-size: 16pt; font-weight: 800; color: #FFFFFF; }
QLabel[uiRole="pageTitle"] { font-size: 21pt; font-weight: 800; color: #F7F7F7; }
QLabel[uiRole="sectionTitle"] { font-size: 15pt; font-weight: 750; color: #F4F4F4; }
QLabel[uiRole="subjectTitle"] { font-size: 11pt; font-weight: 800; color: #F7F7F7; }
QLabel[uiRole="dialogTitle"] { font-size: 17pt; font-weight: 800; color: #F7F7F7; }
QLabel[uiRole="secondarySmall"] { font-size: 8.5pt; color: #9B9B9B; }
QLabel[uiRole="error"] { color: #E17878; font-size: 9pt; }
QLineEdit[pinEntry="true"] { font-size: 20pt; letter-spacing: 7px; padding: 13px; border-radius: 13px; background: #070707; color: #FFFFFF; }
QToolTip { background: #111111; color: #FFFFFF; border: 1px solid #5A5A5A; padding: 6px 9px; border-radius: 7px; }
QDialog, QMessageBox { background: #050505; color: #F7F7F7; }
QMessageBox QLabel, QDialog QLabel { color: #F2F2F2; background: transparent; }
QToolButton { background: #0A0A0A; color: #EEEEEE; border: 1px solid #333333; border-radius: 10px; padding: 7px; }
QToolButton:hover { background: #181818; border: 1px solid #888888; }
QGroupBox { color: #F2F2F2; border: 1px solid #292929; border-radius: 14px; margin-top: 12px; padding: 10px; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 5px; }
QPushButton[danger="true"] { background: #1A0D0D; border: 1px solid #743B3B; color: #F1DADA; }
QPushButton[danger="true"]:hover { background: #351414; border: 1px solid #B85A5A; }
'''

LIGHT_QSS = r'''
QWidget { font-family: "Segoe UI"; font-size: 10pt; color: #17191D; }
QWidget#central { background: #EEF1ED; }
QWidget#root { background: #EEF1ED; color: #17191D; border: 1px solid #D9DDE4; border-radius: 22px; }
QFrame#titleBar { background: #F6F8F4; border-top-left-radius: 21px; border-top-right-radius: 21px; border-bottom: 1px solid #E3E8E2; }
QFrame#actionBar, QFrame#contentFrame { background: #EEF1ED; border: 0; }
QFrame#toolbarCapsule { background: rgba(248, 250, 246, 232); border: 1px solid rgba(204, 213, 204, 205); border-radius: 17px; }
QFrame[glowCard="true"] { background: #F6F8F4; border: 1px solid #C9CFD8; border-radius: 17px; }
QFrame[glowCard="true"]:hover { background: #F6F8F4; border: 1px solid #8B929D; }
QFrame#datePill { background: #F6F8F4; border: 1px solid #CBD1D9; border-radius: 12px; }
QFrame#gradeRow { background: transparent; border: 0; border-radius: 11px; }
QFrame#gradeRow:hover { background: #F4F5F7; }
QFrame#separator { background: #E2E5EA; border: 0; max-height: 1px; min-height: 1px; }
QLabel { background: transparent; color: #17191D; }
QLabel[muted="true"] { color: #707783; }
QLabel[soft="true"] { color: #34383F; }
QLabel[eyebrow="true"] { color: #707783; font-size: 8pt; font-weight: 700; letter-spacing: 1px; }
QLabel[gradeBadge="true"] { color: #34383F; background: #F6F8F4; border: 1px solid #DCE1E8; border-radius: 12px; font-size: 16pt; font-weight: 800; }
QLabel[gradeBadge="true"][gradeLevel="2"] { color: #8B414A; background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #FBECEF, stop:1 #F5DDE1); border: 1px solid #D9AEB5; }
QLabel[gradeBadge="true"][gradeLevel="3"] { color: #86562B; background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #FFF1E2, stop:1 #F7E2CB); border: 1px solid #D9BD9F; }
QLabel[gradeBadge="true"][gradeLevel="4"] { color: #3D7048; background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #EFF7EC, stop:1 #DDEED8); border: 1px solid #B8D0B3; }
QLabel[gradeBadge="true"][gradeLevel="5"] { color: #205B3F; background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #DDEFE4, stop:1 #C9E3D3); border: 1px solid #9FC5AD; }
QLabel[weightBadge="true"] { color: #17191D; background: #E9EDE8; border: 1px solid #C9CFD8; border-radius: 16px; font-size: 9pt; font-weight: 700; }
QLabel[metricValue="true"] { color: #17191D; font-size: 22pt; font-weight: 800; }
QPushButton { background: rgba(247, 249, 245, 238); color: #24272C; border: 1px solid #DCE0E6; border-radius: 12px; padding: 10px 15px; min-height: 20px; }
QPushButton:hover { background: rgba(237, 242, 235, 246); border: 1px solid #AAB1BB; }
QPushButton:pressed { background: #E3E8E2; border-color: #858E9A; }
QPushButton:disabled { background: #F1F2F4; color: #9BA1AA; border-color: #E1E4E8; }
QPushButton:checked { background: #E4EAE3; color: #17191D; border: 1px solid #8B929D; font-weight: 700; }
QPushButton[primary="true"] { background: #17191D; color: #F6F8F4; border: 1px solid #17191D; font-weight: 700; }
QPushButton[primary="true"]:hover { background: #30343B; }
QPushButton[nav="true"] { background: rgba(246, 248, 244, 238); border: 1px solid #DCE1E8; border-radius: 16px; min-height: 48px; font-size: 11pt; font-weight: 600; }
QPushButton[nav="true"]:checked { background: #F1F4EF; border: 1px solid #858E9A; color: #17191D; }
QFrame#homeworkFilterBar { background: rgba(241, 245, 239, 0.98); border: 1px solid #D6DED5; border-radius: 14px; min-height: 52px; max-height: 52px; }
QPushButton[backButton="true"] { color: #14251A; background: rgba(237, 243, 235, 248); border: 1px solid #B7C7B7; border-radius: 12px; }
QPushButton[backButton="true"]:hover { background: #E1EDE0; border-color: #78977B; }
QPushButton[homeworkPeriodButton="true"] { background: rgba(250, 252, 248, 250); color: #17231A; border: 1px solid #BAC8B9; border-radius: 12px; padding: 8px 13px; min-height: 40px; }
QPushButton[homeworkPeriodButton="true"]:hover { background: #F0F5EF; border-color: #9BAE9C; }
QPushButton[homeworkPeriodButton="true"]:checked { background: #DCEBDD; color: #102116; border: 1px solid #66886B; font-weight: 700; }
QPushButton[homeworkPeriodButton="true"]:pressed { background: #DCE8DA; }
QPushButton[homeworkPeriodButton="true"]:disabled { color: #879187; background: #EFF3ED; border-color: #D5DDD3; }
QPushButton[backButton="true"] { background: rgba(249, 251, 247, 246); color: #101C15; border: 1px solid #C5D0C6; border-radius: 12px; padding: 0; }
QPushButton[backButton="true"]:hover { background: #EAF1E9; border-color: #829A87; }
QPushButton[attachmentButton="true"] { background: rgba(246, 248, 244, 238); color: #315F9A; border: 1px solid #C9D3E1; border-radius: 9px; text-align: left; padding: 8px 11px; min-height: 18px; }
QPushButton[attachmentButton="true"]:hover { background: #F0F5FB; border-color: #8EA7C7; }
QPushButton[iconOnly="true"] { qproperty-flat: true; min-width: 46px; max-width: 46px; min-height: 44px; max-height: 44px; padding: 0; font-size: 15pt; border-radius: 12px; text-align: center; }
QSpinBox { padding: 6px 27px 6px 9px; min-height: 28px; }
QSpinBox::up-button, QSpinBox::down-button { subcontrol-origin: border; subcontrol-position: right; width: 23px; border-left: 1px solid #D4DBD3; background: rgba(229, 235, 228, 230); }
QSpinBox::up-button { subcontrol-position: top right; border-top-right-radius: 10px; }
QSpinBox::down-button { subcontrol-position: bottom right; border-bottom-right-radius: 10px; }
QSpinBox::up-arrow { width: 0px; height: 0px; border-left: 4px solid transparent; border-right: 4px solid transparent; border-bottom: 5px solid #333C34; }
QSpinBox::down-arrow { width: 0px; height: 0px; border-left: 4px solid transparent; border-right: 4px solid transparent; border-top: 5px solid #333C34; }
QPushButton[profileButton="true"] { min-width: 40px; max-width: 40px; min-height: 38px; max-height: 38px; padding: 0; border-radius: 13px; }
QPushButton[profileButton="true"]:hover { background: #EFF4F0; border: 1px solid #A1B5A7; }
QPushButton[windowControl="true"] { background: transparent; border: 0; border-radius: 7px; color: #676F7A; padding: 0; min-width: 36px; max-width: 36px; min-height: 28px; max-height: 28px; text-align: center; }
QPushButton[windowControl="true"]:hover { background: #E4EAE3; color: #17191D; }
QPushButton[closeControl="true"]:hover { background: #C93F3F; color: #F6F8F4; }
QLineEdit, QComboBox, QSpinBox { background: #F6F8F4; color: #17191D; border: 1px solid #DCE0E6; border-radius: 12px; padding: 11px 13px; selection-background-color: #A8AFB9; selection-color: #17191D; min-height: 21px; }
QSpinBox { padding: 6px 29px 6px 10px; min-height: 28px; }
QSpinBox::up-button, QSpinBox::down-button { width: 23px; height: 50%; margin: 1px 1px 1px 0; }
QSpinBox:focus { border: 1px solid #8B929D; }
QLineEdit:focus, QComboBox:focus { border: 1px solid #8B929D; }
QComboBox::drop-down { border: 0; width: 28px; }
QComboBox QAbstractItemView, QAbstractItemView, QListView, QListWidget, QTreeView, QTableView { background: #F6F8F4; color: #17191D; alternate-background-color: #F0F3EE; border: 1px solid #C9CFD8; selection-background-color: #E1E5EB; selection-color: #111318; outline: 0; show-decoration-selected: 0; }
QAbstractItemView::item, QListView::item, QListWidget::item, QTreeView::item, QTableView::item { background: #F6F8F4; color: #17191D; padding: 8px 10px; min-height: 26px; border: 0; }
QAbstractItemView::item:hover, QListView::item:hover, QListWidget::item:hover, QTreeView::item:hover, QTableView::item:hover { background: #E9EEE8; color: #111318; }
QAbstractItemView::item:selected, QListView::item:selected, QListWidget::item:selected, QTreeView::item:selected, QTableView::item:selected { background: #E1E5EB; color: #111318; }
QHeaderView::section { background: #E9EDE8; color: #232832; border: 0; border-bottom: 1px solid #D9DEE6; padding: 8px; font-weight: 700; }
QComboBox QAbstractItemView::item { color: #17191D; background: #F6F8F4; padding: 8px 10px; min-height: 28px; }
QComboBox QAbstractItemView::item:selected { background: #E1E5EB; color: #111318; }
QCheckBox { spacing: 10px; color: #24272C; }
QCheckBox::indicator { width: 18px; height: 18px; border: 1px solid #9299A3; border-radius: 6px; background: #F6F8F4; }
QCheckBox::indicator:checked { background: #17191D; border: 1px solid #17191D; }
QCheckBox:focus { outline: none; }
QScrollArea { border: 0; background: #EEF1ED; }
QAbstractScrollArea::viewport { background: #EEF1ED; }
QWidget#gradeContent, QWidget#homeworkContent, QWidget#statsContent, QWidget#settingsContent, QWidget#performanceContent { background: #EEF1ED; color: #17191D; }
QScrollBar:vertical { width: 8px; background: transparent; margin: 3px 1px; }
QScrollBar::handle:vertical { background: #C3C9D2; border-radius: 4px; min-height: 32px; }
QScrollBar::handle:vertical:hover { background: #858E9A; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QMenu { background: #F6F8F4; color: #17191D; border: 1px solid #D5DAE1; border-radius: 12px; padding: 6px; }
QMenu::item { padding: 9px 24px 9px 12px; border-radius: 7px; }
QMenu::item:selected { background: #E4EAE3; }
QLabel[uiRole="pinHeading"] { font-size: 20pt; font-weight: 800; color: #17191D; }
QLabel[uiRole="logo"] { font-family: "Segoe UI Symbol"; font-size: 16pt; font-weight: 800; color: #17191D; }
QLabel[uiRole="pageTitle"] { font-size: 21pt; font-weight: 800; color: #17191D; }
QLabel[uiRole="sectionTitle"] { font-size: 15pt; font-weight: 750; color: #17191D; }
QLabel[uiRole="subjectTitle"] { font-size: 11pt; font-weight: 800; color: #17191D; }
QLabel[uiRole="dialogTitle"] { font-size: 17pt; font-weight: 800; color: #17191D; }
QLabel[uiRole="secondarySmall"] { font-size: 8.5pt; color: #69717D; }
QLabel[uiRole="error"] { color: #B23C3C; font-size: 9pt; }
QLineEdit[pinEntry="true"] { font-size: 20pt; letter-spacing: 7px; padding: 13px; border-radius: 13px; background: #F6F8F4; color: #17191D; }
QToolTip { background: #F6F8F4; color: #17191D; border: 1px solid #C9CFD8; padding: 6px 9px; border-radius: 7px; }
QDialog, QMessageBox { background: #EEF1ED; color: #17191D; }
QMessageBox QLabel, QDialog QLabel { color: #17191D; background: transparent; }
QToolButton { background: #F6F8F4; color: #24272C; border: 1px solid #D5DAE1; border-radius: 10px; padding: 7px; }
QToolButton:hover { background: #E9EEE8; border: 1px solid #AAB1BB; }
QGroupBox { color: #17191D; border: 1px solid #DCE1E8; border-radius: 14px; margin-top: 12px; padding: 10px; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 5px; }
QPushButton[danger="true"] { background: #FFF4F4; border: 1px solid #D9A5A5; color: #822D2D; }
QPushButton[danger="true"]:hover { background: #FCE6E6; border: 1px solid #B95F5F; }
QTextBrowser, QTextEdit, QPlainTextEdit { background: #F6F8F4; color: #242A25; border: 1px solid #D4DBD2; border-radius: 11px; selection-background-color: #CFE0D0; selection-color: #172019; }
QTextBrowser a { color: #356F4B; }
QPushButton:focus, QComboBox:focus, QLineEdit:focus, QCheckBox:focus { outline: none; border-color: #8CA994; }
QScrollArea, QAbstractScrollArea::viewport { background: #EEF1ED; }
QLabel[uiRole="mutedAccent"] { color: #4F795B; }

'''


def build_palette(dark: bool) -> QPalette:
    palette = QPalette()
    if dark:
        roles = {
            QPalette.ColorRole.Window: '#050505',
            QPalette.ColorRole.WindowText: '#F3F3F3',
            QPalette.ColorRole.Base: '#0B0B0B',
            QPalette.ColorRole.AlternateBase: '#111111',
            QPalette.ColorRole.ToolTipBase: '#111111',
            QPalette.ColorRole.ToolTipText: '#FFFFFF',
            QPalette.ColorRole.Text: '#F3F3F3',
            QPalette.ColorRole.Button: '#101010',
            QPalette.ColorRole.ButtonText: '#F3F3F3',
            QPalette.ColorRole.Highlight: '#343434',
            QPalette.ColorRole.HighlightedText: '#FFFFFF',
            QPalette.ColorRole.Mid: '#353535',
            QPalette.ColorRole.Dark: '#050505',
            QPalette.ColorRole.Light: '#777777',
        }
    else:
        roles = {
            QPalette.ColorRole.Window: '#EEF1ED',
            QPalette.ColorRole.WindowText: '#17191D',
            QPalette.ColorRole.Base: '#F6F8F4',
            QPalette.ColorRole.AlternateBase: '#F0F3EE',
            QPalette.ColorRole.ToolTipBase: '#F6F8F4',
            QPalette.ColorRole.ToolTipText: '#17191D',
            QPalette.ColorRole.Text: '#17191D',
            QPalette.ColorRole.Button: '#F3F6F1',
            QPalette.ColorRole.ButtonText: '#17191D',
            QPalette.ColorRole.Highlight: '#E1E5EB',
            QPalette.ColorRole.HighlightedText: '#111318',
            QPalette.ColorRole.Mid: '#C9CFD8',
            QPalette.ColorRole.Dark: '#D5DAE1',
            QPalette.ColorRole.Light: '#F6F8F4',
        }
    for role, color in roles.items():
        palette.setColor(role, QColor(color))
    try:
        palette.setColor(QPalette.ColorRole.PlaceholderText, QColor('#969696' if dark else '#737B87'))
    except AttributeError:
        pass
    return palette


def apply_theme(app: QApplication, dark: bool, root: QWidget | None = None) -> None:
    stylesheet = DARK_QSS if dark else LIGHT_QSS
    palette = build_palette(dark)
    app.setPalette(palette)
    app.setStyleSheet(stylesheet)
    windows = list(app.topLevelWidgets())
    if root is not None and root not in windows:
        windows.append(root)
    for window in windows:
        widgets = [window, *window.findChildren(QWidget)]
        for widget in widgets:
            widget.setPalette(palette)
            if isinstance(widget, (QFrame, QScrollArea)):
                widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            if isinstance(widget, QComboBox):
                prepare_combo(widget, dark)
            if isinstance(widget, MacHoverButton):
                widget.set_theme(dark)
            style = widget.style()
            style.unpolish(widget)
            style.polish(widget)
            widget.updateGeometry()
            widget.update()
            if isinstance(widget, QAbstractItemView):
                widget.setAutoFillBackground(True)
                widget.viewport().setAutoFillBackground(True)
                widget.viewport().setPalette(palette)
    app.processEvents()


class Bridge(QObject):
    status = Signal(str)
    log_changed = Signal()
    captured = Signal(int)
    download_finished = Signal(str, str)
    homework_filtered = Signal(int, object)


class GlowFrame(QFrame):
    def __init__(self, parent: QWidget | None = None, *, clickable: bool = False) -> None:
        super().__init__(parent)
        set_ui_property(self, 'glowCard', True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setAutoFillBackground(True)
        self.setMouseTracking(True)
        self._hovered = False
        self.setFrameShape(QFrame.Shape.NoFrame)
        if clickable:
            self.setCursor(Qt.CursorShape.PointingHandCursor)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        tone = QColor(255, 255, 255) if THEME_DARK else QColor(38, 42, 49)
        rect = QRectF(self.rect()).adjusted(2.0, 2.0, -2.0, -2.0)
        if self._hovered:
            layers = ((0.0, 54, 2.4), (1.0, 38, 1.7), (2.1, 24, 1.1), (3.1, 14, 0.8))
        else:
            layers = ((0.0, 38, 1.5), (1.2, 24, 1.0), (2.2, 13, 0.7))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for inset, alpha, width in layers:
            color = QColor(tone)
            color.setAlpha(alpha)
            painter.setPen(QPen(color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            r = rect.adjusted(inset, inset, -inset, -inset)
            painter.drawRoundedRect(r, max(8.0, 15.0 - inset), max(8.0, 15.0 - inset))
        painter.end()


class StyledDialog(QDialog):
    """Frameless dialog that uses the same surfaces and controls as the app."""

    def __init__(self, title: str, parent: QWidget | None = None, *, width: int = 440) -> None:
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMinimumWidth(width)
        self._drag_offset = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)
        self.shell = GlowFrame()
        shell_layout = QVBoxLayout(self.shell)
        shell_layout.setContentsMargins(20, 15, 20, 18)
        shell_layout.setSpacing(13)

        header = QHBoxLayout()
        header.setSpacing(8)
        self.heading = QLabel(title)
        set_ui_property(self.heading, 'uiRole', 'sectionTitle')
        header.addWidget(self.heading, 1)
        self.dismiss_button = MacHoverButton()
        self.dismiss_button.setText('')
        set_ui_property(self.dismiss_button, 'iconOnly', True)
        self.dismiss_button.setFixedSize(38, 38)
        self.dismiss_button.setContentsMargins(0, 0, 0, 0)
        if parent is not None and hasattr(parent, '_bind_icon'):
            parent._bind_icon(self.dismiss_button, 'close')
        else:
            self.dismiss_button.setIcon(make_icon('close', THEME_DARK, 16))
        self.dismiss_button.setIconSize(QSize(16, 16))
        self.dismiss_button.setToolTip('Закрыть')
        self.dismiss_button.setAccessibleName('Закрыть окно')
        self.dismiss_button.clicked.connect(self.reject)
        header.addWidget(self.dismiss_button, 0, Qt.AlignmentFlag.AlignCenter)
        shell_layout.addLayout(header)

        self.body_widget = QWidget()
        self.body_layout = QVBoxLayout(self.body_widget)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(10)
        shell_layout.addWidget(self.body_widget)

        self.close_button = MacHoverButton('Закрыть')
        self.close_button.clicked.connect(self.accept)
        shell_layout.addWidget(self.close_button)
        outer.addWidget(self.shell)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_offset = None
        super().mouseReleaseEvent(event)


class StyledFileDialog(StyledDialog):
    """A Qt file picker embedded inside the application's own dialog shell."""

    def __init__(self, title: str, parent: QWidget | None = None, *, width: int = 820) -> None:
        super().__init__(title, parent, width=width)
        self.close_button.hide()
        self.file_dialog = QFileDialog(self.body_widget)
        self.file_dialog.setOption(QFileDialog.Option.DontUseNativeDialog, True)
        self.file_dialog.setWindowFlags(Qt.WindowType.Widget)
        self.file_dialog.setMinimumSize(760, 420)
        self.body_layout.addWidget(self.file_dialog)
        self.file_dialog.accepted.connect(self.accept)
        self.file_dialog.rejected.connect(self.reject)


def show_themed_message(parent: QWidget | None, kind: str, title: str, message: str) -> QMessageBox.StandardButton:
    """Show a message using the same frameless surface as every other app dialog."""
    dialog = StyledDialog(title, parent, width=520)
    label = QLabel(str(message))
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    dialog.body_layout.addWidget(label)
    if kind == 'question':
        dialog.close_button.hide()
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        no_button = MacHoverButton('Нет')
        yes_button = MacHoverButton('Да')
        set_ui_property(yes_button, 'primary', True)
        no_button.clicked.connect(dialog.reject)
        yes_button.clicked.connect(dialog.accept)
        buttons.addWidget(no_button)
        buttons.addWidget(yes_button)
        dialog.shell.layout().addLayout(buttons)
        return (QMessageBox.StandardButton.Yes if dialog.exec() == QDialog.DialogCode.Accepted
                else QMessageBox.StandardButton.No)
    dialog.close_button.setText('Понятно')
    dialog.exec()
    return QMessageBox.StandardButton.Ok


class ClickableGlowFrame(GlowFrame):
    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, clickable=True)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class DragBar(QFrame):
    def __init__(self, window: 'GradeWindow') -> None:
        super().__init__()
        self.window = window
        self._offset = None
        self.setObjectName('titleBar')
        self.setFixedHeight(38)
        self.setMouseTracking(True)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and not self.window.isMaximized():
            self._offset = event.globalPosition().toPoint() - self.window.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._offset is not None and event.buttons() & Qt.MouseButton.LeftButton and not self.window.isMaximized():
            self.window.move(event.globalPosition().toPoint() - self._offset)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self._offset = None


class GradeRow(QFrame):
    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName('gradeRow')
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class PerformanceChart(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.points: list[dict[str, Any]] = []
        self.dark = True
        self.axis_min = 1.5
        self.axis_max = 5.5
        self.axis_ticks = [2.0, 3.0, 4.0, 5.0]
        self.range_start: date | None = None
        self.range_end: date | None = None
        self.setMinimumHeight(260)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def apply_theme(self, dark: bool) -> None:
        # Theme is chart-owned state and is also exposed as a Qt property so
        # style/palette refreshes cannot leave the graph with stale colours.
        self.dark = bool(dark)
        self.setProperty('darkTheme', self.dark)
        self.update()
        self.repaint()

    def changeEvent(self, event) -> None:
        # Palette changes can originate from the application theme toggle or
        # an already-open window. Recompute the chart's palette from its own
        # current Window colour, not from a stale module-level flag.
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.ApplicationPaletteChange):
            try:
                window_color = self.palette().color(QPalette.ColorRole.Window)
                self.dark = window_color.lightness() < 128
                self.setProperty('darkTheme', self.dark)
            except Exception:
                pass
            self.update()
        super().changeEvent(event)

    def set_series(self, result: dict[str, Any], *, dark: bool | None = None) -> None:
        if dark is not None:
            self.apply_theme(dark)
        self.points = list(result.get('points') or [])
        self.axis_min = float(result.get('axis_min', 1.5))
        self.axis_max = float(result.get('axis_max', 5.5))
        if self.axis_max <= self.axis_min:
            self.axis_min, self.axis_max = 1.5, 5.5
        self.axis_ticks = [float(value) for value in result.get('axis_ticks', [2, 3, 4, 5])]
        self.range_start = result.get('start')
        self.range_end = result.get('end')
        self.update()

    @staticmethod
    def _axis_label(value: float) -> str:
        if abs(value - round(value)) < 1e-7:
            return str(int(round(value)))
        return f'{value:.1f}'.replace('.', ',')

    @staticmethod
    def _point_label(value: float) -> str:
        if abs(value - round(value)) < 1e-7:
            return str(int(round(value)))
        return f'{value:.2f}'.replace('.', ',')

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        dark = self.dark
        text_color = QColor('#8F969F' if dark else '#78817D')
        grid_color = QColor('#2B2B2B' if dark else '#E2E8E3')
        line_color = QColor('#F0F2F4' if dark else '#2F7048')
        point_color = QColor('#FFFFFF' if dark else '#2F7048')

        left, right, top, bottom = 54.0, 18.0, 28.0, 42.0
        chart = QRectF(
            left, top,
            max(1.0, self.width() - left - right),
            max(1.0, self.height() - top - bottom),
        )
        value_span = max(1e-9, self.axis_max - self.axis_min)

        painter.setFont(self.font())
        guide_values = sorted(set(self.axis_ticks + [2.5, 3.5, 4.5]))
        for value in guide_values:
            if value < self.axis_min - 1e-7 or value > self.axis_max + 1e-7:
                continue
            y = chart.bottom() - (value - self.axis_min) / value_span * chart.height()
            painter.setPen(QPen(grid_color, 1, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(chart.left(), y), QPointF(chart.right(), y))
            painter.setPen(text_color)
            painter.drawText(
                QRectF(0, y - 9, left - 12, 18),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                self._axis_label(value),
            )

        valid_points: list[tuple[dict[str, Any], float]] = []
        for point in self.points:
            raw_value = point.get('average')
            try:
                value = float(raw_value) if raw_value is not None else None
            except (TypeError, ValueError):
                value = None
            if value is not None and math.isfinite(value):
                valid_points.append((point, value))

        if not valid_points:
            painter.setPen(text_color)
            painter.drawText(self.rect(), int(Qt.AlignmentFlag.AlignCenter), 'Нет оценок за выбранный период')
            painter.end()
            return

        # Empty calendar buckets are intentionally omitted by the data layer.
        # Draw one continuous path through every actual data point.
        count = len(valid_points)
        range_start = self.range_start
        range_end = self.range_end
        total_days = max(1, (range_end - range_start).days) if range_start and range_end else max(1, count - 1)
        coords: list[QPointF] = []
        for index, (data_point, value) in enumerate(valid_points):
            try:
                point_date = date.fromisoformat(str(data_point.get('date', '')))
            except (TypeError, ValueError):
                point_date = None
            if count == 1:
                x = chart.center().x()
            elif point_date is not None and range_start is not None:
                elapsed = (point_date - range_start).days
                x = chart.left() + max(0.0, min(1.0, elapsed / total_days)) * chart.width()
            else:
                x = chart.left() + index * chart.width() / max(1, count - 1)
            y = chart.bottom() - (value - self.axis_min) / value_span * chart.height()
            coords.append(QPointF(x, y))

        if len(coords) >= 2:
            # One polygon under the complete curve prevents alpha buildup at
            # segment joins and keeps the fill visually continuous.
            glow_rgb = (226, 235, 230) if dark else (57, 137, 82)
            line = QPainterPath()
            line.moveTo(coords[0])
            for point in coords[1:]:
                line.lineTo(point)

            area = QPainterPath(line)
            area.lineTo(coords[-1].x(), chart.bottom())
            area.lineTo(coords[0].x(), chart.bottom())
            area.closeSubpath()
            gradient = QLinearGradient(0, chart.top(), 0, chart.bottom())
            gradient.setColorAt(0.0, QColor(glow_rgb[0], glow_rgb[1], glow_rgb[2], 68 if dark else 78))
            gradient.setColorAt(0.42, QColor(glow_rgb[0], glow_rgb[1], glow_rgb[2], 34 if dark else 42))
            gradient.setColorAt(1.0, QColor(glow_rgb[0], glow_rgb[1], glow_rgb[2], 0))
            painter.fillPath(area, gradient)

            halo = QColor(glow_rgb[0], glow_rgb[1], glow_rgb[2], 92 if dark else 112)
            painter.setPen(QPen(halo, 8.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.drawPath(line)
            inner_halo = QColor(glow_rgb[0], glow_rgb[1], glow_rgb[2], 58 if dark else 72)
            painter.setPen(QPen(inner_halo, 4.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.drawPath(line)
            painter.setPen(QPen(line_color, 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.drawPath(line)

        marker_step = max(1, math.ceil(count / 72))
        value_label_indices = {0, count - 1}
        if count > 2:
            value_label_indices.add(count // 2)
        for index, ((data_point, value), coordinate) in enumerate(zip(valid_points, coords)):
            if index % marker_step == 0 or index == count - 1:
                radius = 3.6 if count <= 72 else 2.8
                painter.setPen(QPen(point_color, 1.1))
                painter.setBrush(point_color)
                painter.drawEllipse(coordinate, radius, radius)
            if index in value_label_indices:
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(text_color)
                text_rect = QRectF(coordinate.x() - 30, coordinate.y() - 25, 60, 18)
                painter.drawText(text_rect, int(Qt.AlignmentFlag.AlignCenter), self._point_label(value))
            bucket_average = data_point.get('bucket_average')
            bucket_text = self._point_label(float(bucket_average)) if bucket_average is not None else '—'
            data_point['tooltip'] = (
                f"{data_point.get('label', '')}: среднее с начала периода — {self._point_label(value)}; "
                f"за этот день — {bucket_text}; накоплено оценок: {data_point.get('cumulative_count', data_point.get('count', 0))}"
            )

        if count <= 7:
            label_indices = list(range(count))
        else:
            label_indices = sorted(set((0, count // 4, count // 2, (count * 3) // 4, count - 1)))
        painter.setPen(text_color)
        for label_index in label_indices:
            x = coords[label_index].x()
            label = str(valid_points[label_index][0].get('label', ''))
            rect = QRectF(x - 37, chart.bottom() + 10, 74, 22)
            painter.drawText(rect, int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop), label)
        painter.end()


class PinDialog(QDialog):
    def __init__(self, title: str, subtitle: str, parent: QWidget | None = None, *, allow_full_reset: bool = False) -> None:
        super().__init__(parent)
        self.reset_requested = False
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedWidth(410)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)
        self.shell = GlowFrame()
        self.shell._hovered = True
        shell_layout = QVBoxLayout(self.shell)
        shell_layout.setContentsMargins(28, 26, 28, 24)
        shell_layout.setSpacing(12)
        eyebrow = QLabel('ЗАЩИТА ДОСТУПА')
        set_ui_property(eyebrow, 'eyebrow', True)
        heading = QLabel(title)
        set_ui_property(heading, 'uiRole', 'pinHeading')
        note = QLabel(subtitle)
        set_ui_property(note, 'muted', True)
        note.setWordWrap(True)
        self.entry = QLineEdit()
        self.entry.setEchoMode(QLineEdit.EchoMode.Password)
        self.entry.setInputMethodHints(Qt.InputMethodHint.ImhDigitsOnly)
        self.entry.setMaxLength(12)
        self.entry.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.entry.setPlaceholderText('••••')
        set_ui_property(self.entry, 'pinEntry', True)
        self.error = QLabel('')
        set_ui_property(self.error, 'uiRole', 'error')
        buttons = QHBoxLayout()
        cancel = MacHoverButton('Отмена')
        cancel.clicked.connect(self.reject)
        accept = MacHoverButton('Продолжить')
        set_ui_property(accept, 'primary', True)
        accept.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(accept)
        shell_layout.addWidget(eyebrow)
        shell_layout.addWidget(heading)
        shell_layout.addWidget(note)
        shell_layout.addSpacing(5)
        shell_layout.addWidget(self.entry)
        shell_layout.addWidget(self.error)
        shell_layout.addSpacing(4)
        shell_layout.addLayout(buttons)
        if allow_full_reset:
            recovery = MacHoverButton('Забыли PIN? Сбросить PIN и все данные')
            set_ui_property(recovery, 'danger', True)
            recovery.clicked.connect(self._request_full_reset)
            shell_layout.addWidget(recovery)
        outer.addWidget(self.shell)
        self.entry.returnPressed.connect(self.accept)
        self.entry.setFocus()

    def _request_full_reset(self) -> None:
        self.reset_requested = True
        self.reject()

    def value(self) -> str:
        return self.entry.text().strip()


class GradeWindow(QMainWindow):
    def __init__(self, app: QApplication) -> None:
        super().__init__()
        self.qt_app = app
        self.data_dir = data_directory()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.settings = load_settings(self.data_dir)
        self.log_dir = self.data_dir / 'Logs'
        self.log_path = self.log_dir / 'grade_tracker.log'
        self._event_log_entries: list[str] = []
        self._log_lock = threading.Lock()
        self._log_dialog: StyledDialog | None = None
        self._log_view: QPlainTextEdit | None = None
        self._load_event_log()
        # One local dataset is used. Each completed refresh replaces grades
        # and homework in this store; no generated student/profile IDs are used.
        self._refresh_snapshot_imported = False
        self._refresh_grade_count = 0
        self._refresh_homework_count = 0
        self._refresh_grade_stage: GradeDatabase | None = None
        self._refresh_homework_stage: HomeworkDatabase | None = None
        self._refresh_homework_stage_dir: Path | None = None
        self._refresh_session_id: str | None = None
        self._last_completed_refresh_id: str | None = None
        self._last_completed_accept_grades = False
        self._refresh_completion_seen_at: float | None = None
        self.records: list[GradeRecord] = []
        self.homeworks: list[HomeworkRecord] = []
        self.hw_filter = 'all'
        self._drag_offset = None
        self._refresh_inflight = False
        self._refresh_started_at = 0.0
        self._grade_filtered: list[GradeRecord] = []
        self._grade_search_index = ()
        self._homework_search_index: dict[str, str] = {}
        self._homework_render_queue: list[HomeworkRecord] = []
        self._homework_render_index = 0
        self._homework_render_token = 0
        self._homework_render_last_due = None
        self.homework_page: QWidget | None = None
        self.performance_page: QWidget | None = None
        self.performance_back_button: QPushButton | None = None
        self.performance_header: QWidget | None = None
        self._grade_shown = 0
        self._grade_last_date: str | None = None
        self._grade_group_layout: QVBoxLayout | None = None
        self._grade_group_row_count = 0
        self.grade_more_button: QPushButton | None = None
        self._page_animation: QPropertyAnimation | None = None
        self._page_effects: dict[int, QGraphicsOpacityEffect] = {}
        self._icon_bindings: list[tuple[QPushButton, str]] = []
        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(110)
        self.search_timer.timeout.connect(self.refresh_grades_view)
        self.homework_search_timer = QTimer(self)
        self.homework_search_timer.setSingleShot(True)
        self.homework_search_timer.setInterval(130)
        self.homework_search_timer.timeout.connect(self.refresh_homework_view)
        self.db = GradeDatabase(self.data_dir / 'grades.sqlite3')
        self.hwdb = HomeworkDatabase(self.data_dir / 'homework.sqlite3')
        self.bridge = Bridge()
        self.bridge.status.connect(self._set_status)
        self.bridge.log_changed.connect(self._refresh_event_log_view)
        self.bridge.captured.connect(self._capture_received)
        self.bridge.download_finished.connect(self._attachment_download_finished)
        self.bridge.homework_filtered.connect(self._homework_filter_ready)
        self.connector = JournalConnector(
            self.data_dir, self.bridge.status.emit, self.bridge.captured.emit,
            persist_session=bool(self.settings.get('persist_session', True)),
        )
        self._init_ui()
        self._load_data()
        self._setup_timers()
        self.connect_button.setVisible(not bool(self.records or self.homeworks))

    def _init_ui(self) -> None:
        self.setWindowTitle(APP_NAME)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.resize(1240, 850)
        self.setMinimumSize(900, 640)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        central = QWidget()
        central.setObjectName('central')
        central.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        central.setAutoFillBackground(True)
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(7, 7, 7, 7)
        self.root = QFrame()
        self.root.setObjectName('root')
        self.root.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        outer.addWidget(self.root)
        root_layout = QVBoxLayout(self.root)
        root_layout.setContentsMargins(1, 1, 1, 1)
        root_layout.setSpacing(0)

        titlebar = DragBar(self)
        title_layout = QHBoxLayout(titlebar)
        title_layout.setContentsMargins(14, 0, 7, 0)
        title_layout.setSpacing(7)
        logo = QLabel()
        logo.setFixedSize(24, 24)
        logo.setPixmap(make_icon('brand', THEME_DARK, 22).pixmap(QSize(22, 22)))
        self.logo_label = logo
        set_ui_property(logo, 'uiRole', 'logo')
        title_layout.addWidget(logo)
        title_layout.addStretch(1)
        for icon_name, callback, close in (
            ('minimize', self.showMinimized, False),
            ('maximize', self._toggle_maximize, False),
            ('close', self.close, True),
        ):
            button = MacHoverButton()
            button.setText('')
            set_ui_property(button, 'windowControl', True)
            if close:
                set_ui_property(button, 'closeControl', True)
            button.setFixedSize(36, 28)
            button.setContentsMargins(0, 0, 0, 0)
            self._bind_icon(button, icon_name)
            button.setIconSize(QSize(13, 13))
            button.setAccessibleName({'minimize': 'Свернуть', 'maximize': 'Развернуть', 'close': 'Закрыть'}[icon_name])
            button.clicked.connect(callback)
            title_layout.addWidget(button, 0, Qt.AlignmentFlag.AlignCenter)
        root_layout.addWidget(titlebar)

        actions = QFrame()
        actions.setObjectName('actionBar')
        action_layout = QHBoxLayout(actions)
        action_layout.setContentsMargins(20, 12, 20, 10)
        action_layout.setSpacing(0)
        action_layout.addStretch(1)
        self.toolbar_capsule = QFrame()
        self.toolbar_capsule.setObjectName('toolbarCapsule')
        toolbar_layout = QHBoxLayout(self.toolbar_capsule)
        toolbar_layout.setContentsMargins(8, 6, 8, 6)
        toolbar_layout.setSpacing(7)
        self.connect_button = MacHoverButton('Подключить дневник')
        self._bind_icon(self.connect_button, 'connect')
        set_ui_property(self.connect_button, 'primary', True)
        self.connect_button.clicked.connect(self.connect_journal)
        self.refresh_button = MacHoverButton('Обновить оценки и ДЗ')
        self._bind_icon(self.refresh_button, 'refresh')
        self.refresh_button.clicked.connect(self.refresh_all)
        self.settings_button = MacHoverButton()
        self._bind_icon(self.settings_button, 'settings')
        set_ui_property(self.settings_button, 'iconOnly', True)
        self.settings_button.setToolTip('Настройки')
        self.settings_button.clicked.connect(lambda: self.navigate('settings'))
        self.theme_button = MacHoverButton()
        set_ui_property(self.theme_button, 'iconOnly', True)
        self.theme_button.setToolTip('Сменить тему')
        self.theme_button.setAccessibleName('Переключить светлую и тёмную тему')
        self.theme_button.clicked.connect(self.toggle_theme)
        self.more_button = MacHoverButton()
        self._bind_icon(self.more_button, 'more')
        set_ui_property(self.more_button, 'iconOnly', True)
        self.more_button.setToolTip('Дополнительно')
        self.more_button.clicked.connect(self._show_menu)
        self.profile_button = MacHoverButton()
        self._bind_icon(self.profile_button, 'profile')
        set_ui_property(self.profile_button, 'iconOnly', True)
        set_ui_property(self.profile_button, 'profileButton', True)
        self.profile_button.setToolTip('Успеваемость')
        self.profile_button.setAccessibleName('Открыть аналитику успеваемости')
        self.profile_button.setCheckable(True)
        self.profile_button.clicked.connect(self.open_performance)
        toolbar_layout.addWidget(self.connect_button)
        toolbar_layout.addWidget(self.refresh_button)
        toolbar_layout.addWidget(self.settings_button)
        toolbar_layout.addWidget(self.theme_button)
        toolbar_layout.addWidget(self.more_button)
        toolbar_layout.addWidget(self.profile_button)
        action_layout.addWidget(self.toolbar_capsule, 0, Qt.AlignmentFlag.AlignCenter)
        action_layout.addStretch(1)
        root_layout.addWidget(actions)
        rule = QFrame()
        rule.setObjectName('separator')
        root_layout.addWidget(rule)

        centered = QHBoxLayout()
        centered.setContentsMargins(20, 16, 20, 12)
        centered.addStretch(1)
        self.content_frame = QFrame()
        self.content_frame.setObjectName('contentFrame')
        self.content_frame.setMaximumWidth(1100)
        content_layout = QVBoxLayout(self.content_frame)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(13)
        title_row = QHBoxLayout()
        self.page_title = QLabel('Оценки')
        set_ui_property(self.page_title, 'uiRole', 'pageTitle')
        title_row.addWidget(self.page_title)
        title_row.addStretch(1)
        content_layout.addLayout(title_row)

        self.nav_buttons: list[QPushButton] = []
        nav = QGridLayout()
        nav.setSpacing(9)
        nav.setColumnStretch(0, 1)
        nav.setColumnStretch(1, 1)
        nav.setColumnStretch(2, 1)
        for column, (label, key, icon_name) in enumerate((('Оценки', 'grades', 'grades'), ('Домашнее задание', 'homework', 'homework'), ('Статистика', 'stats', 'stats'))):
            button = MacHoverButton(label)
            self._bind_icon(button, icon_name)
            set_ui_property(button, 'nav', True)
            button.setCheckable(True)
            button.clicked.connect(lambda checked=False, selected=key: self.navigate(selected))
            nav.addWidget(button, 0, column)
            self.nav_buttons.append(button)
        self.nav_container = QWidget()
        self.nav_container.setLayout(nav)
        content_layout.addWidget(self.nav_container)

        self.pages = QStackedWidget()
        self.pages.currentChanged.connect(self._animate_page)
        self.pages.addWidget(self._build_grades_page())
        self.pages.addWidget(self._build_homework_page())
        self.pages.addWidget(self._build_stats_page())
        self.pages.addWidget(self._build_settings_page())
        self.pages.addWidget(self._build_performance_page())
        content_layout.addWidget(self.pages, 1)
        footer = QHBoxLayout()
        # Status details are retained in the event log instead of occupying
        # the persistent bottom edge of the main screen.
        self.status = QLabel('Готово', self)
        self.status.hide()
        self.info_button = MacHoverButton()
        self._bind_icon(self.info_button, 'info')
        set_ui_property(self.info_button, 'iconOnly', True)
        self.info_button.setToolTip('О программе и хранении данных')
        self.info_button.clicked.connect(self.show_info)
        footer.addStretch(1)
        footer.addWidget(self.info_button)
        content_layout.addLayout(footer)
        centered.addWidget(self.content_frame, 1)
        centered.addStretch(1)
        root_layout.addLayout(centered, 1)

        apply_theme(self.qt_app, self.settings.get('theme') == 'dark', self)
        self._refresh_icons()
        self._update_navigation('grades')
        self._build_tray()

    def _bind_icon(self, button: QPushButton, name: str) -> None:
        self._icon_bindings.append((button, name))
        button.setIcon(make_icon(name, THEME_DARK))
        button.setIconSize(QSize(18, 18))

    def _refresh_icons(self) -> None:
        if hasattr(self, 'logo_label'):
            self.logo_label.setPixmap(make_icon('brand', THEME_DARK, 22).pixmap(QSize(22, 22)))
        for button, name in list(self._icon_bindings):
            try:
                if button is not None:
                    if isinstance(button, MacHoverButton):
                        button.set_theme(THEME_DARK)
                    if bool(button.property('backButton')):
                        button.setIcon(make_icon(name, THEME_DARK, 24))
                        button.setIconSize(QSize(25, 25))
                    else:
                        button.setIcon(make_icon(name, THEME_DARK))
            except RuntimeError:
                continue
        if hasattr(self, 'theme_button'):
            self.theme_button.setIcon(make_icon('moon' if THEME_DARK else 'sun', THEME_DARK, 20))
            self.theme_button.setIconSize(QSize(20, 20))
            self.theme_button.setToolTip('Переключить на светлую тему' if THEME_DARK else 'Переключить на тёмную тему')
        if hasattr(self, 'tray'):
            self.tray.setIcon(make_icon('grades', THEME_DARK))

    def open_performance(self) -> None:
        if self.pages.currentIndex() == 4:
            self.navigate('grades')
        else:
            self.navigate('performance')

    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(self)
        self.tray.setToolTip(APP_NAME)
        self.tray.setIcon(make_icon('grades', THEME_DARK))
        menu = QMenu()
        menu.addAction(make_icon('grades', THEME_DARK), 'Открыть журнал', self.showNormal)
        menu.addAction(make_icon('refresh', THEME_DARK), 'Обновить оценки и ДЗ', self.refresh_all)
        menu.addSeparator()
        menu.addAction(make_icon('settings', THEME_DARK), 'Настройки', lambda: self.navigate('settings'))
        menu.addAction('Выход', self.quit_app)
        self.tray.setContextMenu(menu)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()

    def _build_grades_page(self) -> QWidget:
        page = QWidget()
        page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        page.setAutoFillBackground(True)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(11)
        filters = QHBoxLayout()
        filters.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText('⌕  Поиск по предмету, теме или виду работы')
        self.search.textChanged.connect(lambda _text: self.search_timer.start())
        self.subject_filter = QComboBox()
        self.subject_filter.addItem('Все предметы')
        self.subject_filter.currentTextChanged.connect(self.refresh_grades_view)
        self.period_filter = QComboBox()
        self.period_filter.addItem('Все периоды')
        self.period_filter.currentTextChanged.connect(self.refresh_grades_view)
        filters.addWidget(self.search, 3)
        filters.addWidget(self.subject_filter, 1)
        filters.addWidget(self.period_filter, 1)
        layout.addLayout(filters)
        self.grade_scroll = QScrollArea()
        self.grade_scroll.setObjectName('gradeScroll')
        self.grade_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.grade_scroll.setWidgetResizable(True)
        self.grade_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.grade_content = QWidget()
        self.grade_content.setObjectName('gradeContent')
        self.grade_content.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.grade_content.setAutoFillBackground(True)
        self.grade_layout = QVBoxLayout(self.grade_content)
        self.grade_layout.setContentsMargins(2, 3, 5, 8)
        self.grade_layout.setSpacing(8)
        self.grade_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.grade_scroll.setWidget(self.grade_content)
        layout.addWidget(self.grade_scroll, 1)
        return page

    def _build_homework_page(self) -> QWidget:
        page = QWidget()
        self.homework_page = page
        page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        page.setAutoFillBackground(True)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        head = QHBoxLayout()
        label = QLabel('Домашнее задание')
        set_ui_property(label, 'uiRole', 'sectionTitle')
        self.homework_count = QLabel('')
        set_ui_property(self.homework_count, 'muted', True)
        head.addWidget(label)
        head.addStretch(1)
        head.addWidget(self.homework_count)
        layout.addLayout(head)
        self.hw_filter_bar = QFrame(page)
        self.hw_filter_bar.setObjectName('homeworkFilterBar')
        self.hw_filter_bar.setFrameShape(QFrame.Shape.NoFrame)
        self.hw_filter_bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.hw_filter_bar.setFixedHeight(52)
        self.hw_filter_bar.setMinimumHeight(52)
        self.hw_filter_bar.setMaximumHeight(52)
        self.hw_filter_bar.setMinimumWidth(0)
        self.hw_filter_bar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        filters = QHBoxLayout(self.hw_filter_bar)
        filters.setContentsMargins(0, 0, 0, 0)
        filters.setSpacing(8)
        self.hw_buttons: dict[str, QPushButton] = {}
        for text, key in (('Все задания', 'all'), ('На сегодня', 'today'), ('На завтра', 'tomorrow'), ('На неделю', 'week')):
            button = MacHoverButton(text)
            button.setObjectName(f'homeworkFilter_{key}')
            button.setCheckable(True)
            button.setMinimumHeight(40)
            button.setMaximumHeight(42)
            button.setMinimumWidth(104)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            set_ui_property(button, 'homeworkPeriodButton', True)
            button.clicked.connect(lambda checked=False, value=key: self.set_hw_filter(value))
            filters.addWidget(button, 1)
            self.hw_buttons[key] = button
        self.hw_filter_bar.setVisible(True)
        layout.addWidget(self.hw_filter_bar, 0)
        self.homework_search = QLineEdit()
        self.homework_search.setPlaceholderText('Поиск по предмету или заданию')
        self.homework_search.textChanged.connect(lambda _text: self.homework_search_timer.start())
        layout.addWidget(self.homework_search)
        self.hw_area = QScrollArea()
        self.hw_area.setObjectName('homeworkScroll')
        self.hw_area.setFrameShape(QFrame.Shape.NoFrame)
        self.hw_area.setWidgetResizable(True)
        self.hw_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.hw_content = QWidget()
        self.hw_content.setObjectName('homeworkContent')
        self.hw_content.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.hw_content.setAutoFillBackground(True)
        self.hw_content.setMinimumWidth(0)
        self.hw_content.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        self.hw_layout = QVBoxLayout(self.hw_content)
        self.hw_layout.setContentsMargins(2, 3, 5, 8)
        self.hw_layout.setSpacing(9)
        self.hw_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.hw_area.setWidget(self.hw_content)
        layout.addWidget(self.hw_area, 1)
        return page

    def _build_stats_page(self) -> QWidget:
        page = QWidget()
        page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        page.setAutoFillBackground(True)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(13)
        self.stats_metric_labels: dict[str, QLabel] = {}
        grid = QGridLayout()
        grid.setSpacing(9)
        metric_specs = (
            ('weighted', 'Средневзвешенный'),
            ('mean_subject', 'Среднее по предметам'),
            ('plain', 'Среднее арифметическое'),
            ('count', 'Оценок'),
        )
        for index, (key, caption) in enumerate(metric_specs):
            card = self._metric_card(caption)
            value = card.findChild(QLabel, 'metricValue')
            self.stats_metric_labels[key] = value
            grid.addWidget(card, 0, index)
        layout.addLayout(grid)
        section = QLabel('По предметам')
        set_ui_property(section, 'uiRole', 'sectionTitle')
        layout.addWidget(section)
        self.stats_area = QScrollArea()
        self.stats_area.setObjectName('statsScroll')
        self.stats_area.setFrameShape(QFrame.Shape.NoFrame)
        self.stats_area.setWidgetResizable(True)
        self.stats_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.stats_content = QWidget()
        self.stats_content.setObjectName('statsContent')
        self.stats_content.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.stats_content.setAutoFillBackground(True)
        self.stats_layout = QVBoxLayout(self.stats_content)
        self.stats_layout.setContentsMargins(2, 3, 5, 8)
        self.stats_layout.setSpacing(8)
        self.stats_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.stats_area.setWidget(self.stats_content)
        layout.addWidget(self.stats_area, 1)
        return page

    def _build_performance_page(self) -> QWidget:
        page = QWidget()
        self.performance_page = page
        page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        page.setAutoFillBackground(True)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.performance_header = QWidget(page)
        self.performance_header.setObjectName('performanceHeader')
        self.performance_header.setMinimumHeight(48)
        self.performance_header.setMaximumHeight(52)
        header_layout = QHBoxLayout(self.performance_header)
        header_layout.setContentsMargins(2, 0, 2, 0)
        header_layout.setSpacing(10)
        self.performance_back_button = MacHoverButton()
        self._bind_icon(self.performance_back_button, 'back')
        self.performance_back_button.setFixedSize(46, 44)
        set_ui_property(self.performance_back_button, 'iconOnly', True)
        set_ui_property(self.performance_back_button, 'backButton', True)
        self.performance_back_button.setToolTip('Вернуться к оценкам')
        self.performance_back_button.setAccessibleName('Вернуться к оценкам')
        self.performance_back_button.clicked.connect(lambda: self.navigate('grades'))
        header_description = QLabel('Изменение среднего балла за выбранный период')
        set_ui_property(header_description, 'muted', True)
        header_layout.addWidget(self.performance_back_button, 0, Qt.AlignmentFlag.AlignVCenter)
        header_layout.addWidget(header_description, 1, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.performance_header, 0)
        self.performance_header.setVisible(True)

        scroll = QScrollArea()
        scroll.setObjectName('performanceScroll')
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName('performanceContent')
        content.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        content.setAutoFillBackground(True)
        box = QVBoxLayout(content)
        box.setContentsMargins(2, 3, 5, 9)
        box.setSpacing(12)
        box.setAlignment(Qt.AlignmentFlag.AlignTop)

        filters = GlowFrame()
        filter_layout = QHBoxLayout(filters)
        filter_layout.setContentsMargins(15, 12, 15, 12)
        filter_layout.setSpacing(12)
        subject_column = QVBoxLayout()
        subject_label = QLabel('Предмет')
        set_ui_property(subject_label, 'muted', True)
        self.performance_subject_combo = QComboBox()
        self.performance_subject_combo.addItem(ALL_SUBJECTS, ALL_SUBJECTS)
        prepare_combo(self.performance_subject_combo, THEME_DARK)
        subject_column.addWidget(subject_label)
        subject_column.addWidget(self.performance_subject_combo)
        period_column = QVBoxLayout()
        period_label = QLabel('Период')
        set_ui_property(period_label, 'muted', True)
        self.performance_period_combo = QComboBox()
        for label, key in (
            ('Неделя', 'week'),
            ('Месяц', 'month'),
            ('Четверть', 'quarter'),
            ('Год', 'year'),
        ):
            self.performance_period_combo.addItem(label, key)
        self.performance_period_combo.setCurrentIndex(1)
        prepare_combo(self.performance_period_combo, THEME_DARK)
        period_column.addWidget(period_label)
        period_column.addWidget(self.performance_period_combo)
        filter_layout.addLayout(subject_column, 2)
        filter_layout.addLayout(period_column, 1)
        box.addWidget(filters)

        summary = QGridLayout()
        summary.setSpacing(10)
        self.performance_average_value = QLabel('—')
        self.performance_count_value = QLabel('0')
        for col, (caption, value, object_name) in enumerate((
            ('Средний балл', self.performance_average_value, 'performanceAverage'),
            ('Оценок в периоде', self.performance_count_value, 'performanceCount'),
        )):
            card = GlowFrame()
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(16, 11, 16, 12)
            label = QLabel(caption)
            set_ui_property(label, 'muted', True)
            set_ui_property(value, 'metricValue', True)
            value.setObjectName(object_name)
            card_layout.addWidget(label)
            card_layout.addWidget(value)
            summary.addWidget(card, 0, col)
        box.addLayout(summary)

        chart_card = GlowFrame()
        chart_layout = QVBoxLayout(chart_card)
        chart_layout.setContentsMargins(15, 13, 15, 10)
        chart_layout.setSpacing(6)
        chart_title = QLabel('Динамика среднего балла')
        set_ui_property(chart_title, 'uiRole', 'sectionTitle')
        chart_layout.addWidget(chart_title)
        self.performance_chart = PerformanceChart()
        chart_layout.addWidget(self.performance_chart, 1)
        box.addWidget(chart_card, 1)

        self.performance_note = QLabel('Каждая точка показывает среднее всех оценок с начала выбранного периода. Последняя точка совпадает со средним выше.')
        set_ui_property(self.performance_note, 'muted', True)
        self.performance_note.setWordWrap(True)
        box.addWidget(self.performance_note)

        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        self.performance_subject_combo.currentIndexChanged.connect(self.update_performance)
        self.performance_period_combo.currentIndexChanged.connect(self.update_performance)
        return page

    @staticmethod
    def _format_performance_average(value: float | None) -> str:
        return '—' if value is None else f'{value:.2f}'.replace('.', ',')

    def refresh_performance_page(self) -> None:
        if not hasattr(self, 'performance_subject_combo'):
            return
        previous = str(self.performance_subject_combo.currentData() or ALL_SUBJECTS)
        self.performance_subject_combo.blockSignals(True)
        self.performance_subject_combo.clear()
        self.performance_subject_combo.addItem(ALL_SUBJECTS, ALL_SUBJECTS)
        for subject in sorted({record.subject for record in self.records if record.subject}, key=str.casefold):
            self.performance_subject_combo.addItem(subject, subject)
        index = self.performance_subject_combo.findData(previous)
        self.performance_subject_combo.setCurrentIndex(index if index >= 0 else 0)
        self.performance_subject_combo.blockSignals(False)
        self.update_performance()

    def update_performance(self, *_args) -> None:
        if not hasattr(self, 'performance_chart'):
            return
        result = build_performance_series(
            self.records,
            subject=str(self.performance_subject_combo.currentData() or ALL_SUBJECTS),
            period=str(self.performance_period_combo.currentData() or 'month'),
        )
        self.performance_average_value.setText(self._format_performance_average(result['average']))
        self.performance_count_value.setText(str(result['count']))
        self.performance_chart.set_series(result, dark=THEME_DARK)

        if result['start'] and result['end']:
            date_range = f"{result['start'].strftime('%d.%m.%Y')} — {result['end'].strftime('%d.%m.%Y')}"
        else:
            date_range = 'за выбранный период'
        subject = str(self.performance_subject_combo.currentData() or ALL_SUBJECTS)
        if subject == ALL_SUBJECTS:
            explanation = 'Учитывается каждая оценка всех предметов. Точки показывают накопительное среднее от начала периода.'
        else:
            explanation = f'Учитывается каждая оценка предмета «{subject}». Точки показывают накопительное среднее от начала периода.'
        if str(self.performance_period_combo.currentData() or '') == 'quarter':
            if result.get('quarter_fallback'):
                explanation += ' Метка учебной четверти не передана дневником, поэтому использованы последние 92 дня.'
            elif result.get('period_label'):
                explanation += f" Выбрана последняя четверть из данных: {result['period_label']}."
        if result['shifted_to_data']:
            explanation += ' За текущий интервал оценок нет, поэтому показан последний интервал с данными.'
        if result['count'] == 0:
            explanation += ' Оценок с корректной датой не найдено.'
        if result['undated_count']:
            explanation += f" Не учтено оценок без даты: {result['undated_count']}."
        if result['invalid_count']:
            explanation += f" Пропущено некорректных значений: {result['invalid_count']}."
        self.performance_note.setText(f'{date_range}. {explanation}')

    def _build_settings_page(self) -> QWidget:
        page = QWidget()
        page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        page.setAutoFillBackground(True)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setObjectName('settingsScroll')
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName('settingsContent')
        content.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        content.setAutoFillBackground(True)
        box = QVBoxLayout(content)
        box.setContentsMargins(2, 3, 5, 8)
        box.setSpacing(10)
        box.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.persist_check = QCheckBox('Сохранять авторизованную сессию браузера на этом компьютере')
        self.persist_check.setChecked(bool(self.settings.get('persist_session', True)))
        self.persist_check.toggled.connect(self.change_persist)
        box.addWidget(self._settings_card('Подключение', self.persist_check))

        auto_row = QWidget()
        ar = QHBoxLayout(auto_row)
        ar.setContentsMargins(0, 0, 0, 0)
        self.auto_check = QCheckBox('Автоматически обновлять оценки и домашнее задание')
        self.auto_check.setChecked(bool(self.settings.get('auto_refresh', False)))
        self.auto_check.toggled.connect(self.configure_auto_refresh)
        self.auto_value = QSpinBox()
        self.auto_value.setRange(1, 3600)
        self.auto_value.setMinimumWidth(100)
        self.auto_value.setMaximumWidth(116)
        self.auto_value.setFixedHeight(44)
        self.auto_value.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.UpDownArrows)
        self.auto_value.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.auto_value.setValue(int(self.settings.get('refresh_value', 5)))
        self.auto_unit = QComboBox()
        self.auto_unit.setMinimumWidth(82)
        self.auto_unit.setMaximumWidth(92)
        self.auto_unit.setFixedHeight(44)
        self.auto_unit.addItems(['сек', 'мин'])
        self.auto_unit.setCurrentText(self.settings.get('refresh_unit', 'мин'))
        self._sync_interval_minimum(self.auto_unit.currentText())
        self.auto_value.valueChanged.connect(self.save_refresh_interval)
        self.auto_unit.currentTextChanged.connect(self._sync_interval_minimum)
        self.auto_unit.currentTextChanged.connect(self.save_refresh_interval)
        ar.addWidget(self.auto_check)
        ar.addStretch(1)
        ar.addWidget(self.auto_value)
        ar.addWidget(self.auto_unit)
        box.addWidget(self._settings_card('Автообновление', auto_row))

        data_row = QWidget()
        dr = QHBoxLayout(data_row)
        dr.setContentsMargins(0, 0, 0, 0)
        imp = MacHoverButton('Импорт JSON / HAR')
        self._bind_icon(imp, 'import')
        imp.clicked.connect(self.import_files)
        exp = MacHoverButton('Экспорт CSV')
        self._bind_icon(exp, 'export')
        exp.clicked.connect(self.export_csv)
        folder = MacHoverButton('Папка данных')
        self._bind_icon(folder, 'folder')
        folder.clicked.connect(self.open_data_folder)
        dr.addWidget(imp)
        dr.addWidget(exp)
        dr.addWidget(folder)
        box.addWidget(self._settings_card('Данные', data_row))

        conn_row = QWidget()
        cr = QHBoxLayout(conn_row)
        cr.setContentsMargins(0, 0, 0, 0)
        force = MacHoverButton('Принудительно подключить дневник')
        self._bind_icon(force, 'connect')
        force.clicked.connect(self.force_connect)
        refresh = MacHoverButton('Обновить сейчас')
        self._bind_icon(refresh, 'refresh')
        refresh.clicked.connect(self.refresh_all)
        cr.addWidget(force)
        cr.addWidget(refresh)
        box.addWidget(self._settings_card('Управление дневником', conn_row))

        security_row = QWidget()
        sr = QHBoxLayout(security_row)
        sr.setContentsMargins(0, 0, 0, 0)
        pin_btn = MacHoverButton('Установить / изменить PIN')
        self._bind_icon(pin_btn, 'lock')
        pin_btn.clicked.connect(self.set_pin)
        self.remove_pin_button = MacHoverButton('−  Отключить PIN, сохранив данные')
        self.remove_pin_button.setEnabled(bool(self.settings.get('pin_hash')))
        self.remove_pin_button.clicked.connect(self.remove_pin)
        sr.addWidget(pin_btn)
        sr.addWidget(self.remove_pin_button)
        box.addWidget(self._settings_card('Безопасность', security_row))

        diagnostics_row = QWidget()
        diagnostics_layout = QHBoxLayout(diagnostics_row)
        diagnostics_layout.setContentsMargins(0, 0, 0, 0)
        diagnostics_button = MacHoverButton('Открыть журнал событий')
        self._bind_icon(diagnostics_button, 'info')
        diagnostics_button.clicked.connect(self.open_event_log)
        logs_folder_button = MacHoverButton('Папка журнала')
        self._bind_icon(logs_folder_button, 'folder')
        logs_folder_button.clicked.connect(self.open_log_folder)
        diagnostics_layout.addWidget(diagnostics_button)
        diagnostics_layout.addWidget(logs_folder_button)
        box.addWidget(self._settings_card('Диагностика', diagnostics_row))

        info = QLabel('Неофициальный некоммерческий форк для локального использования. PIN блокирует интерфейс, но не шифрует файлы базы данных.')
        set_ui_property(info, 'muted', True)
        info.setWordWrap(True)
        box.addWidget(info)
        scroll.setWidget(content)
        layout.addWidget(scroll)
        return page

    def _metric_card(self, caption: str) -> GlowFrame:
        card = GlowFrame()
        box = QVBoxLayout(card)
        box.setContentsMargins(17, 13, 17, 14)
        box.setSpacing(7)
        label = QLabel(caption)
        set_ui_property(label, 'muted', True)
        value = QLabel('—')
        value.setObjectName('metricValue')
        set_ui_property(value, 'metricValue', True)
        box.addWidget(label)
        box.addWidget(value)
        return card

    def _settings_card(self, title: str, child: QWidget) -> GlowFrame:
        card = GlowFrame()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 13, 16, 14)
        layout.setSpacing(10)
        label = QLabel(title)
        set_ui_property(label, 'uiRole', 'subjectTitle')
        layout.addWidget(label)
        layout.addWidget(child)
        return card

    def _setup_timers(self) -> None:
        self.inbox_timer = QTimer(self)
        self.inbox_timer.setInterval(1200)
        self.inbox_timer.timeout.connect(self.poll_inbox)
        self.inbox_timer.start()
        self.auto_timer = QTimer(self)
        self.auto_timer.timeout.connect(self.refresh_all)
        if self.settings.get('auto_refresh'):
            self.auto_timer.start(interval_ms(self.settings))

    def _load_data(self) -> None:
        self.records = self.db.get_records()
        self.homeworks = self.hwdb.get_records()
        self._grade_search_index = build_grade_search_index(self.records)
        self._homework_search_index = build_homework_search_index(self.homeworks)
        self._refresh_all_views()
        self.connect_button.setVisible(not bool(self.records or self.homeworks))
        self._queue_control_repair()

    @staticmethod
    def _clear_layout(layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
            child_layout = item.layout()
            if child_layout is not None:
                GradeWindow._clear_layout(child_layout)

    def _refresh_all_views(self) -> None:
        self.refresh_grades_view()
        self.refresh_homework_view()
        self.refresh_stats_view()
        self.refresh_performance_page()

    def _update_filter_items(self) -> None:
        if not hasattr(self, 'subject_filter'):
            return
        current_subject = self.subject_filter.currentText() or 'Все предметы'
        current_period = self.period_filter.currentText() or 'Все периоды'
        self.subject_filter.blockSignals(True)
        self.period_filter.blockSignals(True)
        self.subject_filter.clear()
        self.subject_filter.addItem('Все предметы')
        self.subject_filter.addItems(sorted({r.subject for r in self.records if r.subject}, key=str.casefold))
        self.period_filter.clear()
        self.period_filter.addItem('Все периоды')
        self.period_filter.addItems(sorted({r.period for r in self.records if r.period}, key=str.casefold))
        self.subject_filter.setCurrentText(current_subject if current_subject in [self.subject_filter.itemText(i) for i in range(self.subject_filter.count())] else 'Все предметы')
        self.period_filter.setCurrentText(current_period if current_period in [self.period_filter.itemText(i) for i in range(self.period_filter.count())] else 'Все периоды')
        self.subject_filter.blockSignals(False)
        self.period_filter.blockSignals(False)

    def refresh_grades_view(self) -> None:
        if not hasattr(self, 'grade_layout'):
            return
        self._update_filter_items()
        needle = normalize_search_text(self.search.text())
        subject = self.subject_filter.currentText()
        period = self.period_filter.currentText()
        self._grade_filtered = [
            row for row, searchable in self._grade_search_index
            if (subject == 'Все предметы' or row.subject == subject)
            and (period == 'Все периоды' or row.period == period)
            and (not needle or needle in searchable)
        ]
        self._grade_filtered.sort(key=lambda row: (row.date or '', row.subject.casefold(), row.topic.casefold()), reverse=True)
        self._clear_layout(self.grade_layout)
        self.grade_more_button = None
        self._grade_shown = 0
        self._grade_last_date = None
        self._grade_group_layout = None
        self._grade_group_row_count = 0
        self._append_grade_chunk()

    def _append_grade_chunk(self, load_all: bool = False) -> None:
        if hasattr(self, 'grade_more_button') and self.grade_more_button is not None:
            self.grade_more_button.deleteLater()
            self.grade_more_button = None
        if not self._grade_filtered:
            empty = QLabel('Пока нет оценок')
            set_ui_property(empty, 'muted', True)
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setMinimumHeight(190)
            self.grade_layout.addWidget(empty)
            self._set_status('')
            return
        start = self._grade_shown
        end = len(self._grade_filtered) if load_all else min(start + PAGE_SIZE, len(self._grade_filtered))
        for record in self._grade_filtered[start:end]:
            value_date = record.date or ''
            if self._grade_group_layout is None or value_date != self._grade_last_date:
                pill = QFrame()
                pill.setObjectName('datePill')
                pill_layout = QHBoxLayout(pill)
                pill_layout.setContentsMargins(13, 6, 13, 6)
                day = QLabel(display_date(value_date))
                set_ui_property(day, 'eyebrow', True)
                pill_layout.addWidget(day)
                pill_layout.addStretch(1)
                self.grade_layout.addWidget(pill)
                group = GlowFrame()
                group_layout = QVBoxLayout(group)
                group_layout.setContentsMargins(8, 6, 8, 6)
                group_layout.setSpacing(0)
                self.grade_layout.addWidget(group)
                self._grade_group_layout = group_layout
                self._grade_last_date = value_date
                self._grade_group_row_count = 0
            elif self._grade_group_row_count > 0:
                separator = QFrame()
                separator.setObjectName('separator')
                self._grade_group_layout.addWidget(separator)
            row = GradeRow()
            line = QHBoxLayout(row)
            line.setContentsMargins(13, 9, 13, 9)
            line.setSpacing(12)
            left = QVBoxLayout()
            left.setSpacing(3)
            subject_label = QLabel(record.subject)
            set_ui_property(subject_label, 'uiRole', 'subjectTitle')
            topic_label = QLabel(record.topic or 'Тема не указана')
            set_ui_property(topic_label, 'soft', True)
            topic_label.setWordWrap(True)
            work = QLabel(record.work_kind or record.work_type or 'Вид работы не указан')
            set_ui_property(work, 'muted', True)
            set_ui_property(work, 'uiRole', 'secondarySmall')
            left.addWidget(subject_label)
            left.addWidget(topic_label)
            left.addWidget(work)
            line.addLayout(left, 1)
            if record.weight is not None:
                weight = QLabel(f'×{record.weight:g}')
            else:
                weight = QLabel('—')
            set_ui_property(weight, 'weightBadge', True)
            weight.setAlignment(Qt.AlignmentFlag.AlignCenter)
            weight.setFixedSize(38, 34)
            mark = QLabel(format_grade(record))
            set_ui_property(mark, 'gradeBadge', True)
            grade_level = str(int(record.grade)) if float(record.grade).is_integer() and 2 <= int(record.grade) <= 5 else 'other'
            set_ui_property(mark, 'gradeLevel', grade_level)
            mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
            mark.setFixedSize(48, 42)
            line.addWidget(weight)
            line.addWidget(mark)
            row.clicked.connect(lambda item=record: self.show_grade_details(item))
            self._grade_group_layout.addWidget(row)
            self._grade_group_row_count += 1
            self._grade_shown += 1
        remaining = len(self._grade_filtered) - self._grade_shown
        if remaining > 0:
            self.grade_more_button = MacHoverButton(f'Загрузить все остальные оценки  ·  {remaining}')
            self.grade_more_button.clicked.connect(lambda checked=False: self._append_grade_chunk(load_all=True))
            self.grade_layout.addWidget(self.grade_more_button, alignment=Qt.AlignmentFlag.AlignHCenter)
        if remaining <= 0:
            self.grade_layout.addStretch(1)
        self._set_status(f'{self._grade_shown} из {len(self._grade_filtered)} оценок')

    def show_grade_details(self, record: GradeRecord) -> None:
        dialog = StyledDialog('Оценка', self, width=450)
        dialog.setWindowTitle('Оценка')
        dialog.heading.setText('Оценка')

        subject = QLabel(record.subject)
        set_ui_property(subject, 'uiRole', 'dialogTitle')
        dialog.body_layout.addWidget(subject)

        grade_row = QHBoxLayout()
        grade_label = QLabel('Оценка')
        set_ui_property(grade_label, 'muted', True)
        grade_value = QLabel(format_grade(record))
        set_ui_property(grade_value, 'gradeBadge', True)
        grade_level = str(int(record.grade)) if float(record.grade).is_integer() and 2 <= int(record.grade) <= 5 else 'other'
        set_ui_property(grade_value, 'gradeLevel', grade_level)
        grade_value.setAlignment(Qt.AlignmentFlag.AlignCenter)
        grade_value.setFixedSize(48, 40)
        grade_row.addWidget(grade_label)
        grade_row.addStretch(1)
        grade_row.addWidget(grade_value)
        dialog.body_layout.addLayout(grade_row)

        details = (
            ('Вес', str(record.weight) if record.weight is not None else '—'),
            ('Дата', display_date(record.date)),
            ('Тема', record.topic or '—'),
            ('Вид работы', record.work_kind or record.work_type or '—'),
        )
        for index, (caption, value) in enumerate(details):
            separator = QFrame()
            separator.setObjectName('separator')
            dialog.body_layout.addWidget(separator)
            row = QHBoxLayout()
            row.setContentsMargins(0, 2, 0, 2)
            row.setSpacing(14)
            name = QLabel(caption)
            set_ui_property(name, 'muted', True)
            name.setMinimumWidth(84)
            val = QLabel(value)
            val.setWordWrap(True)
            val.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            row.addWidget(name)
            row.addWidget(val, 1)
            dialog.body_layout.addLayout(row)

        dialog.exec()

    def refresh_homework_view(self) -> None:
        """Filter and sort the homework list off the UI thread, then render in chunks."""
        if not hasattr(self, 'hw_layout'):
            return
        self._queue_control_repair()
        # The filter bar is a normal child of the homework page. Its parent
        # page controls visibility; data refreshes must never hide/reparent it.
        if hasattr(self, 'hw_filter_bar'):
            self.hw_filter_bar.setFixedHeight(52)
            self.hw_filter_bar.setVisible(True)
            for filter_button in self.hw_buttons.values():
                filter_button.setVisible(True)
        self._homework_render_token += 1
        token = self._homework_render_token
        self._clear_layout(self.hw_layout)
        self._homework_render_queue = []
        self._homework_render_index = 0
        self._homework_render_last_due = None

        today = date.today()
        if self.hw_filter == 'today':
            start = end = today
        elif self.hw_filter == 'tomorrow':
            start = end = today + timedelta(days=1)
        elif self.hw_filter == 'week':
            start = today - timedelta(days=today.weekday())
            end = start + timedelta(days=6)
        else:
            start = end = None

        needle = normalize_search_text(self.homework_search.text()) if hasattr(self, 'homework_search') else ''
        source = tuple(self.homeworks)
        search_index = dict(self._homework_search_index)
        self.homework_count.setText('Поиск заданий…')
        loading = QLabel('Загружаю задания…')
        set_ui_property(loading, 'muted', True)
        loading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        loading.setMinimumHeight(120)
        self.hw_layout.addWidget(loading)
        self.hw_layout.addStretch(1)
        for key, button in self.hw_buttons.items():
            button.setVisible(True)
            button.setChecked(key == self.hw_filter)

        # The default "all tasks" view is the common entry point. Its source
        # list is already sorted by the database, so skip thread startup and
        # filtering entirely; render the first eight cards immediately.
        if self.hw_filter == 'all' and not needle:
            self._homework_filter_ready(token, source)
            return

        def filter_worker() -> None:
            selected: list[HomeworkRecord] = []
            for homework in source:
                raw_due = homework.due_date or homework.lesson_date
                try:
                    due = date.fromisoformat(raw_due[:10]) if raw_due else None
                except (ValueError, TypeError):
                    due = None
                if start is not None and (due is None or not start <= due <= end):
                    continue
                if needle and needle not in search_index.get(homework.local_key, ''):
                    continue
                selected.append(homework)
            selected.sort(key=lambda item: (
                item.due_date or item.lesson_date or '9999-12-31',
                item.subject.casefold(), item.title.casefold(),
            ))
            self.bridge.homework_filtered.emit(token, selected)

        threading.Thread(
            target=filter_worker, name='GradeTrackerHomeworkFilter', daemon=True,
        ).start()

    def _homework_filter_ready(self, token: int, selected: object) -> None:
        """Apply background filtering results on the Qt main thread."""
        if token != self._homework_render_token:
            return
        self._clear_layout(self.hw_layout)
        items = list(selected) if isinstance(selected, (list, tuple)) else []
        self.homework_count.setText(f'{len(items)} заданий')
        self._homework_render_queue = items
        self._homework_render_index = 0
        self._homework_render_last_due = None

        if not items:
            if not self.homeworks:
                message = 'Дневник пока не передал данные о домашних заданиях'
            elif hasattr(self, 'homework_search') and self.homework_search.text().strip():
                message = 'По запросу ничего не найдено'
            elif self.hw_filter == 'all':
                message = 'Домашних заданий пока нет'
            else:
                message = 'На выбранный период заданий нет'
            empty = QLabel(message)
            set_ui_property(empty, 'muted', True)
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setMinimumHeight(180)
            self.hw_layout.addWidget(empty)
            self.hw_layout.addStretch(1)
            return

        self._append_homework_chunk(token)

    def _append_homework_chunk(self, token: int | None = None) -> None:
        if token is not None and token != self._homework_render_token:
            return
        items = self._homework_render_queue
        if not items or self._homework_render_index >= len(items):
            return
        start = self._homework_render_index
        end = min(start + 8, len(items))
        for homework in items[start:end]:
            due_date = homework.due_date or homework.lesson_date or ''
            if due_date != self._homework_render_last_due:
                pill = QFrame()
                pill.setObjectName('datePill')
                pl = QHBoxLayout(pill)
                pl.setContentsMargins(13, 6, 13, 6)
                date_text = QLabel(display_date(due_date) if due_date else 'Без срока')
                set_ui_property(date_text, 'eyebrow', True)
                count_text = QLabel('Задания')
                set_ui_property(count_text, 'muted', True)
                pl.addWidget(date_text)
                pl.addStretch(1)
                pl.addWidget(count_text)
                self.hw_layout.addWidget(pill)
                self._homework_render_last_due = due_date

            card = ClickableGlowFrame()
            card.setMinimumWidth(0)
            card.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
            box = QVBoxLayout(card)
            box.setContentsMargins(15, 11, 15, 12)
            box.setSpacing(6)
            head = QHBoxLayout()
            head.setContentsMargins(0, 0, 0, 0)
            head.setSpacing(10)
            subject = QLabel(homework.subject)
            set_ui_property(subject, 'uiRole', 'subjectTitle')
            subject.setMinimumWidth(0)
            subject.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            subject.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            due = QLabel(f'Сдать: {date_label(homework.due_date or homework.lesson_date)}')
            set_ui_property(due, 'muted', True)
            due.setMinimumWidth(112)
            due.setMaximumWidth(154)
            due.setWordWrap(True)
            due.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            due.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            due.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            head.addWidget(subject, 1)
            head.addWidget(due, 0)
            head.setStretch(0, 1)
            head.setStretch(1, 0)
            box.addLayout(head)
            description = QLabel(linked_text(homework.description or homework.title))
            description.setTextFormat(Qt.TextFormat.RichText)
            set_ui_property(description, 'soft', True)
            description.setMinimumWidth(0)
            description.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            description.setWordWrap(True)
            description.setOpenExternalLinks(True)
            description.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
            box.addWidget(description)
            if homework.issue_date:
                issue = QLabel(f'Выдано: {date_label(homework.issue_date)}')
                set_ui_property(issue, 'muted', True)
                set_ui_property(issue, 'uiRole', 'secondarySmall')
                issue.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
                box.addWidget(issue)
            if homework.attachments:
                attach_heading = QLabel('Прикреплённые файлы')
                set_ui_property(attach_heading, 'muted', True)
                set_ui_property(attach_heading, 'uiRole', 'secondarySmall')
                box.addWidget(attach_heading)
                for attachment in homework.attachments[:12]:
                    target_url = str(attachment.get('url') or '')
                    file_name = str(attachment.get('name') or 'Скачать файл')
                    if not target_url.startswith('https://'):
                        continue
                    action = MacHoverButton('↓  Скачать и открыть · ' + file_name)
                    set_ui_property(action, 'attachmentButton', True)
                    action.setMinimumWidth(0)
                    action.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                    action.setToolTip('Скачать файл с учётом авторизации дневника и открыть его. Если сервер вернёт страницу доступа, она откроется в дневнике.')
                    action.clicked.connect(
                        lambda checked=False, url=target_url, name=file_name: self.start_attachment_download(url, name)
                    )
                    box.addWidget(action)
            elif homework.materials:
                attach_heading = QLabel('Материалы')
                set_ui_property(attach_heading, 'muted', True)
                set_ui_property(attach_heading, 'uiRole', 'secondarySmall')
                box.addWidget(attach_heading)
                for file_name in homework.materials[:6]:
                    open_material = MacHoverButton('↗  Открыть в дневнике · ' + str(file_name))
                    set_ui_property(open_material, 'attachmentButton', True)
                    open_material.setMinimumWidth(0)
                    open_material.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                    open_material.setToolTip('Открыть материал в авторизованной среде дневника: прямая ссылка на файл не предоставлена')
                    open_material.clicked.connect(
                        lambda checked=False, name=str(file_name): self.start_open_material_in_session(name)
                    )
                    box.addWidget(open_material)
            open_button = MacHoverButton('Открыть задание  →')
            set_ui_property(open_button, 'secondary', True)
            open_button.clicked.connect(
                lambda checked=False, item=homework: self.show_homework_details(item)
            )
            box.addWidget(open_button, alignment=Qt.AlignmentFlag.AlignRight)
            card.clicked.connect(lambda item=homework: self.show_homework_details(item))
            self.hw_layout.addWidget(card)

        self._homework_render_index = end
        if end < len(items):
            QTimer.singleShot(1, lambda current_token=self._homework_render_token: self._append_homework_chunk(current_token))
        else:
            self.hw_layout.addStretch(1)

    def show_homework_details(self, homework: HomeworkRecord) -> None:
        dialog = StyledDialog('Домашнее задание', self, width=560)
        dialog.setWindowTitle('Домашнее задание')
        dialog.setMaximumHeight(720)
        dialog.resize(580, 640)
        details_scroll = QScrollArea()
        details_scroll.setFrameShape(QFrame.Shape.NoFrame)
        details_scroll.setWidgetResizable(True)
        details_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        details_content = QWidget()
        details_content.setMinimumWidth(0)
        details_content.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        details_layout = QVBoxLayout(details_content)
        details_layout.setContentsMargins(2, 2, 6, 8)
        details_layout.setSpacing(10)
        details_scroll.setWidget(details_content)
        dialog.body_layout.addWidget(details_scroll)

        subject = QLabel(homework.subject)
        set_ui_property(subject, 'uiRole', 'dialogTitle')
        details_layout.addWidget(subject)

        if homework.title and homework.title.casefold() != (homework.description or '').casefold():
            title = QLabel(homework.title)
            set_ui_property(title, 'uiRole', 'subjectTitle')
            title.setWordWrap(True)
            details_layout.addWidget(title)

        description = QLabel(linked_text(homework.description or homework.title or 'Описание не указано'))
        description.setTextFormat(Qt.TextFormat.RichText)
        description.setMinimumWidth(0)
        description.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        set_ui_property(description, 'soft', True)
        description.setWordWrap(True)
        description.setOpenExternalLinks(True)
        description.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        details_layout.addWidget(description)

        details = (
            ('Выдано', date_label(homework.issue_date) if homework.issue_date else '—'),
            ('Сдать', date_label(homework.due_date or homework.lesson_date)),
            ('Статус', homework.status or '—'),
        )
        for caption, value in details:
            separator = QFrame()
            separator.setObjectName('separator')
            details_layout.addWidget(separator)
            row = QHBoxLayout()
            name = QLabel(caption)
            set_ui_property(name, 'muted', True)
            name.setMinimumWidth(84)
            val = QLabel(value)
            val.setWordWrap(True)
            val.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            row.addWidget(name)
            row.addWidget(val, 1)
            details_layout.addLayout(row)

        valid_attachments = [
            item for item in homework.attachments
            if str(item.get('url') or '').startswith('https://')
        ]
        if valid_attachments:
            heading = QLabel('Прикреплённые файлы')
            set_ui_property(heading, 'muted', True)
            details_layout.addWidget(heading)
            for attachment in valid_attachments:
                target_url = str(attachment.get('url') or '')
                file_name = str(attachment.get('name') or 'Скачать файл')
                button = MacHoverButton('↓  Скачать и открыть · ' + file_name)
                set_ui_property(button, 'attachmentButton', True)
                button.setMinimumWidth(0)
                button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                button.setToolTip('Скачать в папку Загрузки\\SchoolMarks с учётом авторизации дневника и открыть локальный файл')
                button.clicked.connect(
                    lambda checked=False, url=target_url, name=file_name: self.start_attachment_download(url, name)
                )
                details_layout.addWidget(button)
        elif homework.materials:
            heading = QLabel('Материалы')
            set_ui_property(heading, 'muted', True)
            details_layout.addWidget(heading)
            for material in homework.materials:
                button = MacHoverButton('↗  Открыть в дневнике · ' + str(material))
                set_ui_property(button, 'attachmentButton', True)
                button.setMinimumWidth(0)
                button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                button.setToolTip('Открыть материал в авторизованной среде дневника: прямая ссылка на файл не предоставлена')
                button.clicked.connect(
                    lambda checked=False, name=str(material): self.start_open_material_in_session(name)
                )
                details_layout.addWidget(button)
            note = QLabel('Портал передал название материала, но не прямую ссылку на файл. Такой материал можно открыть в авторизованной среде дневника.')
            set_ui_property(note, 'muted', True)
            note.setWordWrap(True)
            details_layout.addWidget(note)

        dialog.exec()

    def start_open_material_in_session(self, filename: str) -> None:
        """Use an authenticated diary page when the API gives only a file name."""
        name = str(filename or '').strip()
        if not name:
            return
        self._set_status(f'Ищу «{name}» в дневнике…')

        def run() -> None:
            try:
                path = self.connector.download_material_by_name(name, timeout=40.0) if self.connector.connected else None
                if path is not None:
                    self.bridge.download_finished.emit(str(path), '')
                    return
                target_url = self.connector._last_opened_attachment_url if self.connector.connected else ''
                if target_url:
                    # If the browser opened a viewer tab but did not download,
                    # retry the actual response with the same URL-scoped cookies.
                    auth = self.connector.attachment_auth(target_url) or {'cookies': [], 'referer': ''}
                    try:
                        path = download_attachment(
                            target_url, name,
                            cookies=auth.get('cookies') or [],
                            referer=str(auth.get('referer') or ''),
                        )
                        self.connector.close_last_download_tab()
                        self.bridge.download_finished.emit(str(path), '')
                        return
                    except OpenInBrowser:
                        self.bridge.status.emit(
                            f'«{name}» — веб-просмотрщик открыт в отдельной вкладке; сервер не отдал файл для сохранения.'
                        )
                        return
                self.bridge.status.emit(
                    f'Не удалось найти прямую ссылку на «{name}». Дневник оставлен на прежней странице; '
                    'проверьте, что материал виден в открытом задании.'
                )
            except Exception as exc:
                self.bridge.status.emit(f'Не удалось скачать «{name}»: {exc}')

        threading.Thread(target=run, name='GradeTrackerOpenMaterial', daemon=True).start()

    def start_open_attachment_in_session(self, url: str, filename: str) -> None:
        """Compatibility entry point; all file attachments use the download pipeline."""
        self.start_attachment_download(url, filename)

    def start_attachment_download(self, url: str, filename: str) -> None:
        """Download the direct file URL with diary cookies, then open the local copy."""
        self._set_status(f'Скачиваю {filename}…')

        def run() -> None:
            # Keep the Fix 17 path: a real file URL goes straight to the HTTP
            # downloader. Do not send it to the browser's native viewer first.
            auth = {'cookies': [], 'referer': ''}
            try:
                parsed = urlsplit(url)
                query_keys = ','.join(key for key, _value in parse_qsl(parsed.query, keep_blank_values=True)) or 'none'
                extension = Path(filename).suffix.casefold() or 'none'
                self._append_event_log(
                    f'ATTACHMENT start: host={parsed.hostname or "?"}, extension={extension}, query_keys={query_keys}'
                )
                if self.connector.connected:
                    try:
                        auth = self.connector.attachment_auth(url) or auth
                    except Exception as auth_error:
                        self._append_event_log(f'ATTACHMENT cookie extraction failed: {type(auth_error).__name__}: {auth_error}', 'WARNING')
                        # Public links still work when browser cookie extraction
                        # is temporarily unavailable.
                        pass
                cookies = auth.get('cookies') or []
                referer_host = urlsplit(str(auth.get('referer') or '')).hostname or 'none'
                self._append_event_log(
                    f'ATTACHMENT auth: browser_connected={self.connector.connected}, matching_cookies={len(cookies)}, referer_host={referer_host}'
                )
                path = download_attachment(
                    url, filename,
                    cookies=auth.get('cookies') or [],
                    referer=str(auth.get('referer') or ''),
                )
                try:
                    byte_size = Path(path).stat().st_size
                except OSError:
                    byte_size = -1
                self._append_event_log(f'ATTACHMENT saved: path={Path(path).name}, bytes={byte_size}')
                self.bridge.download_finished.emit(str(path), '')
            except OpenInBrowser as exc:
                self._append_event_log(f'ATTACHMENT web response: {exc}', 'WARNING')
                # A web/access page is not a downloaded file. Open only this
                # fallback URL in a separate authenticated tab; never navigate
                # the active diary tab and never label it as a local download.
                self.bridge.download_finished.emit('OPEN_URL:' + exc.url, '')
            except Exception as exc:
                self._append_event_log(f'ATTACHMENT failure: {type(exc).__name__}: {exc}', 'ERROR')
                self.bridge.download_finished.emit('', str(exc))

        threading.Thread(target=run, name='GradeTrackerAttachmentDownload', daemon=True).start()

    def _attachment_download_finished(self, path: str, error: str) -> None:
        if path.startswith('OPEN_URL:'):
            target_url = path[len('OPEN_URL:'):]
            opened = False
            try:
                opened = self.connector.open_url_in_new_tab(target_url) if self.connector.connected else False
            except Exception:
                opened = False
            if not opened:
                opened = QDesktopServices.openUrl(QUrl(target_url))
            self._set_status(
                'Веб-материал открыт в отдельной вкладке. Оригинальная страница дневника не заменена.'
                if opened else 'Не удалось открыть веб-материал.'
            )
            return
        if error:
            self._set_status('Не удалось скачать вложение.')
            show_themed_message(self, 'warning', 'Загрузка файла', error)
            return
        opened = QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        if opened:
            self._set_status(f'Файл сохранён: {path}')
        else:
            self._set_status(f'Файл сохранён, но Windows не смогла открыть его: {path}')
            show_themed_message(self, 'information', 'Файл сохранён', f'Файл находится здесь:\n{path}')

    def refresh_stats_view(self) -> None:
        if not hasattr(self, 'stats_layout'):
            return
        metrics = calculate_metrics(self.records)
        self.stats_metric_labels['weighted'].setText(self.fmt_metric(metrics['weighted']))
        self.stats_metric_labels['mean_subject'].setText(self.fmt_metric(metrics['mean_subject']))
        self.stats_metric_labels['plain'].setText(self.fmt_metric(metrics['plain']))
        self.stats_metric_labels['count'].setText(str(metrics['count']))
        self._clear_layout(self.stats_layout)
        if not metrics['subjects']:
            empty = QLabel('Пока нет оценок для статистики')
            set_ui_property(empty, 'muted', True)
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setMinimumHeight(140)
            self.stats_layout.addWidget(empty)
            return
        for row in metrics['subjects']:
            card = ClickableGlowFrame()
            line = QHBoxLayout(card)
            line.setContentsMargins(15, 11, 15, 11)
            name_col = QVBoxLayout()
            name = QLabel(str(row['subject']))
            set_ui_property(name, 'uiRole', 'subjectTitle')
            sub = QLabel(f"{row['count']} оценок  ·  обычное среднее {self.fmt_metric(row['plain'])}")
            set_ui_property(sub, 'muted', True)
            name_col.addWidget(name)
            name_col.addWidget(sub)
            line.addLayout(name_col, 1)
            avg = QLabel(self.fmt_metric(row['weighted']))
            set_ui_property(avg, 'uiRole', 'dialogTitle')
            line.addWidget(avg)
            card.clicked.connect(lambda subject=row['subject']: self._open_subject(subject))
            self.stats_layout.addWidget(card)
        self.stats_layout.addStretch(1)

    def _open_subject(self, subject: str) -> None:
        self.subject_filter.setCurrentText(subject)
        self.navigate('grades')

    def set_hw_filter(self, key: str) -> None:
        if key not in {'all', 'today', 'tomorrow', 'week'}:
            return
        self.hw_filter = key
        if hasattr(self, 'hw_filter_bar'):
            self.hw_filter_bar.setVisible(True)
        self.refresh_homework_view()

    @staticmethod
    def fmt_metric(value: Any) -> str:
        if value is None:
            return '—'
        if float(value).is_integer():
            return str(int(value))
        return f'{float(value):.2f}'.replace('.', ',')

    def navigate(self, key: str) -> None:
        mapping = {'grades': 0, 'homework': 1, 'stats': 2, 'settings': 3, 'performance': 4}
        titles = {'grades': 'Оценки', 'homework': 'Домашнее задание', 'stats': 'Статистика', 'settings': 'Настройки', 'performance': 'Успеваемость'}
        if key not in mapping:
            return
        self.pages.setCurrentIndex(mapping[key])
        self.page_title.setText(titles[key])
        self._update_navigation(key)
        if key == 'homework':
            self.hw_filter = 'all'
            if hasattr(self, 'homework_search'):
                self.homework_search.blockSignals(True)
                self.homework_search.clear()
                self.homework_search.blockSignals(False)
            self.refresh_homework_view()
            if hasattr(self, 'hw_area'):
                self.hw_area.verticalScrollBar().setValue(0)
        self.nav_container.setVisible(key != 'performance')
        self.profile_button.setChecked(key == 'performance')
        self.settings_button.setChecked(key == 'settings')
        if key == 'performance':
            self.update_performance()
        self._queue_control_repair()

    def _animate_page(self, index: int) -> None:
        # Do not place a graphics effect over an entire QStackedWidget page:
        # child buttons have their own hover shadow effects and can be hidden
        # or repainted inconsistently when nested graphics effects are stacked.
        self._queue_control_repair()

    def _queue_control_repair(self) -> None:
        # One queued repair is enough. Multiple delayed show/hide callbacks
        # caused page controls to flash and then disappear after navigation.
        QTimer.singleShot(0, self._ensure_current_page_controls)

    def _ensure_current_page_controls(self) -> None:
        if not hasattr(self, 'pages'):
            return
        current = self.pages.currentWidget()
        if current is self.homework_page and hasattr(self, 'hw_filter_bar'):
            self.hw_filter_bar.setFixedHeight(52)
            self.hw_filter_bar.setVisible(True)
            for button in self.hw_buttons.values():
                button.setFixedHeight(40)
                button.setVisible(True)
        elif current is self.performance_page and self.performance_header is not None:
            self.performance_header.setVisible(True)
            if self.performance_back_button is not None:
                self.performance_back_button.setFixedSize(46, 44)
                self.performance_back_button.setVisible(True)

    def _update_navigation(self, key: str) -> None:
        for button, selected in zip(self.nav_buttons, ('grades', 'homework', 'stats')):
            button.setChecked(selected == key)

    @staticmethod
    def _redact_log_message(value: Any) -> str:
        message = str(value or '')
        # Signed portal URLs and session credentials must never be written to disk.
        def redact_url(match: re.Match[str]) -> str:
            raw = match.group(0).rstrip(').,;]')
            suffix = match.group(0)[len(raw):]
            try:
                parsed = urlsplit(raw)
                host = parsed.hostname or ''
                port = f':{parsed.port}' if parsed.port else ''
                safe = f'{parsed.scheme}://{host}{port}{parsed.path}'
                if parsed.query:
                    safe += '?[параметры скрыты]'
                return safe + suffix
            except Exception:
                return '[URL скрыт]'
        message = re.sub(r'https?://[^\s\"<>]+', redact_url, message, flags=re.IGNORECASE)
        message = re.sub(r'(?i)(cookie|set-cookie|authorization|proxy-authorization)\s*[:=]\s*[^\r\n]+', r'\1=[скрыто]', message)
        return message[:2000]

    def _load_event_log(self) -> None:
        try:
            if self.log_path.exists():
                lines = self.log_path.read_text(encoding='utf-8', errors='replace').splitlines()[-800:]
                self._event_log_entries = lines
        except OSError:
            self._event_log_entries = []

    def _append_event_log(self, message: Any, level: str = 'INFO') -> None:
        safe = self._redact_log_message(message)
        line = f"{datetime.now().astimezone().strftime('%Y-%m-%d %H:%M:%S')} [{level}] {safe}"
        with self._log_lock:
            self._event_log_entries.append(line)
            self._event_log_entries = self._event_log_entries[-800:]
            try:
                self.log_dir.mkdir(parents=True, exist_ok=True)
                if self.log_path.exists() and self.log_path.stat().st_size > 1_000_000:
                    backup = self.log_path.with_suffix('.log.1')
                    backup.unlink(missing_ok=True)
                    os.replace(self.log_path, backup)
                with self.log_path.open('a', encoding='utf-8') as stream:
                    stream.write(line + '\n')
            except OSError:
                pass
        if hasattr(self, 'bridge'):
            self.bridge.log_changed.emit()

    def _refresh_event_log_view(self) -> None:
        view = self._log_view
        if view is None:
            return
        with self._log_lock:
            content = '\n'.join(self._event_log_entries)
        view.setPlainText(content or 'Журнал пока пуст.')
        bar = view.verticalScrollBar()
        bar.setValue(bar.maximum())

    def open_log_folder(self) -> None:
        self.log_dir.mkdir(parents=True, exist_ok=True)
        if os.name == 'nt':
            os.startfile(str(self.log_dir))
        else:
            subprocess.Popen(['xdg-open', str(self.log_dir)])

    def open_event_log(self) -> None:
        dialog = StyledDialog('Журнал событий', self, width=700)
        dialog.resize(760, 470)
        dialog.setMaximumHeight(620)
        note = QLabel('Последние события приложения. Ссылки журналируются без параметров авторизации; cookies и токены не сохраняются.')
        note.setWordWrap(True)
        set_ui_property(note, 'muted', True)
        dialog.body_layout.addWidget(note)
        self._log_view = QPlainTextEdit()
        self._log_view.setReadOnly(True)
        self._log_view.setMaximumBlockCount(800)
        self._log_view.setMinimumHeight(270)
        dialog.body_layout.addWidget(self._log_view, 1)
        actions = QHBoxLayout()
        copy_button = MacHoverButton('Скопировать журнал')
        copy_button.clicked.connect(lambda: QApplication.clipboard().setText(self._log_view.toPlainText() if self._log_view else ''))
        folder_button = MacHoverButton('Открыть папку')
        self._bind_icon(folder_button, 'folder')
        folder_button.clicked.connect(self.open_log_folder)
        actions.addWidget(copy_button)
        actions.addWidget(folder_button)
        actions.addStretch(1)
        dialog.body_layout.addLayout(actions)
        self._log_dialog = dialog
        self._refresh_event_log_view()
        try:
            dialog.exec()
        finally:
            self._log_view = None
            self._log_dialog = None

    def _set_status(self, value: str) -> None:
        self.status.setText(value)
        self._append_event_log(value, 'ERROR' if any(word in value.casefold() for word in ('не удалось', 'ошибка', 'отклон')) else 'INFO')
        lowered = value.casefold()
        if any(word in lowered for word in ('не удалось', 'ошибка', 'проверьте вход', 'браузер не ответил')):
            self._last_completed_refresh_id = None
            self._last_completed_accept_grades = False
            if self._refresh_inflight:
                # Drop an incomplete in-memory snapshot on any connector error.
                # Never leave half of one account's refresh for the next attempt.
                self._refresh_inflight = False
                self._discard_homework_stage()
                self._refresh_completion_seen_at = None
                self._last_completed_refresh_id = None
                self._last_completed_accept_grades = False
                self._refresh_session_id = None
                self.connector.reset_refresh_all()
            self.connect_button.setVisible(True)
        if 'открыт. войдите' in lowered or 'браузер подключён' in lowered:
            self.connect_button.setVisible(False)

    def _capture_received(self, count: int) -> None:
        self.connect_button.setVisible(False)
        if count > 0:
            self._set_status(f'Получены данные дневника · оценок: {count}')
        else:
            # Homework/material API responses do not contain grade rows. Keep
            # them out of the misleading "0 grades" messages in the event log.
            self._append_event_log('Получены данные домашних заданий и вложений')
        QTimer.singleShot(500, self.poll_inbox)

    def connect_journal(self) -> None:
        self._set_status('Открываю дневник…')
        self.refresh_all()

    def refresh_all(self) -> None:
        if self._refresh_inflight:
            return
        self._refresh_inflight = True
        self._refresh_started_at = time.monotonic()
        self._refresh_snapshot_imported = False
        self._refresh_grade_count = 0
        self._refresh_homework_count = 0
        self._refresh_session_id = None
        self._last_completed_refresh_id = None
        self._last_completed_accept_grades = False
        self._refresh_completion_seen_at = None
        self._set_status('Обновляю оценки и домашнее задание…')
        self.connector.refresh_all()
        self._refresh_session_id = self.connector.refresh_session_id
        self._begin_homework_stage()
        QTimer.singleShot(90000, self._check_refresh_timeout)

    def _check_refresh_timeout(self) -> None:
        if self._refresh_inflight and time.monotonic() - self._refresh_started_at >= 90:
            self._refresh_inflight = False
            # A timed-out browser session is not a completed snapshot. Ignore any
            # late responses instead of letting them update the next profile.
            self._last_completed_refresh_id = None
            self._last_completed_accept_grades = False
            self._refresh_session_id = None
            self._refresh_completion_seen_at = None
            self._discard_homework_stage()
            self.connector.reset_refresh_all()
            self.connect_button.setVisible(True)
            self._set_status('Не удалось получить оценки и домашнее задание за отведённое время. Проверьте авторизацию и повторите попытку.')

    def force_connect(self) -> None:
        if self._refresh_inflight:
            return
        self._refresh_inflight = True
        self._refresh_started_at = time.monotonic()
        self._refresh_snapshot_imported = False
        self._refresh_grade_count = 0
        self._refresh_homework_count = 0
        self._refresh_session_id = None
        self._last_completed_refresh_id = None
        self._last_completed_accept_grades = False
        self._refresh_completion_seen_at = None
        self.connect_button.setVisible(True)
        self._set_status('Переподключаю дневник и обновляю оценки с домашними заданиями…')
        self.connector.reconnect_all()
        self._refresh_session_id = self.connector.refresh_session_id
        self._begin_homework_stage()
        QTimer.singleShot(90000, self._check_refresh_timeout)

    def _begin_homework_stage(self) -> None:
        self._discard_homework_stage()
        session_key = self._refresh_session_id or uuid.uuid4().hex
        stage_dir = self.data_dir / 'RefreshStaging' / session_key
        stage_dir.mkdir(parents=True, exist_ok=True)
        self._refresh_homework_stage_dir = stage_dir
        # Import each captured page into an empty staging DB. At completion its
        # complete contents replace the active local DB in one transaction.
        self._refresh_grade_stage = GradeDatabase(stage_dir / 'grades.sqlite3')
        self._refresh_homework_stage = HomeworkDatabase(stage_dir / 'homework.sqlite3')

    def _discard_homework_stage(self) -> None:
        grade_stage = self._refresh_grade_stage
        homework_stage = self._refresh_homework_stage
        stage_dir = self._refresh_homework_stage_dir
        self._refresh_grade_stage = None
        self._refresh_homework_stage = None
        self._refresh_homework_stage_dir = None
        for stage in (grade_stage, homework_stage):
            if stage is not None:
                try:
                    stage.close()
                except Exception:
                    pass
        if stage_dir is not None:
            shutil.rmtree(stage_dir, ignore_errors=True)

    def _commit_grade_stage(self) -> list[GradeRecord]:
        stage = self._refresh_grade_stage
        if stage is None:
            raise RuntimeError('Не создан временный набор оценок.')
        records = stage.get_records()
        if not records:
            raise ValueError('Дневник не передал ни одной корректной оценки. Предыдущий набор сохранён.')
        expected = len(records)
        written = self.db.replace_records(records)
        if written != expected:
            raise RuntimeError(f'В основную базу записано {written} из {expected} оценок.')
        stored = self.db.get_records()
        if len(stored) != expected:
            raise RuntimeError(f'Проверка базы не пройдена: ожидалось {expected}, сохранено {len(stored)}.')
        return stored

    def _commit_homework_stage(self) -> int:
        stage = self._refresh_homework_stage
        if stage is None:
            raise RuntimeError('Не создан временный набор домашних заданий.')
        records = stage.get_records()
        count = self.hwdb.replace_records(records)
        return count

    def poll_inbox(self) -> None:
        inbox = self.data_dir / 'Inbox'
        if not inbox.exists():
            return

        changed = False
        added = 0
        hw_added = 0
        completion_seen = False
        rejected_empty_snapshot = False

        for path in sorted(inbox.glob('*.json'), key=lambda item: item.name):
            try:
                try:
                    file_age = time.time() - path.stat().st_mtime
                except OSError:
                    continue
                if file_age < 0.8:
                    continue
                try:
                    capture = json.loads(path.read_text(encoding='utf-8-sig'))
                except (OSError, json.JSONDecodeError):
                    path.unlink(missing_ok=True)
                    changed = True
                    continue
                if not isinstance(capture, dict):
                    path.unlink(missing_ok=True)
                    changed = True
                    continue

                capture_session_id = str(capture.get('refresh_session_id') or '')
                refresh_session = self._refresh_inflight
                if refresh_session:
                    if not self._refresh_session_id or capture_session_id != self._refresh_session_id:
                        # Only files from this refresh can join its replacement snapshot.
                        path.unlink(missing_ok=True)
                        changed = True
                        continue
                elif capture_session_id:
                    # Late homework/material responses may enrich the completed
                    # homework snapshot, but never append grades after replacement.
                    if capture_session_id != self._last_completed_refresh_id:
                        path.unlink(missing_ok=True)
                        changed = True
                        continue

                data_rows = capture.get('data') if isinstance(capture.get('data'), list) else []
                homework_rows = capture.get('homework_data') if isinstance(capture.get('homework_data'), list) else []
                if not refresh_session and capture_session_id:
                    data_rows = []

                target_hwdb = self._refresh_homework_stage if refresh_session else self.hwdb
                if homework_rows and target_hwdb is not None:
                    try:
                        hw_added += int(target_hwdb.import_capture(path) or 0)
                    except (ValueError, TypeError, OSError) as exc:
                        self._set_status(f'Не удалось обработать домашнее задание: {exc}')

                if data_rows:
                    if refresh_session:
                        grade_stage = self._refresh_grade_stage
                        if grade_stage is None:
                            self._set_status('Временная база оценок не создана. Обновление отменено.')
                            self._discard_homework_stage()
                            self._refresh_inflight = False
                            self._refresh_session_id = None
                            self.connector.reset_refresh_all()
                            return
                        try:
                            # Staging DB starts empty and accumulates every page;
                            # the active database is replaced only at completion.
                            result = grade_stage.import_file(path, replace=False)
                            added += int(result.get('added', 0)) + int(result.get('updated', 0))
                        except (ValueError, OSError) as exc:
                            self._set_status(f'Оценки не импортированы: {exc}')
                    else:
                        try:
                            result = self.db.import_file(path, replace=False)
                            added += int(result.get('added', 0)) + int(result.get('updated', 0))
                        except ValueError as exc:
                            self._set_status(f'Оценки не импортированы: {exc}')
                elif capture.get('replace_grades'):
                    rejected_empty_snapshot = True

                if capture.get('refresh_complete'):
                    completion_seen = True
                path.unlink(missing_ok=True)
                changed = True
            except OSError:
                continue

        if completion_seen and self._refresh_inflight:
            self._refresh_completion_seen_at = time.monotonic()
        elif changed and self._refresh_completion_seen_at is not None:
            # Keep collecting pages and late material joins for the same cycle.
            self._refresh_completion_seen_at = time.monotonic()

        if self._refresh_inflight and self._refresh_completion_seen_at is not None:
            try:
                fresh_pending = any(
                    time.time() - pending.stat().st_mtime < 0.8
                    for pending in inbox.glob('*.json')
                    if pending.exists()
                )
            except OSError:
                fresh_pending = False
            if fresh_pending or time.monotonic() - self._refresh_completion_seen_at < 1.5:
                return
            completion_seen = True

        if not changed and not completion_seen:
            return

        if completion_seen and self._refresh_inflight:
            try:
                stored_records = self._commit_grade_stage()
                self._refresh_snapshot_imported = bool(stored_records)
                self._refresh_grade_count = len(stored_records)
                if not self._refresh_snapshot_imported:
                    raise RuntimeError('После записи в базе не обнаружено оценок.')
                # Both stage databases replace, never append to, the active set.
                self._refresh_homework_count = self._commit_homework_stage()
                self._discard_homework_stage()
            except (OSError, ValueError, RuntimeError) as exc:
                self._refresh_snapshot_imported = False
                self._discard_homework_stage()
                self._set_status(f'Обновление не завершено: {exc}. Предыдущий набор ДЗ сохранён, повторите обновление.')

            if self._refresh_snapshot_imported:
                if hasattr(self, 'search'):
                    self.search.blockSignals(True)
                    self.search.clear()
                    self.search.blockSignals(False)
                if hasattr(self, 'subject_filter'):
                    self.subject_filter.blockSignals(True)
                    self.subject_filter.setCurrentIndex(0)
                    self.subject_filter.blockSignals(False)
                if hasattr(self, 'period_filter'):
                    self.period_filter.blockSignals(True)
                    self.period_filter.setCurrentIndex(0)
                    self.period_filter.blockSignals(False)

            self._refresh_inflight = False
            self._last_completed_refresh_id = self._refresh_session_id
            self._last_completed_accept_grades = bool(self._refresh_snapshot_imported)
            self._refresh_session_id = None
            self._refresh_completion_seen_at = None
            self.connector.reset_refresh_all()
            self._load_data()
            if self._refresh_snapshot_imported and self.records:
                self._set_status(
                    f'Оценки и домашние задания полностью перезаписаны · оценок: {len(self.records)}, '
                    f'заданий: {len(self.homeworks)}'
                )
                self.connect_button.setVisible(False)
            else:
                self._set_status(
                    'Не удалось сохранить полный набор оценок. Предыдущий набор оценок оставлен без изменений.'
                )
                self.connect_button.setVisible(True)
            return

        if changed:
            self._load_data()
        if added or hw_added:
            self._set_status(f'Получены данные дневника · оценок: {added}, домашних заданий: {hw_added}')
        elif rejected_empty_snapshot:
            self._set_status('Пустой ответ дневника пропущен. Прежние оценки сохранены.')

    def _sync_interval_minimum(self, unit: str) -> None:
        self.auto_value.setMinimum(15 if unit == 'сек' else 1)

    def configure_auto_refresh(self, enabled: bool) -> None:
        self.settings['auto_refresh'] = bool(enabled)
        save_settings(self.data_dir, self.settings)
        if enabled:
            self.auto_timer.start(interval_ms(self.settings))
        else:
            self.auto_timer.stop()

    def save_refresh_interval(self, *_args) -> None:
        self.settings['refresh_value'] = int(self.auto_value.value())
        self.settings['refresh_unit'] = self.auto_unit.currentText()
        save_settings(self.data_dir, self.settings)
        if self.settings.get('auto_refresh'):
            self.auto_timer.start(interval_ms(self.settings))

    def _set_theme(self, dark: bool) -> None:
        global THEME_DARK
        THEME_DARK = bool(dark)
        self.settings['theme'] = 'dark' if THEME_DARK else 'light'
        save_settings(self.data_dir, self.settings)
        apply_theme(self.qt_app, THEME_DARK, self)
        self._refresh_icons()
        # PerformanceChart caches its palette in set_series(); refresh the
        # series immediately so line, labels, points and glow all follow theme.
        for chart in self.findChildren(PerformanceChart):
            chart.apply_theme(THEME_DARK)
            chart.repaint()
        if hasattr(self, 'performance_chart'):
            self.update_performance()
            self.performance_chart.repaint()
        self._queue_control_repair()
        for widget in self.findChildren(GlowFrame):
            widget.update()

    def toggle_theme(self) -> None:
        self._set_theme(not THEME_DARK)

    def change_theme(self, _index: int | None = None) -> None:
        """Compatibility entry point for older settings actions."""
        if _index is None:
            self.toggle_theme()
        else:
            self._set_theme(str(_index).casefold() in {'dark', '0', 'true'})

    def change_persist(self, enabled: bool) -> None:
        self.settings['persist_session'] = bool(enabled)
        save_settings(self.data_dir, self.settings)
        self.connector.set_persist_session(enabled)

    def import_files(self) -> None:
        dialog = StyledFileDialog('Импорт журнала', self)
        picker = dialog.file_dialog
        picker.setFileMode(QFileDialog.FileMode.ExistingFiles)
        picker.setAcceptMode(QFileDialog.AcceptMode.AcceptOpen)
        picker.setNameFilters(['JSON и HAR (*.json *.har)', 'Все файлы (*)'])
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        files = picker.selectedFiles()
        if not files:
            return
        added = 0
        homework = 0
        errors = []
        for path in files:
            try:
                homework += self.hwdb.import_capture(path)
                try:
                    result = self.db.import_file(path)
                    added += int(result.get('added', 0)) + int(result.get('updated', 0))
                except ValueError:
                    pass
            except Exception as exc:
                errors.append(f'{Path(path).name}: {exc}')
        self._load_data()
        self._set_status(f'Импорт завершён · оценок {added}, заданий {homework}')
        if errors:
            show_themed_message(self, 'warning', 'Импорт', '\n'.join(errors[:6]))

    def export_csv(self) -> None:
        dialog = StyledFileDialog('Экспорт оценок', self)
        picker = dialog.file_dialog
        picker.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        picker.setFileMode(QFileDialog.FileMode.AnyFile)
        picker.setNameFilter('CSV (*.csv)')
        picker.setDefaultSuffix('csv')
        picker.selectFile('Оценки.csv')
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        selected = picker.selectedFiles()
        if not selected:
            return
        path = selected[0]
        with open(path, 'w', newline='', encoding='utf-8-sig') as file:
            writer = csv.writer(file, delimiter=';')
            writer.writerow(['Дата', 'Предмет', 'Тема', 'Оценка', 'Вес', 'Вид работы'])
            for record in self.records:
                writer.writerow([record.date, record.subject, record.topic, format_grade(record), record.weight, record.work_kind or record.work_type])
        self._set_status('Экспорт завершён')

    def open_data_folder(self) -> None:
        if os.name == 'nt':
            os.startfile(str(self.data_dir))
        else:
            subprocess.Popen(['xdg-open', str(self.data_dir)])

    def _ask_pin(self, title: str, subtitle: str) -> str | None:
        dialog = PinDialog(title, subtitle, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            return dialog.value()
        return None

    def set_pin(self) -> None:
        if self.settings.get('pin_hash'):
            current = self._ask_pin('Текущий PIN', 'Введите действующий код для изменения защиты.')
            if current is None or not check_pin(current, self.settings):
                show_themed_message(self, 'warning', 'PIN', 'Неверный PIN.')
                return
        first = self._ask_pin('Новый PIN', 'Введите от 4 до 12 цифр.')
        if first is None:
            return
        second = self._ask_pin('Подтверждение PIN', 'Повторите новый код.')
        if second is None or first != second:
            show_themed_message(self, 'warning', 'PIN', 'PIN-коды не совпадают.')
            return
        try:
            salt, digest = make_pin(first)
        except ValueError as exc:
            show_themed_message(self, 'warning', 'PIN', str(exc))
            return
        self.settings.update({'pin_salt': salt, 'pin_hash': digest, 'pin_iterations': PIN_ITERATIONS})
        save_settings(self.data_dir, self.settings)
        self.remove_pin_button.setEnabled(True)
        show_themed_message(self, 'information', 'PIN', 'PIN установлен.')

    def remove_pin(self) -> None:
        if not self.settings.get('pin_hash'):
            self.remove_pin_button.setEnabled(False)
            return
        current = self._ask_pin('Отключение PIN', 'Введите действующий PIN. Оценки, задания и сессия останутся на месте.')
        if current is None:
            return
        if not check_pin(current, self.settings):
            show_themed_message(self, 'warning', 'PIN', 'Неверный PIN.')
            return
        answer = show_themed_message(self, 'question', 'Отключить PIN', 'Защита PIN будет снята. Все данные останутся сохранены. Продолжить?')
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.settings.update({'pin_salt': '', 'pin_hash': '', 'pin_iterations': PIN_ITERATIONS})
        save_settings(self.data_dir, self.settings)
        self.remove_pin_button.setEnabled(False)
        show_themed_message(self, 'information', 'PIN', 'PIN отключён. Локальные данные сохранены.')

    def show_info(self) -> None:
        dialog = StyledDialog('О программе', self, width=560)
        dialog.setWindowTitle('О программе')

        intro = QLabel('Неофициальная некоммерческая версия для локального использования.')
        intro.setWordWrap(True)
        dialog.body_layout.addWidget(intro)

        paths = (
            ('Оценки', self.data_dir / 'grades.sqlite3'),
            ('Домашние задания', self.data_dir / 'homework.sqlite3'),
            ('Профиль браузера', self.data_dir / 'BrowserProfiles'),
            ('Настройки', self.data_dir / 'settings.json'),
        )
        for caption, path in paths:
            row = QVBoxLayout()
            row.setSpacing(3)
            label = QLabel(caption)
            set_ui_property(label, 'muted', True)
            value = QLabel(str(path))
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            row.addWidget(label)
            row.addWidget(value)
            dialog.body_layout.addLayout(row)

        separator = QFrame()
        separator.setObjectName('separator')
        dialog.body_layout.addWidget(separator)
        security = QLabel('PIN ограничивает доступ к интерфейсу, но не шифрует файлы баз данных.')
        security.setWordWrap(True)
        set_ui_property(security, 'muted', True)
        dialog.body_layout.addWidget(security)
        dialog.exec()

    def _toggle_maximize(self) -> None:
        if self.isMaximized():
            self.showNormal()
            set_ui_property(self.root, 'maximized', False)
        else:
            self.showMaximized()
            set_ui_property(self.root, 'maximized', True)
        self.root.style().unpolish(self.root)
        self.root.style().polish(self.root)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() < 45 and not self.isMaximized():
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton and not self.isMaximized():
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self._drag_offset = None

    def _show_menu(self) -> None:
        menu = QMenu(self)
        menu.addAction(make_icon('settings', THEME_DARK), 'Настройки', lambda: self.navigate('settings'))
        menu.addSeparator()
        menu.addAction(make_icon('info', THEME_DARK), 'О программе', self.show_info)
        menu.exec(self.more_button.mapToGlobal(self.more_button.rect().bottomLeft()))

    def quit_app(self) -> None:
        self._discard_homework_stage()
        self.connector.close()
        self.db.close()
        self.hwdb.close()
        self.qt_app.quit()

    def closeEvent(self, event) -> None:
        self.quit_app()
        event.accept()


def startup_pin_ok(app: QApplication, settings: dict[str, Any], directory: Path) -> bool:
    if not settings.get('pin_hash'):
        return True
    attempts = 0
    while attempts < 5:
        dialog = PinDialog('Введите PIN', 'Для входа в журнал оценок.', allow_full_reset=True)
        result = dialog.exec()
        if dialog.reset_requested:
            answer = show_themed_message(
                None, 'question', 'Полный сброс данных',
                'Будут безвозвратно удалены оценки, домашние задания, настройки и сохранённая сессия. После сброса программа откроется без PIN. Продолжить?'
            )
            if answer == QMessageBox.StandardButton.Yes:
                shutil.rmtree(directory, ignore_errors=True)
                directory.mkdir(parents=True, exist_ok=True)
                return True
            continue
        if result != QDialog.DialogCode.Accepted:
            return False
        if check_pin(dialog.value(), settings):
            return True
        attempts += 1
        show_themed_message(None, 'warning', 'Разблокировка', f'Неверный PIN. Осталось попыток: {5 - attempts}.')
    show_themed_message(None, 'critical', 'Разблокировка', 'Слишком много неверных попыток.')
    return False


def main() -> None:
    global THEME_DARK
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)
    app.setStyle('Fusion')
    cursor_policy = InteractiveCursorPolicy(app)
    app.installEventFilter(cursor_policy)
    for widget in app.allWidgets():
        if isinstance(widget, (QAbstractButton, QComboBox, QSpinBox)):
            widget.setCursor(Qt.CursorShape.PointingHandCursor if widget.isEnabled() else Qt.CursorShape.ArrowCursor)
    directory = data_directory()
    settings = load_settings(directory)
    THEME_DARK = settings.get('theme') != 'light'
    apply_theme(app, THEME_DARK)
    if not startup_pin_ok(app, settings, directory):
        return
    window = GradeWindow(app)
    window.show()
    sys.exit(app.exec())


if __name__ == '__main__':
    main()