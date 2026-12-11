"""Interactive Cover Picker dialog for choosing/searching game cover art."""
from __future__ import annotations

import threading
import urllib.parse
import urllib.request
import webbrowser

from PySide6.QtCore import QBuffer, QIODevice, QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from ..game_icons import (
    clean_profile_name_for_search,
    save_custom_profile_icon_bytes,
    search_steam_covers,
    set_custom_profile_icon,
)
from .theme import svg_icon


class CoverPickerDialog(QDialog):
    """Lets the user pick a game cover from Steam search, web search + clipboard paste, URL, or local file."""

    _sig_results = Signal(list)
    _sig_thumb_loaded = Signal(str, bytes)
    _sig_status = Signal(str)

    def __init__(self, profile_name: str, parent=None):
        super().__init__(parent)
        self.profile_name = profile_name
        self.chosen_icon_path: str | None = None
        self._raw_thumbs: dict[str, bytes] = {}

        self.setWindowTitle(f"Change Cover — {profile_name}")
        self.setMinimumSize(620, 480)
        self.resize(660, 520)
        self.setModal(True)

        self._sig_results.connect(self._on_search_results)
        self._sig_thumb_loaded.connect(self._on_thumb_loaded)
        self._sig_status.connect(self._set_status)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        # --- Search Row ---
        search_card = QFrame()
        search_card.setObjectName("Card")
        sc_lay = QVBoxLayout(search_card)
        sc_lay.setContentsMargins(12, 10, 12, 10)
        sc_lay.setSpacing(8)

        row1 = QHBoxLayout()
        row1.setSpacing(6)
        self.query_edit = QLineEdit(clean_profile_name_for_search(profile_name) or profile_name)
        self.query_edit.setPlaceholderText("Game title to search...")
        self.query_edit.setMinimumHeight(32)
        self.query_edit.returnPressed.connect(self._run_steam_search)

        self.search_btn = QPushButton("Search Steam")
        self.search_btn.setIcon(svg_icon("search", 14))
        self.search_btn.setMinimumHeight(32)
        self.search_btn.clicked.connect(self._run_steam_search)

        self.web_btn = QPushButton("Search on Web")
        self.web_btn.setIcon(svg_icon("folder", 14))
        self.web_btn.setToolTip("Opens Google Images for this game — right-click any image, Copy image, then click Paste from Clipboard below!")
        self.web_btn.setMinimumHeight(32)
        self.web_btn.clicked.connect(self._open_web_search)

        row1.addWidget(self.query_edit, 1)
        row1.addWidget(self.search_btn)
        row1.addWidget(self.web_btn)
        sc_lay.addLayout(row1)

        tip = QLabel("Tip: Click a Steam result below, OR click 'Search on Web', right-click any cover → Copy image, then click 'Paste from Clipboard'.")
        tip.setObjectName("MutedLabel")
        tip.setWordWrap(True)
        sc_lay.addWidget(tip)
        root.addWidget(search_card)

        # --- Results Grid ---
        self.status_lbl = QLabel("Searching Steam...")
        self.status_lbl.setObjectName("MutedLabel")
        root.addWidget(self.status_lbl)

        self.results_list = QListWidget()
        self.results_list.setViewMode(QListView.IconMode)
        self.results_list.setFlow(QListView.LeftToRight)
        self.results_list.setWrapping(True)
        self.results_list.setResizeMode(QListView.Adjust)
        self.results_list.setMovement(QListView.Static)
        self.results_list.setWordWrap(True)
        self.results_list.setIconSize(QSize(176, 82))
        self.results_list.setGridSize(QSize(196, 122))
        self.results_list.setSpacing(6)
        self.results_list.itemDoubleClicked.connect(lambda _it: self._apply_selected_steam())
        root.addWidget(self.results_list, 1)

        # --- Quick-import & Footer Row ---
        bottom = QHBoxLayout()
        bottom.setSpacing(6)

        paste_btn = QPushButton("Paste from Clipboard")
        paste_btn.setIcon(svg_icon("copy", 14))
        paste_btn.setMinimumHeight(32)
        paste_btn.clicked.connect(self._paste_from_clipboard)

        url_btn = QPushButton("From Image URL...")
        url_btn.setMinimumHeight(32)
        url_btn.clicked.connect(self._from_image_url)

        file_btn = QPushButton("Browse File...")
        file_btn.setIcon(svg_icon("folder", 14))
        file_btn.setMinimumHeight(32)
        file_btn.clicked.connect(self._browse_local_file)

        cancel_btn = QPushButton("Cancel")
        cancel_btn.setMinimumHeight(32)
        cancel_btn.clicked.connect(self.reject)

        self.apply_btn = QPushButton("Use Selected")
        self.apply_btn.setObjectName("PrimaryBtn")
        self.apply_btn.setMinimumHeight(32)
        self.apply_btn.setEnabled(False)
        self.apply_btn.clicked.connect(self._apply_selected_steam)

        self.results_list.itemSelectionChanged.connect(
            lambda: self.apply_btn.setEnabled(self.results_list.currentItem() is not None)
        )

        bottom.addWidget(paste_btn)
        bottom.addWidget(url_btn)
        bottom.addWidget(file_btn)
        bottom.addStretch()
        bottom.addWidget(cancel_btn)
        bottom.addWidget(self.apply_btn)
        root.addLayout(bottom)

        self._run_steam_search()

    def _set_status(self, text: str):
        self.status_lbl.setText(text)

    def _open_web_search(self):
        q = self.query_edit.text().strip() or self.profile_name
        url = "https://www.google.com/search?" + urllib.parse.urlencode(
            {"tbm": "isch", "q": f"{q} game cover banner"}
        )
        webbrowser.open(url)
        self._set_status("Opened Google Images in your browser. Right-click any image → Copy image, then click 'Paste from Clipboard'.")

    def _run_steam_search(self):
        query = self.query_edit.text().strip()
        if not query:
            return
        self.results_list.clear()
        self._raw_thumbs.clear()
        self.apply_btn.setEnabled(False)
        self._set_status(f"Searching Steam for '{query}'...")

        def _worker():
            try:
                items = search_steam_covers(query, max_results=9)
                self._sig_results.emit(items)
            except Exception as e:
                self._sig_status.emit(f"Steam search failed (offline?): {e}")

        threading.Thread(target=_worker, daemon=True).start()

    def _on_search_results(self, items: list):
        self.results_list.clear()
        if not items:
            self._set_status("No Steam matches found. Try 'Search on Web' + 'Paste from Clipboard' or 'Browse File...'.")
            return

        self._set_status(f"Found {len(items)} Steam result(s). Click one and press 'Use Selected' (or double-click).")
        fallback = svg_icon("save_badge", width=176, height=82)
        for entry in items:
            it = QListWidgetItem(fallback, entry["name"])
            it.setData(Qt.UserRole, entry["id"])
            it.setTextAlignment(Qt.AlignHCenter | Qt.AlignTop)
            self.results_list.addItem(it)

        def _download_thumbs():
            for entry in items:
                aid = entry["id"]
                for url in (entry["header_url"], entry["tiny_url"]):
                    if not url:
                        continue
                    try:
                        req = urllib.request.Request(url, headers={"User-Agent": "SaveFinder/1.0"})
                        with urllib.request.urlopen(req, timeout=6) as resp:
                            data = resp.read()
                        if data:
                            self._sig_thumb_loaded.emit(aid, data)
                            break
                    except Exception:
                        continue

        threading.Thread(target=_download_thumbs, daemon=True).start()

    def _on_thumb_loaded(self, app_id: str, data: bytes):
        self._raw_thumbs[app_id] = data
        pm = QPixmap()
        if not pm.loadFromData(data):
            return
        scaled = pm.scaled(176, 82, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        icon = QIcon(scaled)
        for i in range(self.results_list.count()):
            it = self.results_list.item(i)
            if it is not None and it.data(Qt.UserRole) == app_id:
                it.setIcon(icon)

    def _apply_selected_steam(self):
        it = self.results_list.currentItem()
        if it is None:
            return
        aid = it.data(Qt.UserRole)
        data = self._raw_thumbs.get(aid)
        if not data:
            QMessageBox.information(self, "Loading", "Thumbnail is still downloading—please wait a moment.")
            return
        try:
            self.chosen_icon_path = save_custom_profile_icon_bytes(self.profile_name, data, ext=".jpg")
            self.accept()
        except Exception as e:
            QMessageBox.warning(self, "Error", f"Could not save cover: {e}")

    def _paste_from_clipboard(self):
        cb = QApplication.clipboard()
        img = cb.image()
        if img.isNull():
            # Also check if clipboard holds a direct image URL!
            txt = (cb.text() or "").strip()
            if txt.startswith(("http://", "https://")):
                self._download_and_apply_url(txt)
                return
            QMessageBox.information(
                self,
                "No Image in Clipboard",
                "Copy an image first (in your browser: right-click an image → 'Copy image'), then click 'Paste from Clipboard'.",
            )
            return

        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        img.save(buf, "PNG")
        data = bytes(buf.data())
        try:
            self.chosen_icon_path = save_custom_profile_icon_bytes(self.profile_name, data, ext=".png")
            self.accept()
        except Exception as e:
            QMessageBox.warning(self, "Error", f"Could not save clipboard image: {e}")

    def _from_image_url(self):
        url, ok = QInputDialog.getText(self, "Cover Image URL", "Paste direct image URL:")
        if ok and url.strip():
            self._download_and_apply_url(url.strip())

    def _download_and_apply_url(self, url: str):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "SaveFinder/1.0"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = resp.read()
            pm = QPixmap()
            if not pm.loadFromData(data):
                raise ValueError("URL did not return a valid image.")
            ext = ".png" if ".png" in url.lower() else ".jpg"
            self.chosen_icon_path = save_custom_profile_icon_bytes(self.profile_name, data, ext=ext)
            self.accept()
        except Exception as e:
            QMessageBox.warning(self, "Download Failed", f"Could not load image from URL:\n{e}")

    def _browse_local_file(self):
        img_path, _ = QFileDialog.getOpenFileName(
            self,
            f"Choose Cover for {self.profile_name}",
            "",
            "Images (*.png *.jpg *.jpeg *.webp *.bmp)",
        )
        if not img_path:
            return
        try:
            self.chosen_icon_path = set_custom_profile_icon(self.profile_name, img_path)
            self.accept()
        except Exception as e:
            QMessageBox.warning(self, "Error", f"Could not set cover image: {e}")
