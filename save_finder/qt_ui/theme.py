"""Dark theme stylesheet and inline SVG icons for the PySide6 UI."""
from __future__ import annotations

import os

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer

_CHECK_SVG_URL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "check.svg").replace("\\", "/")

_SVGS: dict[str, str] = {
    "app_logo": """
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48">
      <rect x="4" y="13" width="32" height="20" rx="10" fill="#d8dde6"/>
      <rect x="11" y="21" width="8" height="3" rx="1.2" fill="#1e222a"/>
      <rect x="13.5" y="18.5" width="3" height="8" rx="1.2" fill="#1e222a"/>
      <circle cx="27.5" cy="20.5" r="2" fill="#1e222a"/>
      <circle cx="31" cy="24" r="2" fill="#1e222a"/>
      <path d="M27 36h13a6 6 0 0 0 1-11.9A8 8 0 0 0 25.5 23 5.5 5.5 0 0 0 27 36z" fill="#2d7ff9"/>
    </svg>
    """,
    "settings": """
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#c8cdd6" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <circle cx="12" cy="12" r="3"/>
      <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/>
    </svg>
    """,
    "folder": """
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#c8cdd6" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/>
    </svg>
    """,
    "scan": """
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#ffffff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <circle cx="12" cy="12" r="9"/>
      <circle cx="12" cy="12" r="4"/>
      <line x1="12" y1="12" x2="18.5" y2="5.5"/>
    </svg>
    """,
    "terminal": """
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#c8cdd6" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <rect x="3" y="4" width="18" height="16" rx="2"/>
      <polyline points="7 15 10 12 7 9"/>
      <line x1="12" y1="15" x2="17" y2="15"/>
    </svg>
    """,
    "trash": """
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#c8cdd6" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <polyline points="3 6 5 6 21 6"/>
      <path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/>
      <path d="M10 11v6"/>
      <path d="M14 11v6"/>
      <path d="M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2"/>
    </svg>
    """,
    "eye": """
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#c8cdd6" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <path d="M1 12s4-7 11-7 11 7 11 7-4 7-11 7-11-7-11-7z"/>
      <circle cx="12" cy="12" r="3"/>
    </svg>
    """,
    "plus": """
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#c8cdd6" stroke-width="2.2" stroke-linecap="round">
      <line x1="12" y1="5" x2="12" y2="19"/>
      <line x1="5" y1="12" x2="19" y2="12"/>
    </svg>
    """,
    "refresh": """
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#c8cdd6" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <polyline points="23 4 23 10 17 10"/>
      <path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/>
    </svg>
    """,
    "copy": """
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#c8cdd6" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <rect x="9" y="9" width="13" height="13" rx="2"/>
      <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>
    </svg>
    """,
    "backup": """
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#c8cdd6" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/>
      <polyline points="17 21 17 13 7 13 7 21"/>
      <polyline points="7 3 7 8 15 8"/>
    </svg>
    """,
    "restore": """
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#c8cdd6" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <polyline points="1 4 1 10 7 10"/>
      <path d="M3.51 15a9 9 0 1 0 2.13-9.36L1 10"/>
    </svg>
    """,
    "download": """
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#c8cdd6" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>
      <polyline points="7 10 12 15 17 10"/>
      <line x1="12" y1="15" x2="12" y2="3"/>
    </svg>
    """,
    "search": """
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#7c8494" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <circle cx="11" cy="11" r="8"/>
      <line x1="21" y1="21" x2="16.65" y2="16.65"/>
    </svg>
    """,
    "gamepad": """
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="#d0d5df">
      <path d="M6 6h12a5 5 0 0 1 4.9 6l-1 5A3 3 0 0 1 19 19.5a2.5 2.5 0 0 1-2-.9L15.2 16H8.8L7 18.6a2.5 2.5 0 0 1-2 .9A3 3 0 0 1 2.1 17l-1-5A5 5 0 0 1 6 6zm1 4v2H5v2h2v2h2v-2h2v-2H9v-2H7zm9.5 1a1.25 1.25 0 1 0 0 2.5 1.25 1.25 0 0 0 0-2.5zm2.5 2a1.25 1.25 0 1 0 0 2.5 1.25 1.25 0 0 0 0-2.5z"/>
    </svg>
    """,
    "save_badge": """
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 34 20">
      <rect x="0.5" y="0.5" width="33" height="19" rx="4" fill="#252934" stroke="#394050" stroke-width="1"/>
      <path d="M12.5 14h9a3 3 0 0 0 .5-5.95A4.2 4.2 0 0 0 14 7.3 3.2 3.2 0 0 0 12.5 14z" fill="#5e9eff"/>
    </svg>
    """,
    "play": """
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="#4ade80" stroke="#4ade80" stroke-width="1.5" stroke-linejoin="round">
      <polygon points="6 4 20 12 6 20 6 4"/>
    </svg>
    """,
    "steam": """
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#c8cdd6" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
      <circle cx="12" cy="12" r="9.5"/>
      <circle cx="15" cy="9.5" r="2.7"/>
      <circle cx="8.8" cy="15.2" r="1.8"/>
      <line x1="10.2" y1="14.1" x2="13.2" y2="11.4"/>
      <line x1="3.1" y1="12.6" x2="7.2" y2="14.4"/>
    </svg>
    """,
    "pin": """
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#c8cdd6" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <path d="M12 17v5"/>
      <path d="M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V17h14v-1.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V6h1a2 2 0 0 0 0-4H8a2 2 0 0 0 0 4h1v4.76z"/>
    </svg>
    """,
    "pin_active": """
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="#fbbf24" stroke="#fbbf24" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
      <path d="M12 17v5"/>
      <path d="M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V17h14v-1.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V6h1a2 2 0 0 0 0-4H8a2 2 0 0 0 0 4h1v4.76z"/>
    </svg>
    """,
    "edit": """
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#c8cdd6" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/>
      <path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/>
    </svg>
    """,
    "news": """
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#c8cdd6" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <path d="M4 22h16a2 2 0 0 0 2-2V4a2 2 0 0 0-2-2H8a2 2 0 0 0-2 2v16a2 2 0 0 1-2 2zm0 0a2 2 0 0 1-2-2v-9c0-1.1.9-2 2-2h2"/>
      <line x1="10" y1="6" x2="18" y2="6"/>
      <line x1="10" y1="10" x2="18" y2="10"/>
      <line x1="10" y1="14" x2="14" y2="14"/>
    </svg>
    """,
}


