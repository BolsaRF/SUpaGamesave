"""Task-Manager style Game Auto-Detect Exclusions dialog."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

from ..game_detector import (
    list_running_user_apps,
    load_excluded_entries,
    save_excluded_entries,
)
from .theme import svg_icon


class ExclusionsDialog(QDialog):
    """Auto-lists running background user apps + saved exclusions for 1-click toggling."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Game Auto-Detect Exclusions")
        self.setMinimumSize(620, 480)
        self.resize(660, 520)
        self.setModal(True)

        self._excluded: set[str] = load_excluded_entries()
        self._running_apps: list[dict] = []
        self._rebuilding = False

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        hint = QLabel(
            "Check any app or folder below to ignore it in Game Auto-Detect. "
            "Currently running background apps are detected automatically."
        )
        hint.setObjectName("MutedLabel")
        hint.setWordWrap(True)
        root.addWidget(hint)

        # Toolbar: search + Refresh + Add .exe / Folder
        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Filter running & excluded apps...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._render_list)

        btn_refresh = QPushButton("Refresh")
        btn_refresh.setIcon(svg_icon("refresh", 14))
        btn_refresh.setToolTip("Re-scan currently running background apps")
        btn_refresh.clicked.connect(self._refresh_running)

        btn_add_exe = QPushButton("Add .exe")
        btn_add_exe.setIcon(svg_icon("plus", 13))
        btn_add_exe.clicked.connect(self._add_exe)

        btn_add_dir = QPushButton("Add Folder")
        btn_add_dir.setIcon(svg_icon("folder", 13))
        btn_add_dir.clicked.connect(self._add_folder)

        for ctrl in (self.search_edit, btn_refresh, btn_add_exe, btn_add_dir):
            ctrl.setMinimumHeight(32)

        bar.addWidget(self.search_edit, 1)
        bar.addWidget(btn_refresh)
        bar.addWidget(btn_add_exe)
        bar.addWidget(btn_add_dir)
        root.addLayout(bar)

        # Quick bulk actions row (applies to all visible/filtered items)
        bulk_row = QHBoxLayout()
        bulk_row.setSpacing(6)
        btn_check_all = QPushButton("Exclude All")
        btn_check_all.setObjectName("SmallBtn")
        btn_check_all.setToolTip("Check all visible apps in the list")
        btn_check_all.clicked.connect(lambda: self._set_all_visible(True))

        btn_uncheck_all = QPushButton("Uncheck All")
        btn_uncheck_all.setObjectName("SmallBtn")
        btn_uncheck_all.setToolTip("Uncheck all visible apps in the list")
        btn_uncheck_all.clicked.connect(lambda: self._set_all_visible(False))

        bulk_row.addWidget(btn_check_all)
        bulk_row.addWidget(btn_uncheck_all)
        bulk_row.addStretch()
        root.addLayout(bulk_row)

        # Checklist
        self.list_widget = QListWidget()
        self.list_widget.setAlternatingRowColors(False)
        self.list_widget.itemChanged.connect(self._on_item_changed)
        root.addWidget(self.list_widget, 1)

        # Footer
        footer = QHBoxLayout()
        self.status_lbl = QLabel("")
        self.status_lbl.setObjectName("MutedLabel")
        footer.addWidget(self.status_lbl, 1)

        btn_cancel = QPushButton("Cancel")
        btn_cancel.setMinimumHeight(32)
        btn_cancel.clicked.connect(self.reject)

        btn_save = QPushButton("Save Exclusions")
        btn_save.setObjectName("PrimaryBtn")
        btn_save.setMinimumHeight(32)
        btn_save.setDefault(True)
        btn_save.clicked.connect(self._on_save)

        footer.addWidget(btn_cancel)
        footer.addWidget(btn_save)
        root.addLayout(footer)

        self._refresh_running()

    def _refresh_running(self):
        self._running_apps = list_running_user_apps()
        self._render_list()

    def _render_list(self):
        query = self.search_edit.text().strip().lower()
        self._rebuilding = True
        self.list_widget.clear()

        running_by_norm = {app["norm_exe"]: app for app in self._running_apps}
        rows: list[tuple[bool, bool, str, str, str]] = []
        # tuple: (is_checked, is_running, display_title, subtitle, entry_key)
        shown_keys: set[str] = set()

        # 1. All saved exclusions first (checked)
        for entry in sorted(self._excluded):
            is_running = entry in running_by_norm or any(
                os.path.basename(k) == entry or k.startswith(entry.rstrip("\\/") + os.sep)
                for k in running_by_norm
            )
            badge = "Running · Excluded" if is_running else "Excluded"
            if os.sep in entry or ":" in entry:
                title = os.path.basename(entry) or entry
                subtitle = entry
            else:
                title = entry
                subtitle = "Matches any executable with this name"
            rows.append((True, is_running, f"{title}   [{badge}]", subtitle, entry))
            shown_keys.add(entry)

        # 2. All currently running user apps not already shown above
        for app in self._running_apps:
            norm_exe = app["norm_exe"]
            exe_lower = app["name"].lower()
            if norm_exe in shown_keys or exe_lower in shown_keys:
                continue
            # Also skip if covered by an excluded parent folder
            covered_by_folder = any(
                (os.sep in ex or ":" in ex) and norm_exe.startswith(ex.rstrip("\\/") + os.sep)
                for ex in self._excluded
            )
            if covered_by_folder:
                continue
            rows.append((False, True, f"{app['name']}   [Running]", app["exe_path"], norm_exe))
            shown_keys.add(norm_exe)

        for is_checked, _is_running, title, subtitle, key in rows:
            if query and query not in title.lower() and query not in subtitle.lower():
                continue
            item = QListWidgetItem(f"{title}\n{subtitle}")
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            item.setCheckState(Qt.Checked if is_checked else Qt.Unchecked)
            item.setData(Qt.UserRole, key)
            item.setToolTip(subtitle)
            self.list_widget.addItem(item)

        self._rebuilding = False
        self._update_status()

    def _on_item_changed(self, item: QListWidgetItem):
        if self._rebuilding:
            return
        key = item.data(Qt.UserRole)
        if not key:
            return
        if item.checkState() == Qt.Checked:
            self._excluded.add(str(key))
        else:
            self._excluded.discard(str(key))
        self._update_status()

    def _set_all_visible(self, checked: bool):
        self._rebuilding = True
        state = Qt.Checked if checked else Qt.Unchecked
        for i in range(self.list_widget.count()):
            item = self.list_widget.item(i)
            key = item.data(Qt.UserRole)
            item.setCheckState(state)
            if key:
                if checked:
                    self._excluded.add(str(key))
                else:
                    self._excluded.discard(str(key))
        self._rebuilding = False
        self._update_status()

    def _update_status(self):
        self.status_lbl.setText(
            f"{len(self._excluded)} excluded  ·  {len(self._running_apps)} running background app(s) detected"
        )

    def _add_exe(self):
        sel, _ = QFileDialog.getOpenFileName(
            self,
            "Select Executable to Exclude",
            "",
            "Executables (*.exe);;All Files (*.*)",
        )
        if not sel:
            return
        self._excluded.add(os.path.normcase(os.path.abspath(sel)))
        self._render_list()

    def _add_folder(self):
        sel = QFileDialog.getExistingDirectory(self, "Select App Folder to Exclude")
        if not sel:
            return
        self._excluded.add(os.path.normcase(os.path.abspath(sel)))
        self._render_list()

    def _on_save(self):
        save_excluded_entries(self._excluded)
        self.accept()
