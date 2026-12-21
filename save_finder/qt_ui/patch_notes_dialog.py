"""Lightweight dialog displaying recent Steam patch notes / news for a game."""
from __future__ import annotations

import os
import threading
import webbrowser
from datetime import datetime

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..game_icons import fetch_steam_news, resolve_steam_appid, resolve_steam_news_url
from .theme import svg_icon


class PatchNotesDialog(QDialog):
    """Loads and shows recent Steam news/patch notes asynchronously."""

    _sig_loaded = Signal(object, str)

    def __init__(self, profile_name: str, on_open_steam=None, parent=None):
        super().__init__(parent)
        self.profile_name = profile_name
        self._on_open_steam = on_open_steam
        self.setWindowTitle(f"Patch Notes — {profile_name}")
        self.setMinimumSize(560, 440)
        self.resize(620, 500)

        self._sig_loaded.connect(self._render_items)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        self.status_lbl = QLabel(f"Checking Steam news for {profile_name}...")
        self.status_lbl.setObjectName("MutedLabel")
        root.addWidget(self.status_lbl)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        self.items_layout = QVBoxLayout(body)
        self.items_layout.setContentsMargins(2, 2, 6, 2)
        self.items_layout.setSpacing(8)
        self.items_layout.addStretch()
        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        footer = QHBoxLayout()
        if self._on_open_steam is not None:
            btn_steam = QPushButton("Open Steam Page")
            btn_steam.setIcon(svg_icon("steam", 14))
            btn_steam.setMinimumHeight(32)
            btn_steam.clicked.connect(lambda: self._on_open_steam(self.profile_name))
            footer.addWidget(btn_steam)
        footer.addStretch()
        btn_close = QPushButton("Close")
        btn_close.setMinimumHeight(32)
        btn_close.clicked.connect(self.accept)
        footer.addWidget(btn_close)
        root.addLayout(footer)

        threading.Thread(target=self._fetch_worker, daemon=True).start()

    def _fetch_worker(self):
        try:
            app_id = resolve_steam_appid(self.profile_name)
            if not app_id:
                self._sig_loaded.emit([], f"No Steam store match found for '{self.profile_name}'.")
                return
            items = fetch_steam_news(app_id, count=6)
            if not items:
                self._sig_loaded.emit([], f"No recent news or patch notes found on Steam (AppID {app_id}).")
                return
            self._sig_loaded.emit(items, f"Showing latest {len(items)} Steam news / patch note(s) (AppID {app_id}).")
        except Exception as e:
            self._sig_loaded.emit([], f"Could not load Steam news: {e}")

    def _render_items(self, items: list, status_text: str):
        self.status_lbl.setText(status_text)
        while self.items_layout.count() > 0:
            it = self.items_layout.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

        for entry in items or []:
            card = QFrame()
            card.setObjectName("Card")
            lay = QVBoxLayout(card)
            lay.setContentsMargins(12, 10, 12, 10)
            lay.setSpacing(4)

            title = QLabel(entry.get("title") or "Update")
            title.setObjectName("SectionTitle")
            title.setWordWrap(True)
            lay.addWidget(title)

            ts = entry.get("date") or 0
            date_str = datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts else ""
            feed = entry.get("feedlabel") or ""
            meta_txt = "  ·  ".join(p for p in (date_str, feed) if p)
            if meta_txt:
                meta_lbl = QLabel(meta_txt)
                meta_lbl.setObjectName("MutedLabel")
                lay.addWidget(meta_lbl)

            snippet = (entry.get("summary") or "").strip()
            if snippet:
                sn_lbl = QLabel(snippet)
                sn_lbl.setWordWrap(True)
                lay.addWidget(sn_lbl)

            url = entry.get("url") or ""
            if url:
                btn_row = QHBoxLayout()
                btn_open = QPushButton("Read Full Post in Steam")
                btn_open.setObjectName("SmallBtn")
                btn_open.setIcon(svg_icon("steam", 12))
                btn_open.clicked.connect(lambda _c=False, u=url: self._open_in_steam(u))
                btn_row.addWidget(btn_open)
                btn_row.addStretch()
                lay.addLayout(btn_row)

            self.items_layout.addWidget(card)

        self.items_layout.addStretch()

    @staticmethod
    def _open_in_steam(url: str):
        def _worker():
            resolved = resolve_steam_news_url(url)
            uri = resolved if resolved.lower().startswith("steam://") else f"steam://openurl/{resolved}"
            try:
                if os.name == "nt":
                    os.startfile(uri)  # type: ignore[attr-defined]
                else:
                    webbrowser.open(uri)
            except Exception:
                webbrowser.open(resolved)

        threading.Thread(target=_worker, daemon=True).start()