def render_svg_pixmap(name: str, size: int = 18, width: int | None = None, height: int | None = None) -> QPixmap:
    svg_str = _SVGS.get(name, "")
    w = width or size
    h = height or size
    pixmap = QPixmap(w, h)
    pixmap.fill(Qt.transparent)
    if not svg_str:
        return pixmap
    renderer = QSvgRenderer(QByteArray(svg_str.encode("utf-8")))
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    renderer.render(painter)
    painter.end()
    return pixmap


def svg_icon(name: str, size: int = 16, width: int | None = None, height: int | None = None) -> QIcon:
    return QIcon(render_svg_pixmap(name, size=size, width=width, height=height))


def make_rounded_thumbnail_icon(image_path: str, width: int = 34, height: int = 20, radius: int = 4) -> QIcon | None:
    """Load a local game thumbnail image and crop/round it into a crisp QIcon."""
    src = QPixmap(image_path)
    if src.isNull():
        return None
    scaled = src.scaled(width, height, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    x = max(0, (scaled.width() - width) // 2)
    y = max(0, (scaled.height() - height) // 2)
    cropped = scaled.copy(x, y, width, height)

    out = QPixmap(width, height)
    out.fill(Qt.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.Antialiasing, True)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, width, height), radius, radius)
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, cropped)
    painter.end()
    return QIcon(out)


