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