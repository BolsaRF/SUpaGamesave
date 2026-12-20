"""PySide6 Settings dialog with smooth fade-in animation (no blank flash)."""
from __future__ import annotations

import os
import threading
from typing import TYPE_CHECKING

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..ludusavi import refresh_manifest_index
from .exclusions_dialog import ExclusionsDialog
from .theme import svg_icon

if TYPE_CHECKING:  # pragma: no cover
    from .main_window import SaveFinderWindow


class SettingsDialog(QDialog):
    """Modal Settings dialog with fade-in transition."""

    _manifest_done = Signal(bool)

    def __init__(self, parent: "SaveFinderWindow"):
        super().__init__(parent)
        self.app = parent
        self.setWindowTitle("SaveFinder Settings")
        self.setMinimumSize(600, 560)
        self.resize(630, 630)
        self.setModal(True)

        self._manifest_done.connect(self._on_manifest_updated)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(12)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_body = QWidget()
        root = QVBoxLayout(scroll_body)
        root.setContentsMargins(2, 2, 6, 2)
        root.setSpacing(12)
        scroll.setWidget(scroll_body)
        outer.addWidget(scroll, 1)

        # --- Storage Card ---
        storage_card = self._make_card("Storage")
        s_lay = storage_card.layout()

        row_backend = QHBoxLayout()
        lbl_b = QLabel("Storage backend:")
        lbl_b.setFixedWidth(135)
        self.backend_combo = QComboBox()
        self.backend_combo.addItems(["Drive", "Local"])
        self.backend_combo.setCurrentText("Drive" if parent.storage_backend == "drive" else "Local")
        self.backend_combo.setFixedWidth(140)

        view_root_btn = QPushButton("View Storage Root")
        view_root_btn.setIcon(svg_icon("folder", 14))
        view_root_btn.clicked.connect(parent.view_storage_root)

        row_backend.addWidget(lbl_b)
        row_backend.addWidget(self.backend_combo)
        row_backend.addSpacing(8)
        row_backend.addWidget(view_root_btn)
        row_backend.addStretch()
        s_lay.addLayout(row_backend)

        row_local = QHBoxLayout()
        lbl_l = QLabel("Local backups root:")
        lbl_l.setFixedWidth(135)
        self.local_root_edit = QLineEdit(parent.local_backups_root)
        self.local_root_edit.setPlaceholderText("Local backups root")
        btn_local = QPushButton("Browse...")
        btn_local.clicked.connect(self._browse_local_root)
        row_local.addWidget(lbl_l)
        row_local.addWidget(self.local_root_edit, 1)
        row_local.addWidget(btn_local)
        s_lay.addLayout(row_local)

        root.addWidget(storage_card)

        # --- Backups & Restore Card ---
        backup_card = self._make_card("Backups & Restore")
        b_lay = backup_card.layout()

        row_ret = QHBoxLayout()
        lbl_r = QLabel("Keep last N backups:")
        lbl_r.setFixedWidth(135)
        self.retention_spin = QSpinBox()
        self.retention_spin.setRange(1, 100)
        self.retention_spin.setValue(int(parent.backup_retention_count))
        self.retention_spin.setFixedWidth(80)
        ret_hint = QLabel("Per save location (1 keeps minimal cloud space).")
        ret_hint.setObjectName("MutedLabel")
        row_ret.addWidget(lbl_r)
        row_ret.addWidget(self.retention_spin)
        row_ret.addSpacing(8)
        row_ret.addWidget(ret_hint, 1)
        b_lay.addLayout(row_ret)

        row_cd = QHBoxLayout()
        lbl_cd = QLabel("Auto-backup cooldown:")
        lbl_cd.setFixedWidth(135)
        self.cooldown_combo = QComboBox()
        self._cooldown_options = [
            ("10 sec (Instant)", "10"),
            ("1 minute", "60"),
            ("2 minutes", "120"),
            ("5 minutes (Recommended)", "300"),
            ("10 minutes", "600"),
            ("On game exit only", "exit"),
        ]
        for label, _val in self._cooldown_options:
            self.cooldown_combo.addItem(label)
        cur_cd_idx = next(
            (i for i, (_l, v) in enumerate(self._cooldown_options) if v == str(parent.auto_backup_cooldown)),
            3,
        )
        self.cooldown_combo.setCurrentIndex(cur_cd_idx)
        cd_hint = QLabel("Flushes immediately when you close the game.")
        cd_hint.setObjectName("MutedLabel")
        row_cd.addWidget(lbl_cd)
        row_cd.addWidget(self.cooldown_combo)
        row_cd.addSpacing(8)
        row_cd.addWidget(cd_hint, 1)
        b_lay.addLayout(row_cd)

        self.clean_restore_cb = QCheckBox("Clean target folder before restoring (removes extra files not in backup)")
        self.clean_restore_cb.setChecked(bool(parent.clean_restore_enabled))
        b_lay.addWidget(self.clean_restore_cb)

        safety_hint = QLabel("A safety backup of the current folder is always taken before restoring.")
        safety_hint.setObjectName("MutedLabel")
        safety_hint.setContentsMargins(24, 0, 0, 4)
        b_lay.addWidget(safety_hint)

        row_temp = QHBoxLayout()
        lbl_t = QLabel("Temp folder:")
        lbl_t.setFixedWidth(135)
        self.temp_dir_edit = QLineEdit(parent.temp_dir or "")
        self.temp_dir_edit.setPlaceholderText("System default")
        btn_temp = QPushButton("Browse...")
        btn_temp.clicked.connect(self._browse_temp_dir)
        btn_reset = QPushButton("Reset")
        btn_reset.clicked.connect(lambda: self.temp_dir_edit.clear())
        row_temp.addWidget(lbl_t)
        row_temp.addWidget(self.temp_dir_edit, 1)
        row_temp.addWidget(btn_temp)
        row_temp.addWidget(btn_reset)
        b_lay.addLayout(row_temp)

        root.addWidget(backup_card)

        # --- Scanning & Startup Card ---
        scan_card = self._make_card("Scanning & Startup")
        sc_lay = scan_card.layout()

        row_lud = QHBoxLayout()
        self.ludusavi_cb = QCheckBox("Use Ludusavi community save-path manifest")
        self.ludusavi_cb.setChecked(bool(parent.ludusavi_enabled))
        self.update_manifest_btn = QPushButton("Update Manifest")
        self.update_manifest_btn.setIcon(svg_icon("refresh", 14))
        self.update_manifest_btn.clicked.connect(self._update_manifest)
        row_lud.addWidget(self.ludusavi_cb)
        row_lud.addStretch()
        row_lud.addWidget(self.update_manifest_btn)
        sc_lay.addLayout(row_lud)

        self.start_login_cb = QCheckBox("Start SaveFinder at Windows login")
        self.start_login_cb.setChecked(bool(parent.start_at_login))
        sc_lay.addWidget(self.start_login_cb)

        self.tray_notify_cb = QCheckBox("Show Windows notification when auto-backup finishes")
        self.tray_notify_cb.setChecked(bool(parent.tray_notifications_enabled))
        sc_lay.addWidget(self.tray_notify_cb)

        self.close_to_tray_cb = QCheckBox("Close button (X) minimizes to system tray (use File -> Exit or tray to quit)")
        self.close_to_tray_cb.setChecked(bool(parent.close_to_tray))
        sc_lay.addWidget(self.close_to_tray_cb)

        row_detect = QHBoxLayout()
        lbl_det = QLabel("Auto-detect new games:")
        lbl_det.setFixedWidth(150)
        self.game_detect_combo = QComboBox()
        self._detect_mode_map = [
            ("Off", "off"),
            ("Notify on game exit", "notify"),
            ("Auto-backup on game exit", "auto"),
        ]
        for label, _val in self._detect_mode_map:
            self.game_detect_combo.addItem(label)
        cur_idx = next(
            (i for i, (_l, v) in enumerate(self._detect_mode_map) if v == parent.game_detect_mode),
            1,
        )
        self.game_detect_combo.setCurrentIndex(cur_idx)
        btn_exclusions = QPushButton("Exclusions...")
        btn_exclusions.setIcon(svg_icon("settings", 13))
        btn_exclusions.setToolTip("Exclude running background apps or folders from Game Auto-Detect")
        btn_exclusions.clicked.connect(self._open_exclusions)
        row_detect.addWidget(lbl_det)
        row_detect.addWidget(self.game_detect_combo, 1)
        row_detect.addSpacing(6)
        row_detect.addWidget(btn_exclusions)
        sc_lay.addLayout(row_detect)

        root.addWidget(scan_card)
        root.addStretch()

        # --- Footer ---
        footer = QHBoxLayout()
        footer.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("Save Settings")
        save_btn.setObjectName("PrimaryBtn")
        save_btn.setDefault(True)
        save_btn.clicked.connect(self._on_save)
        footer.addWidget(cancel_btn)
        footer.addWidget(save_btn)
        outer.addLayout(footer)

        # Ensure controls keep comfortable height on all DPI settings
        for cls in (QLineEdit, QComboBox, QSpinBox, QPushButton):
            for ctrl in scroll_body.findChildren(cls):
                ctrl.setMinimumHeight(32)

        # Center on parent and prepare smooth fade-in (no blank flash)
        self._fade_anim: QPropertyAnimation | None = None
        self.setWindowOpacity(0.0)
        self._center_on_parent()

    @staticmethod
    def _make_card(title: str) -> QFrame:
        card = QFrame()
        card.setObjectName("Card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)
        hdr = QLabel(title)
        hdr.setObjectName("SectionTitle")
        lay.addWidget(hdr)
        return card

    def _center_on_parent(self):
        if self.parentWidget() is not None:
            pg = self.parentWidget().geometry()
            x = pg.x() + (pg.width() - self.width()) // 2
            y = pg.y() + (pg.height() - self.height()) // 2
            self.move(max(0, x), max(0, y))

    def showEvent(self, event):
        super().showEvent(event)
        anim = QPropertyAnimation(self, b"windowOpacity", self)
        anim.setDuration(150)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        self._fade_anim = anim
        anim.start()

    def _browse_local_root(self):
        sel = QFileDialog.getExistingDirectory(self, "Select Local Backups Root", self.local_root_edit.text())
        if sel:
            self.local_root_edit.setText(os.path.normpath(sel))

    def _browse_temp_dir(self):
        sel = QFileDialog.getExistingDirectory(self, "Select Temp Folder", self.temp_dir_edit.text())
        if sel:
            self.temp_dir_edit.setText(os.path.normpath(sel))

    def _open_exclusions(self):
        dlg = ExclusionsDialog(self)
        dlg.exec()

    def _update_manifest(self):
        self.update_manifest_btn.setEnabled(False)
        self.update_manifest_btn.setText("Updating...")

        def _worker():
            idx = refresh_manifest_index(log_callback=lambda m: self.app.emit_log("INFO", m))
            self._manifest_done.emit(idx is not None)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_manifest_updated(self, ok: bool):
        self.update_manifest_btn.setEnabled(True)
        self.update_manifest_btn.setText("Update Manifest")
        if ok:
            self.app.emit_log("SUCCESS", "[LUDUSAVI] Manifest updated successfully.\n")
        else:
            self.app.emit_log("WARN", "[LUDUSAVI] Manifest update failed.\n")

    def _on_save(self):
        detect_mode = self._detect_mode_map[self.game_detect_combo.currentIndex()][1]
        cooldown_mode = self._cooldown_options[self.cooldown_combo.currentIndex()][1]
        self.app.apply_settings(
            storage_backend=self.backend_combo.currentText(),
            local_root=self.local_root_edit.text().strip(),
            temp_dir=self.temp_dir_edit.text().strip(),
            retention_count=self.retention_spin.value(),
            clean_restore=self.clean_restore_cb.isChecked(),
            ludusavi_enabled=self.ludusavi_cb.isChecked(),
            start_at_login=self.start_login_cb.isChecked(),
            tray_notifications=self.tray_notify_cb.isChecked(),
            game_detect_mode=detect_mode,
            close_to_tray=self.close_to_tray_cb.isChecked(),
            auto_backup_cooldown=cooldown_mode,
        )
        self.accept()