def apply_status_badge(base_icon: QIcon, width: int, height: int, badge_color: str | None) -> QIcon:
    """Paint a crisp status dot in the top-right corner of a profile thumbnail."""
    if not badge_color:
        return base_icon
    pm = base_icon.pixmap(width, height)
    if pm.isNull():
        return base_icon
    out = QPixmap(width, height)
    out.fill(Qt.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.drawPixmap(0, 0, pm)

    d = max(7, min(13, int(height * 0.2)))
    margin = 3 if height >= 40 else 1
    cx = width - d - margin
    cy = margin
    painter.setBrush(QColor(badge_color))
    painter.setPen(QPen(QColor("#181a1f"), 1.6))
    painter.drawEllipse(cx, cy, d, d)
    painter.end()
    return QIcon(out)


DARK_QSS = """
QMainWindow, QDialog {
    background-color: #181a1f;
    color: #e4e7ec;
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: 13px;
}

QWidget {
    color: #e4e7ec;
    font-family: "Segoe UI", "Inter", sans-serif;
}

QMenuBar {
    background-color: #14161a;
    color: #c5cbd6;
    border-bottom: 1px solid #262932;
    padding: 2px 6px;
}
QMenuBar::item {
    background: transparent;
    padding: 4px 10px;
    border-radius: 4px;
}
QMenuBar::item:selected {
    background: #282c35;
    color: #ffffff;
}
QMenu {
    background-color: #21242b;
    border: 1px solid #323642;
    border-radius: 6px;
    padding: 4px;
}
QMenu::item {
    padding: 6px 24px 6px 12px;
    border-radius: 4px;
}
QMenu::item:selected {
    background-color: #2d7ff9;
    color: #ffffff;
}
QMenu::separator {
    height: 1px;
    background: #303440;
    margin: 4px 8px;
}

QFrame#Card {
    background-color: #20232a;
    border: 1px solid #2f333e;
    border-radius: 8px;
}

QFrame#SubCard {
    background-color: #17191e;
    border: 1px solid #2b2f39;
    border-radius: 6px;
}

QLabel#TitleLabel {
    font-size: 21px;
    font-weight: 700;
    color: #f3f5f8;
}

QLabel#SubtitleLabel {
    font-size: 12px;
    color: #8f96a3;
}

QLabel#SectionTitle {
    font-size: 13px;
    font-weight: 600;
    color: #e6e9ef;
}

QLabel#MutedLabel {
    color: #8b92a0;
    font-size: 12px;
}

QLineEdit, QSpinBox, QComboBox {
    background-color: #14161a;
    color: #e6e9ef;
    border: 1px solid #2f343f;
    border-radius: 6px;
    padding: 6px 10px;
    selection-background-color: #2d7ff9;
}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {
    border: 1px solid #3584f4;
}
QComboBox::drop-down {
    border: none;
    width: 24px;
}
QComboBox QAbstractItemView {
    background-color: #21242b;
    border: 1px solid #343844;
    selection-background-color: #2d7ff9;
}

QPushButton {
    background-color: #2c3039;
    color: #e4e7ec;
    border: 1px solid #3b404d;
    border-radius: 6px;
    padding: 6px 12px;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #363b46;
    border-color: #4a5060;
}
QPushButton:pressed {
    background-color: #242830;
}
QPushButton:disabled {
    background-color: #23262d;
    color: #6b7280;
    border-color: #2c3039;
}

QPushButton#PrimaryBtn {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #2f80ed, stop:1 #1e63c4);
    color: #ffffff;
    border: 1px solid #3b8af7;
    font-weight: 600;
    font-size: 14px;
    padding: 9px 16px;
}
QPushButton#PrimaryBtn:hover {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #3b8af7, stop:1 #2470d8);
}
QPushButton#PrimaryBtn:pressed {
    background-color: #1b58b0;
}
QPushButton#PrimaryBtn:disabled {
    background-color: #28364a;
    border-color: #33455e;
    color: #8b9bb4;
}

QPushButton#DangerBtn:hover {
    background-color: #7f1d1d;
    border-color: #b91c1c;
    color: #ffffff;
}

QPushButton#SmallBtn {
    padding: 4px 9px;
    font-size: 12px;
}

QPushButton#SmallDangerBtn {
    padding: 4px 9px;
    font-size: 12px;
}
QPushButton#SmallDangerBtn:hover {
    background-color: #7f1d1d;
    border-color: #b91c1c;
    color: #ffffff;
}

QCheckBox {
    spacing: 7px;
    color: #d6dbe4;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid #444a58;
    background-color: #14161a;
}
QCheckBox::indicator:hover {
    border-color: #5b6375;
}
QCheckBox::indicator:checked {
    background-color: #2d7ff9;
    border-color: #2d7ff9;
    image: url("__CHECK_SVG_URL__");
}

QPlainTextEdit#ConsoleBox {
    background-color: #121418;
    color: #d0d5df;
    border: 1px solid #2b2f39;
    border-radius: 6px;
    font-family: "Consolas", "Cascadia Mono", monospace;
    font-size: 12px;
    padding: 6px;
}

QListWidget {
    background-color: #14161a;
    border: 1px solid #2b2f39;
    border-radius: 6px;
    padding: 4px;
    outline: none;
}
QListWidget::item {
    padding: 4px 8px;
    border-radius: 5px;
    color: #dde1e9;
}
QListWidget::item:hover {
    background-color: #232730;
}
QListWidget::item:selected {
    background-color: #253652;
    border: 1px solid #3669b8;
    color: #ffffff;
}

QScrollArea {
    background: transparent;
    border: none;
}
QScrollArea > QWidget > QWidget {
    background: transparent;
}

QScrollBar:vertical {
    background: #14161a;
    border: none;
    width: 8px;
    margin: 2px 0;
}
QScrollBar::handle:vertical {
    background: #4b5162;
    min-height: 28px;
    border-radius: 4px;
}
QScrollBar::handle:vertical:hover {
    background: #61697d;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
    border: none;
    background: none;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: none;
}
QScrollBar:horizontal {
    background: #14161a;
    border: none;
    height: 8px;
    margin: 0 2px;
}
QScrollBar::handle:horizontal {
    background: #4b5162;
    min-width: 28px;
    border-radius: 4px;
}
QScrollBar::handle:horizontal:hover {
    background: #61697d;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
    border: none;
    background: none;
}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    background: none;
}

QSplitter::handle {
    background-color: #262a33;
    width: 4px;
    margin: 6px 2px;
    border-radius: 2px;
}
QSplitter::handle:hover {
    background-color: #3b82f6;
}

QProgressBar {
    background-color: #14161a;
    border: 1px solid #2e333e;
    border-radius: 5px;
    height: 10px;
    text-align: center;
    font-size: 10px;
}
QProgressBar::chunk {
    background-color: #2d7ff9;
    border-radius: 4px;
}

QStatusBar {
    background-color: #14161a;
    color: #9ba2b0;
    border-top: 1px solid #262932;
    font-size: 12px;
    padding: 2px 8px;
}
QStatusBar::item {
    border: none;
}
""".replace("__CHECK_SVG_URL__", _CHECK_SVG_URL)
