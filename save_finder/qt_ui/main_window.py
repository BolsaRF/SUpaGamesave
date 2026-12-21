"""PySide6 main window for Universal Game Save Finder & Backup."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
import zipfile
from datetime import datetime, timezone

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QTextCharFormat, QTextCursor
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

# Optional filesystem-watch dependency (pip install watchdog)
try:
    from watchdog.events import FileSystemEventHandler  # type: ignore
    from watchdog.observers import Observer  # type: ignore
except Exception:
    Observer = None

    class FileSystemEventHandler:  # type: ignore
        pass


if __package__ is None or __package__ == "":
    _PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if _PROJECT_ROOT not in sys.path:
        sys.path.insert(0, _PROJECT_ROOT)

from save_finder import __version__
from save_finder.app_config import (
    APP_SETTINGS_AUTO_BACKUP,
    APP_SETTINGS_AUTO_BACKUP_COOLDOWN,
    APP_SETTINGS_CLEAN_RESTORE,
    APP_SETTINGS_CLOSE_TO_TRAY,
    APP_SETTINGS_FILE,
    APP_SETTINGS_GAME_DETECT_MODE,
    APP_SETTINGS_LOCAL_ROOT,
    APP_SETTINGS_LUDUSAVI_ENABLED,
    APP_SETTINGS_PANEL_SPLIT,
    APP_SETTINGS_PROFILE_SORT,
    APP_SETTINGS_PROFILE_VIEW_MODE,
    APP_SETTINGS_RETENTION_COUNT,
    APP_SETTINGS_SELECTED_PROFILE,
    APP_SETTINGS_START_AT_LOGIN,
    APP_SETTINGS_STORAGE_BACKEND,
    APP_SETTINGS_TEMP_DIR,
    APP_SETTINGS_TRAY_NOTIFICATIONS,
    APP_SETTINGS_WINDOW_GEOMETRY,
    _resolve_windowless_python,
    get_app_dir,
    load_setting,
    save_setting,
    set_start_at_login,
)
from save_finder.hashing import (
    ZIP_SHA256_PREFIX_LEN,
    compute_directory_tree_hash,
    compute_save_location_id,
    is_transient_save_dir,
    is_transient_save_junk,
    parse_zip_name_for_fields,
)
from save_finder.game_detector import GameSessionTracker, seed_initial_exclusions_if_needed
from save_finder.game_icons import (
    build_steam_store_uri,
    export_custom_covers_bundle,
    fetch_profile_icon,
    get_cached_icon_path,
    get_cached_steam_appid,
    import_custom_covers_bundle,
    normalize_game_match_key,
    rename_profile_icon,
    resolve_steam_appid,
    set_custom_profile_icon,
    strip_game_version_tags,
)
from save_finder.game_launchers import (
    find_best_game_exe,
    get_launcher,
    launch_game_entry,
    rename_launcher,
    set_exe_launcher,
)
from save_finder.ludusavi import refresh_manifest_index
from save_finder.profile_meta import (
    format_last_played,
    format_playtime,
    get_backup_pin_note,
    get_pinned_backup_names,
    get_playtime_info,
    is_backup_pinned,
    load_meta,
    merge_remote_meta,
    pin_backup,
    record_playtime,
    rename_profile_meta,
    unpin_backup,
)
from save_finder.qt_ui.cover_picker_dialog import CoverPickerDialog
from save_finder.qt_ui.patch_notes_dialog import PatchNotesDialog
from save_finder.qt_ui.settings_dialog import SettingsDialog
from save_finder.qt_ui.theme import (
    DARK_QSS,
    apply_status_badge,
    make_rounded_thumbnail_icon,
    render_svg_pixmap,
    svg_icon,
)
from save_finder.scanner import run_save_finder
from save_finder.storage_drive import (
    DriveAuthRequiredError,
    DriveOfflineError,
    _drive_enabled,
    drive_cleanup_old_backups,
    drive_delete_profile_folder,
    drive_download_file,
    drive_download_json_bytes,
    drive_get_app_property,
    drive_get_credentials,
    drive_get_or_create_app_folder,
    drive_get_or_create_profile_folder,
    drive_get_service,
    drive_has_sha_dedupe_match,
    drive_list_profile_backups,
    drive_list_profiles,
    drive_rename_profile_folder,
    drive_restore_backup_zip,
    drive_upload_backup_zip,
    drive_upsert_json_file,
)
from save_finder.storage_local import (
    cleanup_old_backups as localfs_cleanup_old_backups,
    download_file as localfs_download_file,
    get_or_create_profile_folder as localfs_get_or_create_profile_folder,
    has_sha_dedupe_match as localfs_has_sha_dedupe_match,
    list_profile_backups as localfs_list_profile_backups,
    list_profiles as localfs_list_profiles,
    localfs_backups_root,
    restore_backup_zip as localfs_restore_backup_zip,
    upload_backup_zip as localfs_upload_backup_zip,
)
from save_finder.updater import (
    check_for_update,
    download_and_stage_frozen_update,
    launch_updater_script,
    run_git_pull_update,
)
from save_finder.zip_manifest import (
    GOOGLE_DRIVE_MANIFEST_NAME,
    create_zip_with_manifest,
    normalize_save_path_for_current_user,
)


def _pick_newest_by_modifiedTime(files: list[dict]) -> dict | None:
    if not files:
        return None
    return sorted(files, key=lambda x: x.get("modifiedTime") or "", reverse=True)[0]


def _format_size(num_bytes) -> str:
    try:
        n = float(num_bytes)
    except (TypeError, ValueError):
        return ""
    if n <= 0:
        return ""
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024.0
    return ""


def _format_backup_label(backup: dict) -> str:
    raw_name = str(backup.get("name") or "<unknown>")
    parsed = parse_zip_name_for_fields(raw_name)
    save_root = parsed.get("save_root")
    ts = parsed.get("timestamp")

    date_str = ""
    if ts and len(ts) == 15 and ts[8] == "-":
        date_str = f"{ts[0:4]}-{ts[4:6]}-{ts[6:8]} {ts[9:11]}:{ts[11:13]}:{ts[13:15]}"
    else:
        mod = str(backup.get("modifiedTime") or "")
        if len(mod) >= 19:
            date_str = mod[:19].replace("T", " ")

    size_str = _format_size(backup.get("size"))
    parts = [p for p in (save_root, date_str, size_str) if p]
    return "  ·  ".join(parts) if parts else raw_name


def _classify_log_level(message: str) -> str:
    msg = (message or "").strip()
    upper = msg.upper()
    if msg.startswith("[SUCCESS]") or "[SUCCESS]" in msg or "SUCCESS" in upper:
        return "SUCCESS"
    if msg.startswith("[FAILED]") or "FAILED" in upper or "ERROR" in upper or msg.startswith("[ERROR]"):
        return "ERROR"
    if "WARN" in upper:
        return "WARN"
    return "INFO"


def _match_profile_by_save_paths(save_paths: list[str], auto_backup_targets: dict[str, str]) -> str | None:
    """Return existing profile name if any candidate save path is already tracked."""
    if not save_paths or not auto_backup_targets:
        return None
    norm_targets = {
        os.path.normcase(os.path.abspath(k)): v
        for k, v in auto_backup_targets.items()
        if k and v
    }
    for p in save_paths:
        if not p:
            continue
        np = os.path.normcase(os.path.abspath(p))
        if np in norm_targets:
            return norm_targets[np]
    return None


def _match_profile_name_smart(candidate_name: str, known_profile_names: list[str]) -> str:
    """Match a game/folder name to an existing profile (exact first, then version-agnostic)."""
    if not candidate_name or not known_profile_names:
        return candidate_name
    exact_target = re.sub(r"[^a-z0-9]+", "", candidate_name.lower())
    for existing in known_profile_names:
        if re.sub(r"[^a-z0-9]+", "", existing.lower()) == exact_target:
            return existing
    version_target = normalize_game_match_key(candidate_name)
    if version_target:
        for existing in known_profile_names:
            if normalize_game_match_key(existing) == version_target:
                return existing
    return candidate_name


def should_flush_dirty_path(
    now: float,
    last_dirty_ts: float,
    last_backup_ts: float,
    debounce_s: float = 10.0,
    cooldown_mode: str = "300",
    force_exit: bool = False,
) -> bool:
    """Decide whether a modified save folder should upload now or wait for cooldown/exit."""
    if force_exit:
        return True
    if now - last_dirty_ts < debounce_s:
        return False
    mode = str(cooldown_mode or "300").strip().lower()
    if mode == "exit":
        return False
    try:
        cooldown_s = max(float(debounce_s), float(mode))
    except Exception:
        cooldown_s = max(float(debounce_s), 300.0)
    return last_backup_ts <= 0.0 or (now - last_backup_ts >= cooldown_s)


class _SaveDirEventHandler(FileSystemEventHandler):
    def __init__(self, app: "SaveFinderWindow", root_path: str):
        super().__init__()
        self._app = app
        self._root_path = root_path

    def on_any_event(self, event):
        try:
            if getattr(event, "is_directory", False) and event.event_type == "modified":
                return
            src = str(getattr(event, "src_path", "") or "")
            if src:
                base = os.path.basename(src)
                if is_transient_save_junk(base):
                    return
                rel = os.path.relpath(src, self._root_path)
                parts = [p for p in rel.replace("\\", "/").split("/") if p and p != "."]
                if any(is_transient_save_dir(p) for p in parts):
                    return
            self._app._mark_path_dirty(self._root_path)
        except Exception:
            pass


class _DropLineEdit(QLineEdit):
    """QLineEdit that accepts dropped folders from Windows Explorer."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if urls:
            local = urls[0].toLocalFile()
            if local:
                if os.path.isfile(local):
                    local = os.path.dirname(local)
                self.setText(os.path.normpath(local))
                event.acceptProposedAction()
                return
        super().dropEvent(event)


class _SaveLocationCard(QFrame):
    """Expandable card for a detected save location and its subfolders."""

    def __init__(
        self,
        root_path: str,
        on_copy,
        on_open,
        on_backup,
        on_restore,
        on_double_click_restore,
        parent=None,
    ):
        super().__init__(parent)
        self.root_path = root_path
        self._on_copy = on_copy
        self._on_open = on_open
        self._on_backup = on_backup
        self._on_restore = on_restore
        self._expanded = False
        self._populated = False

        self.setObjectName("SubCard")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 8, 10, 8)
        outer.setSpacing(6)

        # Header row: expander + full path
        top = QHBoxLayout()
        top.setSpacing(6)
        self.exp_btn = QPushButton("▸")
        self.exp_btn.setObjectName("SmallBtn")
        self.exp_btn.setFixedSize(24, 24)
        self.exp_btn.clicked.connect(self._toggle_expand)

        self.path_lbl = QLabel(root_path)
        self.path_lbl.setWordWrap(True)
        self.path_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.path_lbl.setToolTip("Double-click to restore into this folder")
        self.path_lbl.mouseDoubleClickEvent = lambda _e: on_double_click_restore(root_path)

        top.addWidget(self.exp_btn, 0, Qt.AlignTop)
        top.addWidget(self.path_lbl, 1)
        outer.addLayout(top)

        # Action buttons row
        actions = QHBoxLayout()
        actions.setContentsMargins(30, 0, 0, 0)
        actions.setSpacing(6)

        for text, icon_name, cb in (
            ("Copy", "copy", lambda: on_copy(root_path)),
            ("Open", "folder", lambda: on_open(root_path)),
            ("Backup", "backup", lambda: on_backup(root_path)),
            ("Restore", "restore", lambda: on_restore(root_path)),
        ):
            btn = QPushButton(text)
            btn.setObjectName("SmallBtn")
            btn.setIcon(svg_icon(icon_name, 13))
            btn.clicked.connect(cb)
            actions.addWidget(btn)
        actions.addStretch()
        outer.addLayout(actions)

        # Collapsible children container
        self.children_widget = QWidget()
        self.children_layout = QVBoxLayout(self.children_widget)
        self.children_layout.setContentsMargins(24, 4, 0, 0)
        self.children_layout.setSpacing(4)
        self.children_widget.setVisible(False)
        outer.addWidget(self.children_widget)

    def _toggle_expand(self):
        self._expanded = not self._expanded
        self.exp_btn.setText("▾" if self._expanded else "▸")
        if self._expanded and not self._populated:
            self._populate_subfolders()
        self.children_widget.setVisible(self._expanded)

    def _populate_subfolders(self, max_items: int = 200):
        self._populated = True
        try:
            entries = os.listdir(self.root_path)
        except Exception:
            entries = []

        subfolders = sorted(
            [os.path.join(self.root_path, e) for e in entries if os.path.isdir(os.path.join(self.root_path, e))],
            key=lambda x: x.lower(),
        )[:max_items]

        if not subfolders:
            empty = QLabel("(no subfolders)")
            empty.setObjectName("MutedLabel")
            self.children_layout.addWidget(empty)
            return

        for sp in subfolders:
            sub_row = QFrame()
            sub_row.setStyleSheet("background: transparent; border-top: 1px solid #242832; padding-top: 4px;")
            sl = QVBoxLayout(sub_row)
            sl.setContentsMargins(4, 2, 4, 2)
            sl.setSpacing(4)

            name_lbl = QLabel(os.path.basename(sp))
            name_lbl.setWordWrap(True)
            sl.addWidget(name_lbl)

            btn_row = QHBoxLayout()
            btn_row.setSpacing(6)
            for text, icon_name, fn in (
                ("Copy", "copy", lambda _c=False, p=sp: self._on_copy(p)),
                ("Open", "folder", lambda _c=False, p=sp: self._on_open(p)),
                ("Backup", "backup", lambda _c=False, p=sp: self._on_backup(p)),
                ("Restore", "restore", lambda _c=False, p=sp: self._on_restore(p)),
            ):
                b = QPushButton(text)
                b.setObjectName("SmallBtn")
                b.setIcon(svg_icon(icon_name, 12))
                b.clicked.connect(fn)
                btn_row.addWidget(b)
            btn_row.addStretch()
            sl.addLayout(btn_row)
            self.children_layout.addWidget(sub_row)


class SaveFinderWindow(QMainWindow):
    """Main PySide6 window matching the modern dark desktop mockup."""

    # Thread-safe signals from background workers
    _sig_log = Signal(str, str)
    _sig_scan_done = Signal(list)
    _sig_profiles_loaded = Signal(list, list, object, list)
    _sig_progress = Signal(str, float)
    _sig_progress_reset = Signal()
    _sig_sync_watches = Signal()
    _sig_status_refresh = Signal()
    _sig_trigger_profiles_refresh = Signal(bool, bool)
    _sig_icon_ready = Signal(str, str)
    _sig_tray_notify = Signal(str, str)
    _sig_game_detect_results = Signal(str, list)
    _sig_drive_auth_prompt = Signal()
    _sig_update_check_done = Signal(object, bool, str)
    _sig_update_staged = Signal(str)
    _sig_restart_app = Signal()
    _sig_prelaunch_check_done = Signal(str, dict, object)
    _sig_launch_game_now = Signal(str, dict)
    _sig_refresh_badges = Signal()

    _GENERIC_SAVE_CONTAINER_NAMES = {
        "save", "saves", "savefile", "savefiles", "save data", "savedata",
        "savegame", "savegames", "saved games", "savedgames", "remote",
        "storage", "userdata", "cloud", "cloudsaves", "cloud saves", "data",
    }

    _PROFILE_VIEW_MODES: dict[str, dict] = {
        "Small List": {"mode": "list", "icon": (44, 22), "radius": 4, "grid": None, "spacing": 1},
        "Medium List": {"mode": "list", "icon": (82, 36), "radius": 5, "grid": None, "spacing": 2},
        "Medium Icons": {"mode": "icon", "icon": (116, 54), "radius": 6, "grid": (136, 92), "spacing": 6},
        "Large Icons": {"mode": "icon", "icon": (160, 74), "radius": 7, "grid": (182, 114), "spacing": 8},
    }

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Universal Game Save Finder & Backup")
        self.setWindowIcon(svg_icon("app_logo", 32))
        self.setMinimumSize(980, 660)

        # ---- State & Settings ----
        self._settings_path = os.path.join(get_app_dir(), APP_SETTINGS_FILE)
        self.discovered_paths: list[str] = []
        self._all_profile_info: list[dict] = []
        self._known_profile_names: list[str] = []
        self._cached_profile_info: list[dict] | None = None
        self._cached_app_folder_id: str | None = None
        self._profile_icon_cache: dict[tuple[str, int, int], QIcon] = {}
        self._icon_fetch_inflight: set[str] = set()
        self._profiles_refreshing = False

        saved_view_mode = load_setting(self._settings_path, APP_SETTINGS_PROFILE_VIEW_MODE, "Medium List")
        self.profile_view_mode: str = (
            saved_view_mode if saved_view_mode in self._PROFILE_VIEW_MODES else "Medium List"
        )
        saved_sort = load_setting(self._settings_path, APP_SETTINGS_PROFILE_SORT, "A-Z") or "A-Z"
        self.profile_sort_mode: str = (
            saved_sort if saved_sort in ("A-Z", "Recently Played", "Most Played") else "A-Z"
        )
        self._drive_connected = False
        self._drive_offline = False
        self._auth_prompt_shown = False
        self._last_offline_log_ts = 0.0
        self._last_backup_time: str | None = None
        self._quitting = False

        self.selected_profile_name: str | None = load_setting(self._settings_path, APP_SETTINGS_SELECTED_PROFILE)

        stored_backend = load_setting(
            self._settings_path,
            APP_SETTINGS_STORAGE_BACKEND,
            "Drive" if _drive_enabled() else "Local",
        ) or ("Drive" if _drive_enabled() else "Local")
        if str(stored_backend).lower() == "drive" and not _drive_enabled():
            stored_backend = "Local"
        self.storage_backend: str = "drive" if str(stored_backend).lower() == "drive" else "local"

        stored_local_root = load_setting(self._settings_path, APP_SETTINGS_LOCAL_ROOT)
        default_local_root = (
            os.path.normpath(stored_local_root)
            if stored_local_root and str(stored_local_root).strip()
            else os.path.join(get_app_dir(), "backups")
        )
        self.local_backups_root: str = localfs_backups_root(default_local_root, script_dir=get_app_dir())

        stored_temp_dir = load_setting(self._settings_path, APP_SETTINGS_TEMP_DIR, "")
        self.temp_dir: str | None = (
            os.path.normpath(stored_temp_dir.strip()) if stored_temp_dir and stored_temp_dir.strip() else None
        )

        self._auto_backup_enabled: bool = load_setting(self._settings_path, APP_SETTINGS_AUTO_BACKUP, "0") == "1"
        self.start_at_login: bool = load_setting(self._settings_path, APP_SETTINGS_START_AT_LOGIN, "0") == "1"
        self.clean_restore_enabled: bool = load_setting(self._settings_path, APP_SETTINGS_CLEAN_RESTORE, "0") == "1"
        self.ludusavi_enabled: bool = load_setting(self._settings_path, APP_SETTINGS_LUDUSAVI_ENABLED, "1") == "1"
        self.tray_notifications_enabled: bool = load_setting(self._settings_path, APP_SETTINGS_TRAY_NOTIFICATIONS, "1") == "1"
        self.close_to_tray: bool = load_setting(self._settings_path, APP_SETTINGS_CLOSE_TO_TRAY, "1") == "1"
        saved_cd = (load_setting(self._settings_path, APP_SETTINGS_AUTO_BACKUP_COOLDOWN, "300") or "300").strip().lower()
        self.auto_backup_cooldown: str = (
            saved_cd if saved_cd in ("10", "60", "120", "300", "600", "exit") else "300"
        )
        saved_detect = (load_setting(self._settings_path, APP_SETTINGS_GAME_DETECT_MODE, "notify") or "notify").lower()
        self.game_detect_mode: str = saved_detect if saved_detect in ("off", "notify", "auto") else "notify"
        try:
            raw_ret = int(load_setting(self._settings_path, APP_SETTINGS_RETENTION_COUNT, "5") or "5")
            self.backup_retention_count = max(1, min(100, raw_ret))
        except Exception:
            self.backup_retention_count = 5

        # Auto-backup / watchdog state
        self._auto_backup_state: dict[str, dict[str, object]] = {}
        self._auto_backup_in_progress: set[str] = set()
        self._restore_in_progress: set[str] = set()
        self._auto_backup_targets: dict[str, str] = {}
        self._missing_cloud_save_targets: dict[str, list[str]] = {}
        self._fresh_pc_protected_paths: set[str] = set()
        self._watch_observer = None
        self._watched_paths: dict[str, object] = {}
        self._dirty_paths: dict[str, float] = {}
        self._last_auto_backup_ts: dict[str, float] = {}
        self._dirty_lock = threading.Lock()
        self._auto_backup_debounce_s = 10.0

        # ---- Build UI ----
        self._build_menus()
        self._build_ui()
        self._setup_tray()
        self._connect_signals()
        self._restore_window_geometry()

        # ---- Timers ----
        self._dirty_timer = QTimer(self)
        self._dirty_timer.timeout.connect(self._auto_backup_tick)
        self._dirty_timer.start(2000 if Observer is not None else 30000)

        self._targets_timer = QTimer(self)
        self._targets_timer.timeout.connect(self._refresh_auto_backup_targets_if_enabled)
        self._targets_timer.start(1800000)  # 30 min idle refresh (manual/post-backup refreshes immediately)

        self._game_tracker = GameSessionTracker(
            on_game_exited=self._on_detected_game_exited,
            on_known_game_launched=self._on_known_game_launched,
            on_known_game_exited=self._on_known_game_exited,
        )
        self._game_detect_timer = QTimer(self)
        self._game_detect_timer.timeout.connect(self._poll_launched_games)
        self._game_detect_timer.start(5000)

        if self.start_at_login:
            try:
                set_start_at_login(True)
            except Exception:
                pass

        if Observer is None:
            self._append_log(
                "WARN",
                "[WARN] 'watchdog' not installed — auto-backup will use 30s polling. Install with: pip install watchdog\n",
            )

        self._append_log("INFO", "[READY] SaveFinder started.\n")
        self._update_status_bar()

        def _seed_exclusions_bg():
            try:
                added = seed_initial_exclusions_if_needed()
                if added > 0:
                    self.emit_log(
                        "INFO",
                        f"[GAME-DETECT] First run: auto-excluded {added} running background app(s) (editable in Settings -> Exclusions).\n",
                    )
            except Exception:
                pass

        threading.Thread(target=_seed_exclusions_bg, daemon=True).start()

        QTimer.singleShot(300, lambda: self.refresh_profiles_ui(full_rescan=True, interactive=False))
        QTimer.singleShot(1500, self._refresh_auto_backup_targets_if_enabled)
        QTimer.singleShot(4500, lambda: self.sync_library_metadata(silent=True))
        QTimer.singleShot(8000, lambda: self.check_for_updates_async(silent=True))

    # =========================================================================
    # UI CONSTRUCTION
    # =========================================================================

    def _build_menus(self):
        mb = self.menuBar()

        file_menu = mb.addMenu("File")
        act_browse = QAction("Browse Game Folder...", self)
        act_browse.triggered.connect(self.browse_folder)
        act_add_save = QAction("Add Save Folder...", self)
        act_add_save.triggered.connect(self.add_manual_save_folder)
        act_settings = QAction("Settings...", self)
        act_settings.triggered.connect(self.open_settings_dialog)
        act_exit = QAction("Exit", self)
        act_exit.triggered.connect(self._quit_completely)
        file_menu.addAction(act_browse)
        file_menu.addAction(act_add_save)
        file_menu.addSeparator()
        file_menu.addAction(act_settings)
        file_menu.addSeparator()
        file_menu.addAction(act_exit)

        view_menu = mb.addMenu("View")
        self.act_toggle_log = QAction("Show Console Log", self, checkable=True, checked=True)
        self.act_toggle_log.triggered.connect(lambda checked: self.log_card.setVisible(checked))
        self.act_toggle_results = QAction("Show Detected Save Locations", self, checkable=True, checked=True)
        self.act_toggle_results.triggered.connect(self._set_results_visible)
        view_menu.addAction(self.act_toggle_log)
        view_menu.addAction(self.act_toggle_results)

        tools_menu = mb.addMenu("Tools")
        act_refresh = QAction("Refresh Profiles", self)
        act_refresh.triggered.connect(lambda: self.refresh_profiles_ui(full_rescan=True))
        act_backup_all = QAction("Backup All Profiles", self)
        act_backup_all.triggered.connect(self.backup_all_profiles)
        act_restore_all = QAction("Restore All Profiles...", self)
        act_restore_all.triggered.connect(self.restore_all_profiles)
        act_import_zip = QAction("Import Save ZIP...", self)
        act_import_zip.triggered.connect(lambda: self.import_save_zip_ui(self.selected_profile_name))
        act_sync_meta = QAction("Sync Library Metadata", self)
        act_sync_meta.triggered.connect(lambda: self.sync_library_metadata(silent=False))
        act_storage = QAction("View Storage Root", self)
        act_storage.triggered.connect(self.view_storage_root)
        act_manifest = QAction("Update Ludusavi Manifest", self)
        act_manifest.triggered.connect(self._update_manifest_async)
        tools_menu.addAction(act_refresh)
        tools_menu.addAction(act_backup_all)
        tools_menu.addAction(act_restore_all)
        tools_menu.addSeparator()
        tools_menu.addAction(act_import_zip)
        tools_menu.addAction(act_sync_meta)
        tools_menu.addAction(act_storage)
        tools_menu.addSeparator()
        tools_menu.addAction(act_manifest)

        help_menu = mb.addMenu("Help")
        act_update = QAction("Check for Updates...", self)
        act_update.triggered.connect(lambda: self.check_for_updates_async(silent=False))
        act_about = QAction("About SaveFinder", self)
        act_about.triggered.connect(self._show_about)
        help_menu.addAction(act_update)
        help_menu.addSeparator()
        help_menu.addAction(act_about)

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main = QVBoxLayout(central)
        main.setContentsMargins(18, 12, 18, 10)
        main.setSpacing(10)

        # --- Header ---
        header = QHBoxLayout()
        header.setSpacing(12)

        logo_lbl = QLabel()
        logo_lbl.setPixmap(render_svg_pixmap("app_logo", 38))
        logo_lbl.setFixedSize(40, 40)
        header.addWidget(logo_lbl)

        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        title_lbl = QLabel("Universal Game Save Finder")
        title_lbl.setObjectName("TitleLabel")
        subtitle_lbl = QLabel("Scan a game root folder and manage save backups (Google Drive or Local)")
        subtitle_lbl.setObjectName("SubtitleLabel")
        title_col.addWidget(title_lbl)
        title_col.addWidget(subtitle_lbl)
        header.addLayout(title_col, 1)

        self.settings_btn = QPushButton("Settings...")
        self.settings_btn.setIcon(svg_icon("settings", 15))
        self.settings_btn.clicked.connect(self.open_settings_dialog)
        header.addWidget(self.settings_btn)
        main.addLayout(header)

        # --- Path Input Card ---
        input_card = QFrame()
        input_card.setObjectName("Card")
        input_lay = QHBoxLayout(input_card)
        input_lay.setContentsMargins(12, 10, 12, 10)
        input_lay.setSpacing(10)

        path_lbl = QLabel("Game Folder Path:")
        self.path_entry = _DropLineEdit()
        self.path_entry.setPlaceholderText(r"C:\Path\To\Game\Folder")
        self.path_entry.addAction(svg_icon("folder", 15), QLineEdit.TrailingPosition)

        self.browse_btn = QPushButton("Browse Folder...")
        self.browse_btn.setIcon(svg_icon("folder", 14))
        self.browse_btn.clicked.connect(self.browse_folder)

        input_lay.addWidget(path_lbl)
        input_lay.addWidget(self.path_entry, 1)
        input_lay.addWidget(self.browse_btn)
        main.addWidget(input_card)

        # --- Full-width Scan CTA ---
        self.scan_btn = QPushButton("  Scan for Saves")
        self.scan_btn.setObjectName("PrimaryBtn")
        self.scan_btn.setIcon(svg_icon("scan", 18))
        self.scan_btn.setMinimumHeight(40)
        self.scan_btn.clicked.connect(self.start_scan)
        main.addWidget(self.scan_btn)

        # --- Console Log Output Card ---
        self.log_card = QFrame()
        self.log_card.setObjectName("Card")
        log_lay = QVBoxLayout(self.log_card)
        log_lay.setContentsMargins(12, 10, 12, 10)
        log_lay.setSpacing(6)

        log_hdr = QHBoxLayout()
        term_ic = QLabel()
        term_ic.setPixmap(render_svg_pixmap("terminal", 16))
        log_title = QLabel("Console Log Output")
        log_title.setObjectName("SectionTitle")
        log_hdr.addWidget(term_ic)
        log_hdr.addWidget(log_title)
        log_hdr.addStretch()
        log_lay.addLayout(log_hdr)

        log_ctrl = QHBoxLayout()
        clear_btn = QPushButton("Clear Log")
        clear_btn.setObjectName("SmallBtn")
        clear_btn.setIcon(svg_icon("trash", 13))
        clear_btn.clicked.connect(self.clear_console)

        self.autoscroll_cb = QCheckBox("Auto-scroll")
        self.autoscroll_cb.setChecked(True)
        log_ctrl.addWidget(clear_btn)
        log_ctrl.addSpacing(6)
        log_ctrl.addWidget(self.autoscroll_cb)
        log_ctrl.addStretch()
        log_lay.addLayout(log_ctrl)

        self.console_output = QPlainTextEdit()
        self.console_output.setObjectName("ConsoleBox")
        self.console_output.setReadOnly(True)
        self.console_output.setMaximumBlockCount(1500)
        self.console_output.setFixedHeight(112)
        log_lay.addWidget(self.console_output)

        # Progress bar (hidden when idle)
        self.progress_widget = QWidget()
        prog_lay = QVBoxLayout(self.progress_widget)
        prog_lay.setContentsMargins(0, 2, 0, 0)
        prog_lay.setSpacing(3)
        self.progress_label = QLabel("")
        self.progress_label.setObjectName("MutedLabel")
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setTextVisible(False)
        prog_lay.addWidget(self.progress_label)
        prog_lay.addWidget(self.progress_bar)
        self.progress_widget.setVisible(False)
        log_lay.addWidget(self.progress_widget)

        main.addWidget(self.log_card)

        # --- Bottom Splitter: Detected Save Locations (left) | Profiles (right) ---
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setChildrenCollapsible(False)

        # Left Card: Detected Save Locations
        self.results_card = QFrame()
        self.results_card.setObjectName("Card")
        res_lay = QVBoxLayout(self.results_card)
        res_lay.setContentsMargins(12, 10, 12, 10)
        res_lay.setSpacing(8)

        res_title = QLabel("Detected Save Locations")
        res_title.setObjectName("SectionTitle")
        res_lay.addWidget(res_title)

        res_ctrl = QHBoxLayout()
        res_ctrl.setSpacing(6)
        self.results_toggle_btn = QPushButton("Hide Results")
        self.results_toggle_btn.setObjectName("SmallBtn")
        self.results_toggle_btn.setIcon(svg_icon("eye", 13))
        self.results_toggle_btn.clicked.connect(self._toggle_results_visibility)

        add_save_btn = QPushButton("Add Save Folder")
        add_save_btn.setObjectName("SmallBtn")
        add_save_btn.setIcon(svg_icon("plus", 13))
        add_save_btn.clicked.connect(self.add_manual_save_folder)

        res_ctrl.addWidget(self.results_toggle_btn)
        res_ctrl.addWidget(add_save_btn)
        res_ctrl.addStretch()
        res_lay.addLayout(res_ctrl)

        self.results_scroll = QScrollArea()
        self.results_scroll.setWidgetResizable(True)
        self.results_container = QWidget()
        self.results_list_layout = QVBoxLayout(self.results_container)
        self.results_list_layout.setContentsMargins(0, 0, 4, 0)
        self.results_list_layout.setSpacing(8)
        self.results_list_layout.addStretch()
        self.results_scroll.setWidget(self.results_container)
        res_lay.addWidget(self.results_scroll, 1)

        self.splitter.addWidget(self.results_card)

        # Right Card: Profiles
        self.profiles_card = QFrame()
        self.profiles_card.setObjectName("Card")
        prof_lay = QVBoxLayout(self.profiles_card)
        prof_lay.setContentsMargins(12, 10, 12, 10)
        prof_lay.setSpacing(8)

        prof_title = QLabel("Profiles")
        prof_title.setObjectName("SectionTitle")
        prof_lay.addWidget(prof_title)

        prof_ctrl = QHBoxLayout()
        prof_ctrl.setSpacing(6)

        play_btn = QPushButton("Play")
        play_btn.setObjectName("SmallBtn")
        play_btn.setIcon(svg_icon("play", 13))
        play_btn.setToolTip("Launch selected game (with pre-launch cloud save check)")
        play_btn.clicked.connect(self.play_selected_profile)

        refresh_btn = QPushButton("Refresh")
        refresh_btn.setObjectName("SmallBtn")
        refresh_btn.setIcon(svg_icon("refresh", 13))
        refresh_btn.clicked.connect(lambda: self.refresh_profiles_ui(full_rescan=True))

        add_prof_btn = QPushButton("Add")
        add_prof_btn.setObjectName("SmallBtn")
        add_prof_btn.setIcon(svg_icon("plus", 13))
        add_prof_btn.clicked.connect(self.add_profile_ui)

        del_prof_btn = QPushButton("Delete")
        del_prof_btn.setObjectName("SmallDangerBtn")
        del_prof_btn.setIcon(svg_icon("trash", 13))
        del_prof_btn.clicked.connect(self.delete_selected_profile_ui)

        open_prof_btn = QPushButton("Open Folder")
        open_prof_btn.setObjectName("SmallBtn")
        open_prof_btn.setIcon(svg_icon("folder", 13))
        open_prof_btn.clicked.connect(self._open_selected_profile_folder)

        self.auto_backup_cb = QCheckBox("Auto backup")
        self.auto_backup_cb.setChecked(self._auto_backup_enabled)
        self.auto_backup_cb.toggled.connect(self._on_auto_backup_toggled)

        prof_ctrl.addWidget(play_btn)
        prof_ctrl.addWidget(refresh_btn)
        prof_ctrl.addWidget(add_prof_btn)
        prof_ctrl.addWidget(del_prof_btn)
        prof_ctrl.addWidget(open_prof_btn)
        prof_ctrl.addSpacing(4)
        prof_ctrl.addWidget(self.auto_backup_cb)
        prof_ctrl.addStretch()
        prof_lay.addLayout(prof_ctrl)

        search_row = QHBoxLayout()
        search_row.setSpacing(6)

        self.profile_search_entry = QLineEdit()
        self.profile_search_entry.setPlaceholderText("Filter profiles...")
        self.profile_search_entry.addAction(svg_icon("search", 14), QLineEdit.LeadingPosition)
        self.profile_search_entry.textChanged.connect(self._render_filtered_profiles_list)

        self.sort_mode_combo = QComboBox()
        self.sort_mode_combo.addItems(["A-Z", "Recently Played", "Most Played"])
        self.sort_mode_combo.setCurrentText(self.profile_sort_mode)
        self.sort_mode_combo.setFixedWidth(128)
        self.sort_mode_combo.setToolTip("Sort profiles")
        self.sort_mode_combo.currentTextChanged.connect(self._on_profile_sort_changed)

        self.view_mode_combo = QComboBox()
        self.view_mode_combo.addItems(list(self._PROFILE_VIEW_MODES.keys()))
        self.view_mode_combo.setCurrentText(self.profile_view_mode)
        self.view_mode_combo.setFixedWidth(116)
        self.view_mode_combo.setToolTip("Profile view style")
        self.view_mode_combo.currentTextChanged.connect(self._on_profile_view_mode_changed)

        search_row.addWidget(self.profile_search_entry, 1)
        search_row.addWidget(self.sort_mode_combo)
        search_row.addWidget(self.view_mode_combo)
        prof_lay.addLayout(search_row)

        self.profiles_list = QListWidget()
        self.profiles_list.setMovement(QListView.Static)
        self.profiles_list.setResizeMode(QListView.Adjust)
        self.profiles_list.setWordWrap(True)
        self.profiles_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.profiles_list.customContextMenuRequested.connect(self._show_profile_context_menu)
        self.profiles_list.itemClicked.connect(self._on_profile_item_clicked)
        self.profiles_list.itemDoubleClicked.connect(self._on_profile_item_double_clicked)
        self._apply_profile_view_mode_style()
        prof_lay.addWidget(self.profiles_list, 3)

        backups_hdr = QLabel("Backups in Selected Profile")
        backups_hdr.setObjectName("SectionTitle")
        prof_lay.addWidget(backups_hdr)

        self.backups_frame = QFrame()
        self.backups_frame.setObjectName("SubCard")
        bf_lay = QVBoxLayout(self.backups_frame)
        bf_lay.setContentsMargins(6, 6, 6, 6)

        self.backups_scroll = QScrollArea()
        self.backups_scroll.setWidgetResizable(True)
        self.backups_container = QWidget()
        self.backups_list_layout = QVBoxLayout(self.backups_container)
        self.backups_list_layout.setContentsMargins(2, 2, 2, 2)
        self.backups_list_layout.setSpacing(6)
        self._render_empty_backups_label()
        self.backups_scroll.setWidget(self.backups_container)
        bf_lay.addWidget(self.backups_scroll)

        prof_lay.addWidget(self.backups_frame, 2)

        self.splitter.addWidget(self.profiles_card)
        self.splitter.setStretchFactor(0, 4)
        self.splitter.setStretchFactor(1, 6)
        main.addWidget(self.splitter, 1)

        # --- Status Bar ---
        self.status_label = QLabel("")
        self.statusBar().addWidget(self.status_label, 1)

    def _setup_tray(self):
        self._tray = QSystemTrayIcon(svg_icon("app_logo", 32), self)
        self._tray.setToolTip("SaveFinder")

        tray_menu = QMenu()
        act_open = QAction("Open SaveFinder", self)
        act_open.triggered.connect(self._restore_from_tray)

        self._tray_auto_act = QAction("Auto backup", self, checkable=True, checked=self._auto_backup_enabled)
        self._tray_auto_act.triggered.connect(lambda checked: self.auto_backup_cb.setChecked(checked))

        self._tray_login_act = QAction("Start at login", self, checkable=True, checked=self.start_at_login)
        self._tray_login_act.triggered.connect(self._on_tray_toggle_login)

        act_status = QAction("Status", self)
        act_status.triggered.connect(self._show_tray_status)

        act_quit = QAction("Exit", self)
        act_quit.triggered.connect(self._quit_completely)

        tray_menu.addAction(act_open)
        tray_menu.addSeparator()
        tray_menu.addAction(self._tray_auto_act)
        tray_menu.addAction(self._tray_login_act)
        tray_menu.addAction(act_status)
        tray_menu.addSeparator()
        tray_menu.addAction(act_quit)

        self._tray.setContextMenu(tray_menu)
        self._tray.activated.connect(self._on_tray_activated)
        self._tray.messageClicked.connect(self._restore_from_tray)
        self._tray.show()

    def _connect_signals(self):
        self._sig_log.connect(self._append_log)
        self._sig_scan_done.connect(self._on_scan_complete_ui)
        self._sig_profiles_loaded.connect(self._render_profiles_ui)
        self._sig_progress.connect(self._show_progress)
        self._sig_progress_reset.connect(self._reset_progress)
        self._sig_sync_watches.connect(self._sync_watches)
        self._sig_status_refresh.connect(self._update_status_bar)
        self._sig_trigger_profiles_refresh.connect(
            lambda prefer_local, full_rescan: self.refresh_profiles_ui(
                prefer_local_results=prefer_local, full_rescan=full_rescan
            )
        )
        self._sig_icon_ready.connect(self._on_profile_icon_ready)
        self._sig_tray_notify.connect(self._show_tray_notification)
        self._sig_game_detect_results.connect(self._handle_detected_game_results)
        self._sig_drive_auth_prompt.connect(self._prompt_drive_sign_in)
        self._sig_update_check_done.connect(self._on_update_check_done)
        self._sig_update_staged.connect(self._on_update_staged)
        self._sig_restart_app.connect(self._restart_self)
        self._sig_prelaunch_check_done.connect(self._on_prelaunch_check_done)
        self._sig_launch_game_now.connect(self._execute_game_launch)
        self._sig_refresh_badges.connect(self._render_filtered_profiles_list)

    # =========================================================================
    # LOGGING, PROGRESS & STATUS
    # =========================================================================

    def emit_log(self, level: str, message: str):
        """Thread-safe log emission."""
        self._sig_log.emit(level, message)

    def _append_log(self, level: str, message: str):
        ts = datetime.now().strftime("%H:%M:%S")
        color_map = {
            "INFO": "#d0d5df",
            "SUCCESS": "#4ade80",
            "WARN": "#fbbf24",
            "ERROR": "#f87171",
        }
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(color_map.get(level, "#d0d5df")))

        cursor = self.console_output.textCursor()
        cursor.movePosition(QTextCursor.End)
        cursor.insertText(f"[{ts}] {message.lstrip() if message.startswith(chr(10)) else message}", fmt)
        if not message.endswith("\n"):
            cursor.insertText("\n", fmt)

        if self.autoscroll_cb.isChecked():
            self.console_output.verticalScrollBar().setValue(
                self.console_output.verticalScrollBar().maximum()
            )

    def clear_console(self):
        self.console_output.clear()

    def _show_progress(self, label: str, fraction: float):
        pct = int(max(0.0, min(1.0, fraction)) * 100)
        self.progress_label.setText(f"{label} ({pct}%)")
        self.progress_bar.setValue(pct)
        self.progress_widget.setVisible(True)
        if self._tray.isVisible():
            self._tray.setToolTip(f"SaveFinder — {pct}% uploading")

    def _reset_progress(self):
        self.progress_bar.setValue(0)
        self.progress_label.setText("")
        self.progress_widget.setVisible(False)
        self._update_tray_tooltip()

    def _update_status_bar(self):
        if self.storage_backend == "drive":
            if self._drive_offline:
                storage_str = "Google Drive: Offline"
            elif self._drive_connected:
                storage_str = "Google Drive: Connected"
            else:
                storage_str = "Google Drive: Ready"
        else:
            storage_str = "Storage: Local"

        prof_count = len(self._all_profile_info)
        if self._auto_backup_enabled:
            if Observer is not None:
                watch_str = f"Auto-backup: Watching {len(self._watched_paths)} folder(s)"
            else:
                watch_str = f"Auto-backup: Polling {len(self._auto_backup_targets)} folder(s)"
        else:
            watch_str = "Auto-backup: Off"

        parts = [
            "Ready",
            storage_str,
            f"Saves: {prof_count} profile(s)",
            f"Keep last {self.backup_retention_count}",
            watch_str,
        ]
        if self._last_backup_time:
            parts.append(f"Last backup: {self._last_backup_time}")

        self.status_label.setText("  |  ".join(parts))
        self._update_tray_tooltip()

    def _update_tray_tooltip(self):
        auto_s = "On" if self._auto_backup_enabled else "Off"
        self._tray.setToolTip(f"SaveFinder — Auto-backup: {auto_s}")

    # =========================================================================
    # WINDOW GEOMETRY, TRAY & SETTINGS
    # =========================================================================

    def _restore_window_geometry(self):
        saved_geo = load_setting(self._settings_path, APP_SETTINGS_WINDOW_GEOMETRY)
        if saved_geo and "x" in saved_geo:
            try:
                # Parse Tk-style WxH+X+Y or WxH
                m = re.match(r"^(\d+)x(\d+)(?:\+(-?\d+)\+(-?\d+))?$", saved_geo.strip())
                if m:
                    w, h = int(m.group(1)), int(m.group(2))
                    self.resize(max(980, w), max(660, h))
                    if m.group(3) is not None and m.group(4) is not None:
                        self.move(int(m.group(3)), int(m.group(4)))
            except Exception:
                self.resize(1240, 760)
        else:
            self.resize(1240, 760)

        saved_split = load_setting(self._settings_path, APP_SETTINGS_PANEL_SPLIT)
        if saved_split and saved_split.isdigit():
            left_w = max(320, int(saved_split))
            QTimer.singleShot(50, lambda: self.splitter.setSizes([left_w, max(420, self.width() - left_w)]))

    def _save_window_state(self):
        try:
            geo = f"{self.width()}x{self.height()}+{self.x()}+{self.y()}"
            save_setting(self._settings_path, APP_SETTINGS_WINDOW_GEOMETRY, geo)
            sizes = self.splitter.sizes()
            if sizes and sizes[0] > 100:
                save_setting(self._settings_path, APP_SETTINGS_PANEL_SPLIT, str(sizes[0]))
        except Exception:
            pass

    def closeEvent(self, event):
        self._save_window_state()
        if self._quitting or not self.close_to_tray:
            self._quitting = True
            self._stop_watches()
            self._tray.hide()
            event.accept()
            QTimer.singleShot(0, QApplication.quit)
            return

        event.ignore()
        self._minimize_to_tray()

    def _minimize_to_tray(self):
        self.hide()
        self._tray.show()
        self._update_tray_tooltip()
        self._append_log("INFO", "[INFO] Minimized to system tray.\n")

    def _show_tray_notification(self, title: str, message: str):
        if not self.tray_notifications_enabled:
            return
        try:
            if self._tray.isVisible():
                self._tray.showMessage(title, message, QSystemTrayIcon.Information, 3500)
        except Exception:
            pass

    def _restore_from_tray(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.DoubleClick, QSystemTrayIcon.Trigger):
            self._restore_from_tray()

    def _on_tray_toggle_login(self, checked: bool):
        self.start_at_login = bool(checked)
        save_setting(self._settings_path, APP_SETTINGS_START_AT_LOGIN, "1" if self.start_at_login else "0")
        ok = set_start_at_login(self.start_at_login)
        if not ok:
            self._append_log("WARN", "[WARN] Could not update Windows start-at-login registry entry.\n")

    def _show_tray_status(self):
        QMessageBox.information(
            self,
            "SaveFinder Status",
            f"Profile: {self.selected_profile_name or '<none>'}\n"
            f"Storage: {self.storage_backend.title()}\n"
            f"Keep last: {self.backup_retention_count}\n"
            f"Auto backup: {'On' if self._auto_backup_enabled else 'Off'}\n"
            f"Watched folders: {len(self._watched_paths)}\n"
            f"Start at login: {'On' if self.start_at_login else 'Off'}",
        )

    def _quit_completely(self):
        self._quitting = True
        self._save_window_state()
        self._stop_watches()
        self._tray.hide()
        QApplication.quit()

    def open_settings_dialog(self):
        dlg = SettingsDialog(self)
        dlg.exec()

    def apply_settings(
        self,
        storage_backend: str,
        local_root: str,
        temp_dir: str,
        retention_count: int,
        clean_restore: bool,
        ludusavi_enabled: bool,
        start_at_login: bool,
        tray_notifications: bool = True,
        game_detect_mode: str = "notify",
        close_to_tray: bool = True,
        auto_backup_cooldown: str = "300",
    ):
        backend_changed = storage_backend.lower() != self.storage_backend
        new_local = localfs_backups_root(local_root or None, script_dir=get_app_dir())
        local_changed = os.path.normcase(new_local) != os.path.normcase(self.local_backups_root)

        self.local_backups_root = new_local
        save_setting(self._settings_path, APP_SETTINGS_LOCAL_ROOT, self.local_backups_root)

        if temp_dir:
            self.temp_dir = os.path.normpath(temp_dir)
            try:
                os.makedirs(self.temp_dir, exist_ok=True)
            except Exception:
                pass
            save_setting(self._settings_path, APP_SETTINGS_TEMP_DIR, self.temp_dir)
        else:
            self.temp_dir = None
            save_setting(self._settings_path, APP_SETTINGS_TEMP_DIR, "")

        self.backup_retention_count = max(1, min(100, int(retention_count)))
        save_setting(self._settings_path, APP_SETTINGS_RETENTION_COUNT, str(self.backup_retention_count))

        self.clean_restore_enabled = bool(clean_restore)
        save_setting(self._settings_path, APP_SETTINGS_CLEAN_RESTORE, "1" if self.clean_restore_enabled else "0")

        self.ludusavi_enabled = bool(ludusavi_enabled)
        save_setting(self._settings_path, APP_SETTINGS_LUDUSAVI_ENABLED, "1" if self.ludusavi_enabled else "0")

        self.tray_notifications_enabled = bool(tray_notifications)
        save_setting(self._settings_path, APP_SETTINGS_TRAY_NOTIFICATIONS, "1" if self.tray_notifications_enabled else "0")

        self.close_to_tray = bool(close_to_tray)
        save_setting(self._settings_path, APP_SETTINGS_CLOSE_TO_TRAY, "1" if self.close_to_tray else "0")

        cd_val = str(auto_backup_cooldown or "300").strip().lower()
        if cd_val in ("10", "60", "120", "300", "600", "exit"):
            self.auto_backup_cooldown = cd_val
            save_setting(self._settings_path, APP_SETTINGS_AUTO_BACKUP_COOLDOWN, self.auto_backup_cooldown)

        if game_detect_mode in ("off", "notify", "auto"):
            self.game_detect_mode = game_detect_mode
            save_setting(self._settings_path, APP_SETTINGS_GAME_DETECT_MODE, self.game_detect_mode)

        if bool(start_at_login) != self.start_at_login:
            self.start_at_login = bool(start_at_login)
            self._tray_login_act.setChecked(self.start_at_login)
            save_setting(self._settings_path, APP_SETTINGS_START_AT_LOGIN, "1" if self.start_at_login else "0")
            set_start_at_login(self.start_at_login)

        if backend_changed:
            self.storage_backend = "drive" if storage_backend.lower() == "drive" else "local"
            save_setting(self._settings_path, APP_SETTINGS_STORAGE_BACKEND, self.storage_backend)
            self._cached_profile_info = None
            self._cached_app_folder_id = None
            self._drive_connected = False
            self._auto_backup_targets = {}
            self._sync_watches()
            self.refresh_profiles_ui(full_rescan=True)
            if self._auto_backup_enabled:
                self._spawn_auto_backup_targets_scan()
        elif local_changed and self.storage_backend == "local":
            self._cached_profile_info = None
            self.refresh_profiles_ui(full_rescan=True)

        self._update_status_bar()
        self._append_log(
            "INFO",
            f"[INFO] Settings saved (backend={self.storage_backend}, keep_last={self.backup_retention_count}, "
            f"clean_restore={'on' if self.clean_restore_enabled else 'off'}, "
            f"ludusavi={'on' if self.ludusavi_enabled else 'off'}).\n",
        )

    def _active_temp_dir(self) -> str | None:
        td = self.temp_dir
        if not td:
            return None
        try:
            os.makedirs(td, exist_ok=True)
            return td
        except Exception:
            self.emit_log("WARN", f"[WARN] Temp folder not usable ('{td}'). Falling back to system default.\n")
            return None

    def _show_about(self):
        QMessageBox.about(
            self,
            "About SaveFinder",
            f"<b>Universal Game Save Finder &amp; Backup</b> (v{__version__})<br><br>"
            "Scans game directories (with Ludusavi manifest + emulator/heuristic detection) "
            "and manages deduplicated save backups on Google Drive or local disk.<br><br>"
            "Built with PySide6 (Qt 6).",
        )

    def check_for_updates_async(self, silent: bool = False):
        if not silent:
            self._append_log("INFO", f"[UPDATE] Checking GitHub Releases (current: v{__version__})...\n")

        def _worker():
            try:
                info = check_for_update(current_version=__version__)
                self._sig_update_check_done.emit(info, silent, "")
            except Exception as e:
                self._sig_update_check_done.emit(None, silent, str(e))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_update_check_done(self, info, silent: bool, error: str):
        if error:
            if not silent:
                self._append_log("WARN", f"[UPDATE] Could not check for updates: {error}\n")
                QMessageBox.warning(self, "Update Check Failed", f"Could not check for updates:\n{error}")
            return

        if not info:
            if not silent:
                self._append_log("SUCCESS", f"[UPDATE] You are on the latest version (v{__version__}).\n")
                QMessageBox.information(
                    self,
                    "Up to Date",
                    f"SaveFinder v{__version__} is already the latest version.",
                )
            return

        new_ver = info["version"]
        notes = (info.get("notes") or "").strip()
        preview = (notes[:360] + "...") if len(notes) > 360 else notes

        box = QMessageBox(self)
        box.setWindowTitle("Update Available")
        box.setIcon(QMessageBox.Information)
        box.setText(f"SaveFinder v{new_ver} is available! (Current: v{__version__})")
        if preview:
            box.setInformativeText(preview)

        is_frozen = getattr(sys, "frozen", False)
        if is_frozen and info.get("download_url"):
            btn_install = box.addButton("Download && Install", QMessageBox.AcceptRole)
            btn_web = box.addButton("View on GitHub", QMessageBox.ActionRole)
        elif not is_frozen:
            btn_install = box.addButton("Git Pull Update", QMessageBox.AcceptRole)
            btn_web = box.addButton("View on GitHub", QMessageBox.ActionRole)
        else:
            btn_install = None
            btn_web = box.addButton("Open Download Page", QMessageBox.AcceptRole)

        box.addButton("Later", QMessageBox.RejectRole)
        if btn_install is not None:
            box.setDefaultButton(btn_install)
        box.exec()

        clicked = box.clickedButton()
        if clicked == btn_web:
            webbrowser.open(info["html_url"])
        elif btn_install is not None and clicked == btn_install:
            if is_frozen:
                self._start_frozen_update(info["download_url"], new_ver)
            else:
                self._start_source_git_pull()

    def _start_frozen_update(self, download_url: str, new_ver: str):
        self._append_log("INFO", f"[UPDATE] Downloading SaveFinder v{new_ver}...\n")
        self._sig_progress.emit(f"Downloading SaveFinder v{new_ver}...", 0.05)

        def _worker():
            try:
                bat_path = download_and_stage_frozen_update(
                    download_url,
                    progress_callback=lambda lbl, frac: self._sig_progress.emit(lbl, frac),
                )
                self._sig_update_staged.emit(bat_path)
            except Exception as e:
                self.emit_log("ERROR", f"[UPDATE] Failed to download update: {e}\n")
                self._sig_progress_reset.emit()

        threading.Thread(target=_worker, daemon=True).start()

    def _release_single_instance_lock(self):
        srv = getattr(self, "_ipc_server", None)
        if srv is not None:
            try:
                srv.close()
            except Exception:
                pass
        try:
            QLocalServer.removeServer(_SINGLE_INSTANCE_SERVER_NAME)
        except Exception:
            pass

    def _on_update_staged(self, bat_path: str):
        self._reset_progress()
        self._append_log("SUCCESS", "[UPDATE] Update ready — restarting SaveFinder...\n")
        self._save_window_state()
        self._quitting = True
        self._stop_watches()
        self._tray.hide()
        self._release_single_instance_lock()
        launch_updater_script(bat_path)
        QTimer.singleShot(100, QApplication.quit)

    def _restart_self(self):
        """Cleanly relaunch SaveFinder (used after a source-mode git pull update)."""
        self._append_log("SUCCESS", "[UPDATE] Restarting SaveFinder to apply update...\n")
        self._save_window_state()
        self._quitting = True
        self._stop_watches()
        self._tray.hide()
        self._release_single_instance_lock()

        try:
            extra_args = [a for a in sys.argv[1:] if a != "--minimized"]
            if getattr(sys, "frozen", False):
                cmd = [os.path.abspath(sys.executable)] + extra_args
                cwd = get_app_dir()
            else:
                py_exe = _resolve_windowless_python(os.path.abspath(sys.executable))
                entry_script = os.path.abspath(sys.argv[0])
                cmd = [py_exe, entry_script] + extra_args
                cwd = os.path.dirname(entry_script) or None

            creationflags = 0
            if os.name == "nt":
                creationflags = (
                    getattr(subprocess, "DETACHED_PROCESS", 0)
                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                )
            subprocess.Popen(cmd, cwd=cwd, creationflags=creationflags, close_fds=True)
        except Exception as e:
            self._append_log("ERROR", f"[UPDATE] Could not relaunch automatically: {e}\n")
            self._quitting = False
            self._tray.show()
            return

        QTimer.singleShot(100, QApplication.quit)

    def _start_source_git_pull(self):
        repo_dir = os.path.abspath(os.path.join(get_app_dir(), ".."))
        self._append_log("INFO", "[UPDATE] Running git pull...\n")

        def _worker():
            ok, out = run_git_pull_update(repo_dir)
            if ok:
                self.emit_log("SUCCESS", f"[UPDATE] git pull succeeded:\n{out}\n")
                self._sig_restart_app.emit()
            else:
                self.emit_log("ERROR", f"[UPDATE] git pull failed:\n{out}\n")

        threading.Thread(target=_worker, daemon=True).start()

    # =========================================================================
    # RESULTS PANEL & SCANNING
    # =========================================================================

    def browse_folder(self):
        sel = QFileDialog.getExistingDirectory(self, "Select Game Root Folder", self.path_entry.text())
        if sel:
            self.path_entry.setText(os.path.normpath(sel))

    def add_manual_save_folder(self):
        sel = QFileDialog.getExistingDirectory(self, "Select Save Folder to Add")
        if not sel:
            return
        norm_path = os.path.normpath(sel)
        if not os.path.isdir(norm_path):
            self._append_log("ERROR", f"[ERROR] Not a valid directory: {norm_path}\n")
            return
        updated = list(dict.fromkeys([norm_path] + list(self.discovered_paths)))
        self._show_results_for_paths(updated)
        self._append_log("INFO", f"[INFO] Added save folder manually: {norm_path}\n")

    def _toggle_results_visibility(self):
        visible = not self.results_scroll.isVisible()
        self._set_results_visible(visible)

    def _set_results_visible(self, visible: bool):
        self.results_scroll.setVisible(visible)
        self.results_toggle_btn.setText("Hide Results" if visible else "Show Results")
        self.act_toggle_results.setChecked(visible)

    def _clear_results_widgets(self):
        while self.results_list_layout.count() > 0:
            item = self.results_list_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _show_results_for_paths(self, paths: list[str]):
        self.discovered_paths = list(dict.fromkeys([p for p in (paths or []) if p]))
        self._clear_results_widgets()

        if not self.discovered_paths:
            lbl = QLabel("No save locations detected yet.")
            lbl.setObjectName("MutedLabel")
            self.results_list_layout.addWidget(lbl)
            self.results_list_layout.addStretch()
            return

        for p in self.discovered_paths:
            card = _SaveLocationCard(
                root_path=p,
                on_copy=self._copy_path,
                on_open=self._open_in_explorer,
                on_backup=self.start_backup,
                on_restore=self.start_restore,
                on_double_click_restore=self._on_label_double_click_restore,
            )
            self.results_list_layout.addWidget(card)
        self.results_list_layout.addStretch()

    def _copy_path(self, path: str):
        QApplication.clipboard().setText(path)
        self._append_log("INFO", f"[INFO] Copied path: {path}\n")

    def _open_in_explorer(self, path: str):
        try:
            subprocess.Popen(["explorer", os.path.normpath(path)])
        except Exception:
            pass

    def start_scan(self):
        target_dir = self.path_entry.text().strip()
        if not target_dir:
            self.clear_console()
            self._append_log("ERROR", "[ERROR] Please provide a valid game directory path first.\n")
            return

        self.clear_console()
        self.scan_btn.setEnabled(False)
        self.scan_btn.setText("  Searching...")

        def _log_worker(msg: str):
            self.emit_log(_classify_log_level(msg), msg)

        def _done_worker(paths: list[str]):
            self._sig_scan_done.emit(list(paths or []))

        threading.Thread(
            target=run_save_finder,
            args=(target_dir, _log_worker, _done_worker),
            kwargs={"use_ludusavi": self.ludusavi_enabled},
            daemon=True,
        ).start()

    def _on_scan_complete_ui(self, paths: list[str]):
        self.scan_btn.setEnabled(True)
        self.scan_btn.setText("  Scan for Saves")
        self._show_results_for_paths(paths)

        if self.discovered_paths:
            self._append_log("SUCCESS", "[READY] Scan finished. Save locations verified.\n")
            candidate = self._default_backup_profile_name(
                self.discovered_paths[0],
                candidate_paths=self.discovered_paths,
            )
            if candidate:
                if candidate != (self.selected_profile_name or ""):
                    self.selected_profile_name = candidate
                    save_setting(self._settings_path, APP_SETTINGS_SELECTED_PROFILE, candidate)
                    self._append_log("INFO", f"[INFO] Auto-selected profile: {candidate}\n")

                profile_to_ensure = self.selected_profile_name or candidate

                scanned_dir = self.path_entry.text().strip()
                if scanned_dir and os.path.isdir(scanned_dir):
                    best_exe = find_best_game_exe(scanned_dir)
                    if best_exe:
                        self._sync_exe_launcher_if_needed(profile_to_ensure, best_exe)

                def _ensure_profile():
                    try:
                        if self.storage_backend == "drive" and _drive_enabled():
                            creds = drive_get_credentials()
                            service = drive_get_service(creds)
                            app_id = drive_get_or_create_app_folder(service)
                            drive_get_or_create_profile_folder(service, app_id, profile_to_ensure)
                        else:
                            localfs_get_or_create_profile_folder(self.local_backups_root, profile_to_ensure)
                        self._sig_trigger_profiles_refresh.emit(True, True)
                    except Exception as e:
                        self.emit_log("ERROR", f"[ERROR] Auto-create profile failed: {e}\n")

                threading.Thread(target=_ensure_profile, daemon=True).start()
        else:
            self._append_log("WARN", "[FINISHED] Scan completed with no locations found.\n")

        if self._auto_backup_enabled:
            self._spawn_auto_backup_targets_scan()

    # =========================================================================
    # PROFILE NAMING HELPERS
    # =========================================================================

    def _detected_save_root_name(self, root_path: str) -> str:
        return os.path.basename(os.path.normpath(root_path))

    def _derive_profile_name_from_path(self, path: str | None) -> str | None:
        candidate = (path or "").strip()
        if not candidate:
            return None
        candidate = os.path.basename(os.path.normpath(candidate))
        cleaned = re.sub(r"[\\/]+", " ", candidate).strip(" ._- ")
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        if cleaned:
            cleaned = strip_game_version_tags(cleaned)
            cleaned = re.sub(r"\s+", " ", cleaned).strip(" ._- ")
        if cleaned and cleaned.lower() in self._GENERIC_SAVE_CONTAINER_NAMES:
            return None
        return cleaned or None

    @staticmethod
    def _normalize_profile_name_for_match(name: str) -> str:
        return re.sub(r"[^a-z0-9]+", "", name.lower())

    def _match_existing_profile_name(self, name: str) -> str:
        return _match_profile_name_smart(name, self._known_profile_names)

    def _sync_exe_launcher_if_needed(self, profile_name: str, exe_path: str):
        """Link a game's .exe or update it if the user installed a newer version in a new folder."""
        if not profile_name or not exe_path or not os.path.isfile(exe_path):
            return
        try:
            existing = get_launcher(profile_name)
            norm_new = os.path.normcase(os.path.abspath(exe_path))
            if existing is None:
                entry = set_exe_launcher(profile_name, exe_path)
                self._append_log("INFO", f"[INFO] Linked executable for '{profile_name}': {entry['label']}\n")
            elif existing.get("type") == "exe":
                norm_old = os.path.normcase(os.path.abspath(str(existing.get("target") or "")))
                if norm_old != norm_new:
                    entry = set_exe_launcher(profile_name, exe_path)
                    self._append_log(
                        "INFO",
                        f"[INFO] Updated executable for '{profile_name}' to new version: {entry['label']}\n",
                    )
        except Exception:
            pass

    def _default_backup_profile_name(
        self,
        root_path: str | None = None,
        candidate_paths: list[str] | None = None,
    ) -> str:
        # 1. Strongest signal: if any detected save folder is already tracked by an
        #    existing profile, reuse that profile regardless of game folder naming.
        paths_to_check: list[str] = []
        if root_path:
            paths_to_check.append(root_path)
        if candidate_paths:
            for p in candidate_paths:
                if p and p not in paths_to_check:
                    paths_to_check.append(p)
        by_save = _match_profile_by_save_paths(paths_to_check, self._auto_backup_targets)
        if by_save:
            return by_save

        # 2. Match by derived game/folder name (exact or version-agnostic)
        for candidate in [self.path_entry.text().strip(), root_path]:
            name = self._derive_profile_name_from_path(candidate)
            if name:
                return self._match_existing_profile_name(name)
        if root_path:
            current = os.path.dirname(os.path.normpath(root_path))
            for _ in range(4):
                if not current:
                    break
                name = self._derive_profile_name_from_path(current)
                if name:
                    return self._match_existing_profile_name(name)
                parent = os.path.dirname(current)
                if not parent or parent == current:
                    break
                current = parent
        fallback = self._detected_save_root_name(root_path) if root_path else "Default"
        return self._match_existing_profile_name(fallback)

    # =========================================================================
    # PROFILES & BACKUPS LISTING
    # =========================================================================

    def _list_profile_backups_grouped(self, service, profile_id):
        if self.storage_backend == "drive":
            backups = drive_list_profile_backups(service, profile_id, save_root=None, limit=200)
        else:
            backups = localfs_list_profile_backups(profile_id, save_root=None, limit=200)
        backups = backups or []
        managed: dict[str, list[dict]] = {}
        for b in backups:
            sr = parse_zip_name_for_fields(b.get("name", "")).get("save_root")
            if sr:
                managed.setdefault(sr, []).append(b)
        return backups, managed

    def _read_backup_manifest_path(
        self,
        service,
        backup_file_id: str,
        fallback_save_root: str | None = None,
        app_properties: dict | None = None,
    ) -> str | None:
        if isinstance(app_properties, dict) and app_properties.get("original_save_path"):
            return normalize_save_path_for_current_user(str(app_properties["original_save_path"]))
        is_local = backup_file_id and os.path.exists(str(backup_file_id))
        if service is not None and not is_local:
            fast_path = drive_get_app_property(service, backup_file_id, "original_save_path")
            if fast_path:
                return normalize_save_path_for_current_user(str(fast_path))
        try:
            with tempfile.NamedTemporaryFile(suffix=".zip", delete=False, dir=self._active_temp_dir()) as tmp:
                tmp_path = tmp.name
            try:
                if is_local:
                    shutil.copy2(str(backup_file_id), tmp_path)
                else:
                    drive_download_file(service, file_id=backup_file_id, dest_path=tmp_path)
                with zipfile.ZipFile(tmp_path, "r") as zf:
                    manifest = json.loads(zf.read(GOOGLE_DRIVE_MANIFEST_NAME).decode("utf-8"))
                orig = manifest.get("original_save_path")
                if orig:
                    return normalize_save_path_for_current_user(str(orig))
            finally:
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass
        except Exception:
            pass
        return fallback_save_root

    def _log_offline_throttled(self, context: str):
        now = time.time()
        self._drive_offline = True
        self._drive_connected = False
        self._sig_status_refresh.emit()
        if now - self._last_offline_log_ts >= 60.0:
            self._last_offline_log_ts = now
            self.emit_log("WARN", f"[DRIVE] Offline — skipping {context} until internet is available.\n")

    def refresh_profiles_ui(self, prefer_local_results: bool = False, full_rescan: bool = True, interactive: bool = True):
        if self._profiles_refreshing:
            return
        if self.storage_backend == "drive" and not _drive_enabled():
            self._append_log("WARN", "[DRIVE] Profiles unavailable: Drive backend not installed.\n")
            return

        self._profiles_refreshing = True

        def _worker():
            try:
                service = None
                app_folder_id = None
                use_cached = not full_rescan and self._cached_profile_info is not None

                if self.storage_backend == "drive":
                    self._sig_progress.emit("Connecting to Google Drive...", 0.08)
                    creds = drive_get_credentials(interactive=interactive)
                    service = drive_get_service(creds)
                    app_folder_id = self._cached_app_folder_id
                    if not app_folder_id:
                        app_folder_id = drive_get_or_create_app_folder(service)
                        self._cached_app_folder_id = app_folder_id
                    self._drive_connected = True
                    self._drive_offline = False

                if use_cached:
                    profile_info = list(self._cached_profile_info or [])
                else:
                    if self.storage_backend == "drive":
                        self._sig_progress.emit("Fetching profiles...", 0.35)
                        profiles = drive_list_profiles(service, app_folder_id)
                    else:
                        profiles = localfs_list_profiles(self.local_backups_root)

                    profile_info = []
                    for pr in profiles:
                        if self.storage_backend == "drive":
                            bks = drive_list_profile_backups(service, pr["id"], save_root=None, limit=200)
                        else:
                            bks = localfs_list_profile_backups(pr["id"], save_root=None, limit=200)
                        profile_info.append({"name": pr["name"], "id": pr["id"], "count": len(bks)})
                    profile_info.sort(key=lambda x: x["name"].lower())
                    self._cached_profile_info = profile_info

                selected = self.selected_profile_name
                if not selected and profile_info:
                    non_empty = next((p for p in profile_info if p.get("count", 0) > 0), None)
                    if non_empty:
                        selected = non_empty["name"]
                        self.selected_profile_name = selected
                        save_setting(self._settings_path, APP_SETTINGS_SELECTED_PROFILE, selected)

                managed: dict[str, list[dict]] = {}
                profile_result_paths: list[str] = []
                selected_backups: list[dict] = []

                if selected:
                    sel = next((x for x in profile_info if x["name"] == selected), None)
                    if sel:
                        selected_backups, managed = self._list_profile_backups_grouped(service, sel["id"])
                        for sr, files in managed.items():
                            newest = _pick_newest_by_modifiedTime(files)
                            if newest:
                                resolved = self._read_backup_manifest_path(service, newest.get("id"), fallback_save_root=sr)
                                if resolved:
                                    profile_result_paths.append(resolved)

                managed_games = sorted(
                    [{"save_root": sr, "newest": _pick_newest_by_modifiedTime(f), "count": len(f)} for sr, f in managed.items()],
                    key=lambda x: x["save_root"].lower(),
                )
                profile_result_paths = list(dict.fromkeys(profile_result_paths))
                to_pass = None if (prefer_local_results and not profile_result_paths) else profile_result_paths

                self._sig_profiles_loaded.emit(profile_info, managed_games, to_pass, selected_backups)
            except DriveOfflineError:
                self._log_offline_throttled("profile sync")
            except DriveAuthRequiredError as e:
                self.emit_log("WARN", f"[DRIVE] {e}\n")
                self._sig_drive_auth_prompt.emit()
            except Exception as e:
                self.emit_log("ERROR", f"[ERROR] Profiles refresh failed: {e}\n")
            finally:
                self._profiles_refreshing = False
                self._sig_progress_reset.emit()

        threading.Thread(target=_worker, daemon=True).start()

    def _prompt_drive_sign_in(self):
        """Show a one-time welcome prompt when Drive mode has no token.json yet."""
        if self._auth_prompt_shown or self.storage_backend != "drive":
            return
        self._auth_prompt_shown = True

        box = QMessageBox(self)
        box.setWindowTitle("Connect to Google Drive")
        box.setIcon(QMessageBox.Question)
        box.setText("SaveFinder is not signed in to Google Drive yet.")
        box.setInformativeText(
            "Sign in with your Google account now to enable cloud save backups, "
            "or switch to Local storage."
        )
        btn_signin = box.addButton("Sign In Now", QMessageBox.AcceptRole)
        btn_local = box.addButton("Use Local Storage", QMessageBox.ActionRole)
        box.addButton("Later", QMessageBox.RejectRole)
        box.setDefaultButton(btn_signin)
        box.exec()

        clicked = box.clickedButton()
        if clicked == btn_signin:
            self.refresh_profiles_ui(full_rescan=True, interactive=True)
        elif clicked == btn_local:
            self.storage_backend = "local"
            save_setting(self._settings_path, APP_SETTINGS_STORAGE_BACKEND, "local")
            self._cached_profile_info = None
            self._cached_app_folder_id = None
            self._drive_connected = False
            self._drive_offline = False
            self._update_status_bar()
            self.refresh_profiles_ui(full_rescan=True)
            self._append_log("INFO", "[INFO] Switched storage backend to Local.\n")

    def _render_profiles_ui(self, profile_info: list, managed_games: list, result_paths, selected_backups: list):
        self._all_profile_info = profile_info or []
        self._known_profile_names = [pr["name"] for pr in self._all_profile_info if pr.get("name")]
        self._render_filtered_profiles_list()

        if result_paths is not None:
            if result_paths:
                self._show_results_for_paths(result_paths)
            elif not self.discovered_paths:
                self._show_results_for_paths([])

        self._render_backups_list(selected_backups or [])
        self._update_status_bar()

    def _current_icon_spec(self) -> tuple[int, int, int]:
        spec = self._PROFILE_VIEW_MODES.get(self.profile_view_mode, self._PROFILE_VIEW_MODES["Medium List"])
        w, h = spec["icon"]
        return w, h, spec["radius"]

    def _apply_profile_view_mode_style(self):
        spec = self._PROFILE_VIEW_MODES.get(self.profile_view_mode, self._PROFILE_VIEW_MODES["Medium List"])
        w, h = spec["icon"]
        self.profiles_list.setIconSize(QSize(w, h))
        self.profiles_list.setSpacing(spec["spacing"])
        if spec["mode"] == "icon":
            self.profiles_list.setViewMode(QListView.IconMode)
            self.profiles_list.setFlow(QListView.LeftToRight)
            self.profiles_list.setWrapping(True)
            gw, gh = spec["grid"]
            self.profiles_list.setGridSize(QSize(gw, gh))
        else:
            self.profiles_list.setViewMode(QListView.ListMode)
            self.profiles_list.setFlow(QListView.TopToBottom)
            self.profiles_list.setWrapping(False)
            self.profiles_list.setGridSize(QSize())

    def _on_profile_view_mode_changed(self, mode: str):
        if mode not in self._PROFILE_VIEW_MODES:
            return
        self.profile_view_mode = mode
        save_setting(self._settings_path, APP_SETTINGS_PROFILE_VIEW_MODE, mode)
        self._apply_profile_view_mode_style()
        self._render_filtered_profiles_list()

    def _get_profile_icon(self, profile_name: str) -> tuple[QIcon, bool]:
        """Return (QIcon, needs_fetch) for a profile name at the current view size."""
        w, h, radius = self._current_icon_spec()
        cache_key = (profile_name, w, h)
        if cache_key in self._profile_icon_cache:
            return self._profile_icon_cache[cache_key], False

        cached_path = get_cached_icon_path(profile_name)
        if cached_path:
            ic = make_rounded_thumbnail_icon(cached_path, width=w, height=h, radius=radius)
            if ic is not None:
                self._profile_icon_cache[cache_key] = ic
                return ic, False

        fallback = svg_icon("save_badge", width=w, height=h)
        return fallback, True

    def _fetch_missing_profile_icons(self, names: list[str]):
        to_fetch = [n for n in names if n not in self._icon_fetch_inflight]
        if not to_fetch:
            return
        for n in to_fetch:
            self._icon_fetch_inflight.add(n)

        def _worker():
            for n in to_fetch:
                try:
                    path = fetch_profile_icon(n)
                    if path:
                        self._sig_icon_ready.emit(n, path)
                finally:
                    self._icon_fetch_inflight.discard(n)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_profile_icon_ready(self, profile_name: str, image_path: str):
        w, h, radius = self._current_icon_spec()
        ic = make_rounded_thumbnail_icon(image_path, width=w, height=h, radius=radius)
        if ic is None:
            return
        self._profile_icon_cache[(profile_name, w, h)] = ic
        badge_color, _status = self._get_profile_sync_status(profile_name)
        badged = apply_status_badge(ic, w, h, badge_color)
        for i in range(self.profiles_list.count()):
            item = self.profiles_list.item(i)
            if item is not None and item.data(Qt.UserRole) == profile_name:
                item.setIcon(badged)

    def _on_profile_sort_changed(self, sort_mode: str):
        if sort_mode not in ("A-Z", "Recently Played", "Most Played"):
            return
        self.profile_sort_mode = sort_mode
        save_setting(self._settings_path, APP_SETTINGS_PROFILE_SORT, sort_mode)
        self._render_filtered_profiles_list()

    def _get_profile_sync_status(self, profile_name: str) -> tuple[str | None, str]:
        """Return (hex_badge_color, human_status_text) for a profile card."""
        if self._drive_offline and self.storage_backend == "drive":
            return "#94a3b8", "Offline"
        prof_paths = [p for p, pr in self._auto_backup_targets.items() if pr == profile_name]
        missing_paths = self._missing_cloud_save_targets.get(profile_name) or []
        for mp in missing_paths:
            if os.path.normcase(os.path.abspath(mp)) in self._fresh_pc_protected_paths:
                return "#f87171", "Protected (Auto-Backup paused)"
        for pp in prof_paths:
            if os.path.normcase(os.path.abspath(pp)) in self._fresh_pc_protected_paths:
                return "#f87171", "Protected (Auto-Backup paused)"
        with self._dirty_lock:
            dirty_set = set(self._dirty_paths.keys())
        if any(pp in dirty_set for pp in prof_paths):
            return "#fbbf24", "Pending backup (waiting on cooldown)"
        if prof_paths:
            return "#4ade80", "Synced"
        if missing_paths:
            return "#60a5fa", "Cloud only (not on this PC yet)"
        return None, ""

    def _render_filtered_profiles_list(self):
        query = self.profile_search_entry.text().strip().lower()
        is_grid = self._PROFILE_VIEW_MODES.get(self.profile_view_mode, {}).get("mode") == "icon"
        w, h, _radius = self._current_icon_spec()
        meta = load_meta()
        self.profiles_list.clear()

        entries = list(self._all_profile_info)
        if self.profile_sort_mode == "Recently Played":
            entries.sort(
                key=lambda pr: (-get_playtime_info(pr["name"], meta)["last_played"], pr["name"].lower())
            )
        elif self.profile_sort_mode == "Most Played":
            entries.sort(
                key=lambda pr: (-get_playtime_info(pr["name"], meta)["seconds"], pr["name"].lower())
            )
        else:
            entries.sort(key=lambda pr: pr["name"].lower())

        missing_icons: list[str] = []
        for pr in entries:
            name = pr["name"]
            if query and query not in name.lower():
                continue
            count = pr.get("count", 0)
            base_icon, needs_fetch = self._get_profile_icon(name)
            if needs_fetch:
                missing_icons.append(name)
            badge_color, status_text = self._get_profile_sync_status(name)
            icon = apply_status_badge(base_icon, w, h, badge_color)
            label_text = f"{name} ({count})" if is_grid else f" {name} ({count})"
            item = QListWidgetItem(icon, label_text)
            item.setData(Qt.UserRole, name)

            pt = get_playtime_info(name, meta)
            tip_lines = [f"{name} ({count} backup{'s' if count != 1 else ''})"]
            if status_text:
                tip_lines.append(f"Status: {status_text}")
            pt_str = format_playtime(pt["seconds"])
            lp_str = format_last_played(pt["last_played"])
            if pt_str:
                tip_lines.append(f"Playtime: {pt_str}")
            if lp_str:
                tip_lines.append(f"Last played: {lp_str}")
            item.setToolTip("\n".join(tip_lines))

            if is_grid:
                item.setTextAlignment(Qt.AlignHCenter | Qt.AlignTop)
            self.profiles_list.addItem(item)
            if name == self.selected_profile_name:
                self.profiles_list.setCurrentItem(item)

        if missing_icons:
            self._fetch_missing_profile_icons(missing_icons)

    def _on_profile_item_clicked(self, item: QListWidgetItem):
        name = item.data(Qt.UserRole)
        if not name:
            return
        self.selected_profile_name = name
        save_setting(self._settings_path, APP_SETTINGS_SELECTED_PROFILE, name)
        self.refresh_profiles_ui(full_rescan=False)

    def _on_profile_item_double_clicked(self, item: QListWidgetItem):
        name = item.data(Qt.UserRole)
        if not name:
            return
        self.selected_profile_name = name
        save_setting(self._settings_path, APP_SETTINGS_SELECTED_PROFILE, name)
        self.play_profile(name)

    def _find_save_paths_for_profile(self, profile_name: str) -> list[str]:
        paths = [p for p, pr in self._auto_backup_targets.items() if pr == profile_name and os.path.isdir(p)]
        if not paths and profile_name == self.selected_profile_name:
            paths = [p for p in self.discovered_paths if os.path.isdir(p)]
        return list(dict.fromkeys(paths))

    def _show_profile_context_menu(self, pos):
        item = self.profiles_list.itemAt(pos)
        if item is None:
            return
        profile_name = item.data(Qt.UserRole)
        if not profile_name:
            return

        self.profiles_list.setCurrentItem(item)
        if profile_name != self.selected_profile_name:
            self.selected_profile_name = profile_name
            save_setting(self._settings_path, APP_SETTINGS_SELECTED_PROFILE, profile_name)
            self.refresh_profiles_ui(full_rescan=False)

        menu = QMenu(self)
        act_play = menu.addAction(svg_icon("play", 14), "Play Game")
        menu.addSeparator()
        act_backup = menu.addAction(svg_icon("backup", 14), "Backup Now")
        act_restore = menu.addAction(svg_icon("restore", 14), "Restore Latest")
        act_open_save = menu.addAction(svg_icon("folder", 14), "Open Save Folder")
        act_open_prof = menu.addAction(svg_icon("folder", 14), "Open Profile in Storage")
        act_steam = menu.addAction(svg_icon("steam", 14), "Open Steam Page")
        act_news = menu.addAction(svg_icon("news", 14), "Check Patch Notes...")
        menu.addSeparator()
        act_export = menu.addAction(svg_icon("download", 14), "Export Latest Save ZIP...")
        act_import = menu.addAction(svg_icon("backup", 14), "Import Save ZIP...")
        menu.addSeparator()
        act_icon = menu.addAction(svg_icon("settings", 14), "Change Cover...")
        act_set_exe = menu.addAction(svg_icon("folder", 14), "Set Game Executable...")
        act_rename = menu.addAction(svg_icon("edit", 14), "Rename Profile...")
        menu.addSeparator()
        act_delete = menu.addAction(svg_icon("trash", 14), "Delete Profile")

        chosen = menu.exec(self.profiles_list.viewport().mapToGlobal(pos))
        if chosen == act_play:
            self.play_profile(profile_name)
        elif chosen == act_backup:
            self._backup_profile_now(profile_name)
        elif chosen == act_restore:
            self._restore_profile_latest(profile_name)
        elif chosen == act_open_save:
            paths = self._find_save_paths_for_profile(profile_name)
            if paths:
                self._open_in_explorer(paths[0])
            else:
                self._append_log("WARN", f"[WARN] No local save folder known yet for '{profile_name}'.\n")
        elif chosen == act_open_prof:
            self._open_selected_profile_folder()
        elif chosen == act_steam:
            self.open_steam_page(profile_name)
        elif chosen == act_news:
            PatchNotesDialog(profile_name, on_open_steam=self.open_steam_page, parent=self).exec()
        elif chosen == act_export:
            self._export_latest_backup_for_profile(profile_name)
        elif chosen == act_import:
            self.import_save_zip_ui(profile_name)
        elif chosen == act_icon:
            self._set_custom_icon_for_profile(profile_name)
        elif chosen == act_set_exe:
            self._set_game_executable_for_profile(profile_name)
        elif chosen == act_rename:
            self.rename_profile_ui(profile_name)
        elif chosen == act_delete:
            self.delete_selected_profile_ui()

    def open_steam_page(self, profile_name: str):
        """Open the game's Steam store page directly in the Steam desktop app."""
        def _launch_uri(uri: str):
            try:
                if os.name == "nt":
                    os.startfile(uri)  # type: ignore[attr-defined]
                else:
                    webbrowser.open(uri)
            except Exception as e:
                self.emit_log("ERROR", f"[STEAM] Could not open Steam page for '{profile_name}': {e}\n")

        cached_id = get_cached_steam_appid(profile_name)
        if cached_id:
            uri = build_steam_store_uri(profile_name, cached_id)
            _launch_uri(uri)
            self._append_log("INFO", f"[STEAM] Opened Steam page for '{profile_name}' (AppID {cached_id}).\n")
            return

        self._append_log("INFO", f"[STEAM] Looking up Steam page for '{profile_name}'...\n")

        def _worker():
            app_id = resolve_steam_appid(profile_name)
            uri = build_steam_store_uri(profile_name, app_id)
            _launch_uri(uri)
            if app_id:
                self.emit_log("INFO", f"[STEAM] Opened Steam page for '{profile_name}' (AppID {app_id}).\n")
            else:
                self.emit_log("WARN", f"[STEAM] No exact Steam match found for '{profile_name}'; opened Steam search.\n")

        threading.Thread(target=_worker, daemon=True).start()

    def play_selected_profile(self):
        if not self.selected_profile_name:
            self._append_log("WARN", "[WARN] Select a profile first.\n")
            return
        self.play_profile(self.selected_profile_name)

    def _set_game_executable_for_profile(self, profile_name: str) -> dict | None:
        exe_path, _ = QFileDialog.getOpenFileName(
            self,
            f"Select Game Executable for {profile_name}",
            "",
            "Executables (*.exe);;All Files (*.*)",
        )
        if not exe_path:
            return None
        try:
            entry = set_exe_launcher(profile_name, exe_path)
            self._append_log("INFO", f"[INFO] Linked executable for '{profile_name}': {entry['label']}\n")
            return entry
        except Exception as e:
            self._append_log("ERROR", f"[ERROR] Could not link executable: {e}\n")
            return None

    @staticmethod
    def _get_directory_latest_mtime(root_path: str) -> float:
        latest = 0.0
        for current_root, _dirs, files in os.walk(root_path):
            for fn in files:
                try:
                    mt = os.path.getmtime(os.path.join(current_root, fn))
                    if mt > latest:
                        latest = mt
                except Exception:
                    pass
        return latest

    @staticmethod
    def _parse_modified_time_epoch(modified_time: str | None) -> float:
        if not modified_time:
            return 0.0
        try:
            s = str(modified_time).strip()
            if s.endswith("Z"):
                s = s[:-1] + "+00:00"
            dt = datetime.fromisoformat(s)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except Exception:
            return 0.0

    def _clear_fresh_pc_guard(self, profile_name: str | None = None, path: str | None = None):
        if path:
            self._fresh_pc_protected_paths.discard(os.path.normcase(os.path.abspath(path)))
        if profile_name:
            for p in self._missing_cloud_save_targets.pop(profile_name, []):
                self._fresh_pc_protected_paths.discard(os.path.normcase(os.path.abspath(p)))

    def play_profile(self, profile_name: str):
        entry = get_launcher(profile_name)
        if entry is None:
            entry = self._set_game_executable_for_profile(profile_name)
            if entry is None:
                return

        if self.storage_backend == "drive" and self._drive_offline:
            self._execute_game_launch(profile_name, entry)
            return

        paths = self._find_save_paths_for_profile(profile_name)
        local_dir = paths[0] if paths else None
        save_root = self._detected_save_root_name(local_dir) if local_dir else None
        self._append_log("INFO", f"[PLAY] Checking cloud save status before launching '{profile_name}'...\n")

        def _check_worker():
            sync_info = None
            try:
                service = None
                if self.storage_backend == "drive":
                    if not _drive_enabled():
                        self._sig_prelaunch_check_done.emit(profile_name, entry, None)
                        return
                    creds = drive_get_credentials(interactive=False)
                    service = drive_get_service(creds)
                    app_id = self._cached_app_folder_id or drive_get_or_create_app_folder(service)
                    self._cached_app_folder_id = app_id
                    prof_id = drive_get_or_create_profile_folder(service, app_id, profile_name)
                    backups = drive_list_profile_backups(service, prof_id, save_root=save_root)
                else:
                    prof_id = localfs_get_or_create_profile_folder(self.local_backups_root, profile_name)
                    backups = localfs_list_profile_backups(prof_id, save_root=save_root)

                newest = _pick_newest_by_modifiedTime(backups)
                if newest:
                    target_dir = local_dir
                    if not target_dir:
                        target_dir = self._read_backup_manifest_path(
                            service,
                            newest.get("id"),
                            fallback_save_root=None,
                            app_properties=newest.get("appProperties"),
                        )
                    if target_dir:
                        has_local_files = os.path.isdir(target_dir) and bool(os.listdir(target_dir))
                        if not has_local_files:
                            sync_info = {
                                "backup": newest,
                                "local_dir": target_dir,
                                "label": _format_backup_label(newest),
                                "is_missing_local": True,
                            }
                        else:
                            local_hash12 = compute_directory_tree_hash(target_dir)[:ZIP_SHA256_PREFIX_LEN]
                            local_mtime = self._get_directory_latest_mtime(target_dir)
                            parsed = parse_zip_name_for_fields(str(newest.get("name", "")))
                            cloud_sha12 = parsed.get("sha12")
                            cloud_mtime = self._parse_modified_time_epoch(newest.get("modifiedTime"))
                            if cloud_sha12 and cloud_sha12 != local_hash12 and cloud_mtime > local_mtime + 5.0:
                                sync_info = {
                                    "backup": newest,
                                    "local_dir": target_dir,
                                    "label": _format_backup_label(newest),
                                    "is_missing_local": False,
                                }
            except (DriveOfflineError, DriveAuthRequiredError):
                sync_info = None
            except Exception:
                sync_info = None

            self._sig_prelaunch_check_done.emit(profile_name, entry, sync_info)

        threading.Thread(target=_check_worker, daemon=True).start()

    def _on_prelaunch_check_done(self, profile_name: str, entry: dict, sync_info):
        if sync_info is None:
            self._execute_game_launch(profile_name, entry)
            return

        is_missing = bool(sync_info.get("is_missing_local"))
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        if is_missing:
            box.setWindowTitle("Cloud Save Ready to Restore")
            box.setText(f"No local save found for '{profile_name}', but a cloud backup exists:\n{sync_info['label']}")
            box.setInformativeText(
                f"Restore it to:\n{sync_info['local_dir']}\nbefore launching the game?"
            )
        else:
            box.setWindowTitle("Newer Cloud Save Available")
            box.setText(f"A newer backup was found for '{profile_name}':\n{sync_info['label']}")
            box.setInformativeText("Restore this backup before launching the game?")
        btn_restore = box.addButton("Restore && Play", QMessageBox.AcceptRole)
        btn_skip = box.addButton("Play Without Restoring", QMessageBox.ActionRole)
        box.addButton("Cancel", QMessageBox.RejectRole)
        box.setDefaultButton(btn_restore)
        box.exec()

        clicked = box.clickedButton()
        if clicked == btn_skip:
            if is_missing and sync_info.get("local_dir"):
                self._fresh_pc_protected_paths.add(os.path.normcase(os.path.abspath(sync_info["local_dir"])))
                self._append_log(
                    "WARN",
                    f"[GUARD] Paused Auto-Backup for '{profile_name}' so your existing cloud save won't be overwritten.\n",
                )
            self._execute_game_launch(profile_name, entry)
            return
        if clicked != btn_restore:
            return

        backup_entry = sync_info["backup"]
        target_dir = sync_info["local_dir"]
        os.makedirs(target_dir, exist_ok=True)
        abs_target = os.path.abspath(target_dir)
        self._restore_in_progress.add(abs_target)
        self._append_log("INFO", f"[PLAY] Restoring cloud save for '{profile_name}' before launch...\n")

        def _restore_and_launch():
            try:
                if os.path.isdir(target_dir) and os.listdir(target_dir):
                    sr = self._detected_save_root_name(target_dir)
                    self.emit_log("INFO", f"[SAFETY] Backing up current state of '{target_dir}' before restoring...\n")
                    self._backup_worker(target_dir, profile_name, sr, skip_cleanup=True, interactive=False)

                if self.storage_backend == "drive":
                    creds = drive_get_credentials(interactive=False)
                    service = drive_get_service(creds)
                    res = drive_restore_backup_zip(
                        service,
                        backup_entry["id"],
                        target_dir,
                        temp_dir=self._active_temp_dir(),
                        clean_target=self.clean_restore_enabled,
                    )
                else:
                    res = localfs_restore_backup_zip(
                        str(backup_entry["id"]),
                        target_dir,
                        temp_dir=self._active_temp_dir(),
                        clean_target=self.clean_restore_enabled,
                    )

                stats = res.get("stats", {})
                self.emit_log("SUCCESS", f"[SUCCESS] Pre-launch restore complete (copied={stats.get('copied')}, total={stats.get('total')}).\n")
                self._clear_fresh_pc_guard(profile_name=profile_name, path=abs_target)
                self._auto_backup_state[abs_target] = {
                    "latest_mtime": time.time(),
                    "hash": compute_directory_tree_hash(abs_target),
                }
                if self._auto_backup_enabled:
                    self._spawn_auto_backup_targets_scan()
                self._sig_launch_game_now.emit(profile_name, entry)
            except Exception as e:
                self.emit_log("ERROR", f"[ERROR] Pre-launch restore failed: {e}\n")
            finally:
                self._restore_in_progress.discard(abs_target)

        threading.Thread(target=_restore_and_launch, daemon=True).start()

    def _execute_game_launch(self, profile_name: str, entry: dict):
        try:
            launch_game_entry(entry)
            self._append_log("SUCCESS", f"[PLAY] Launched '{profile_name}' ({entry.get('label') or entry.get('target')}).\n")
        except Exception as e:
            self._append_log("ERROR", f"[ERROR] Failed to launch '{profile_name}': {e}\n")

    def _set_custom_icon_for_profile(self, profile_name: str):
        dlg = CoverPickerDialog(profile_name, self)
        if dlg.exec() and dlg.chosen_icon_path:
            for k in [k for k in self._profile_icon_cache if k[0] == profile_name]:
                self._profile_icon_cache.pop(k, None)
            self._on_profile_icon_ready(profile_name, dlg.chosen_icon_path)
            self._append_log("SUCCESS", f"[INFO] Updated cover for '{profile_name}'.\n")

    def _backup_profile_now(self, profile_name: str):
        paths = self._find_save_paths_for_profile(profile_name)
        if not paths:
            self._append_log("WARN", f"[WARN] No local save folder known for '{profile_name}'. Select it or scan first.\n")
            return

        def _worker():
            for p in paths:
                self._backup_worker(p, profile_name, self._detected_save_root_name(p))
            self._cached_profile_info = None
            self._sig_trigger_profiles_refresh.emit(True, True)

        threading.Thread(target=_worker, daemon=True).start()

    def _restore_profile_latest(self, profile_name: str):
        paths = self._find_save_paths_for_profile(profile_name)
        if not paths:
            missing = self._missing_cloud_save_targets.get(profile_name) or []
            if missing:
                paths = [missing[0]]
        if not paths:
            self._append_log("WARN", f"[WARN] No local save folder known for '{profile_name}'. Select a backup below and click Restore.\n")
            return
        target = paths[0]
        reply = QMessageBox.question(
            self,
            "Restore Latest",
            f"Restore newest backup for '{profile_name}' into:\n{target}?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply == QMessageBox.Yes:
            os.makedirs(target, exist_ok=True)
            self._clear_fresh_pc_guard(profile_name=profile_name, path=target)
            self.start_restore(target)

    def backup_all_profiles(self):
        self._append_log("INFO", "[BACKUP-ALL] Starting backup pass across all managed profiles...\n")

        def _worker():
            targets = dict(self._auto_backup_targets)
            if not targets:
                # Build targets on the fly if auto-backup wasn't enabled
                try:
                    service = None
                    if self.storage_backend == "drive":
                        creds = drive_get_credentials(interactive=True)
                        service = drive_get_service(creds)
                        app_id = self._cached_app_folder_id or drive_get_or_create_app_folder(service)
                        self._cached_app_folder_id = app_id
                        profiles = drive_list_profiles(service, app_id)
                    else:
                        profiles = localfs_list_profiles(self.local_backups_root)

                    for pr in profiles or []:
                        _bks, managed = self._list_profile_backups_grouped(service, pr["id"])
                        for _sr, files in managed.items():
                            newest = _pick_newest_by_modifiedTime(files)
                            if newest:
                                resolved = self._read_backup_manifest_path(
                                    service,
                                    newest.get("id"),
                                    fallback_save_root=None,
                                    app_properties=newest.get("appProperties"),
                                )
                                if resolved and os.path.isdir(resolved):
                                    targets[resolved] = pr["name"]
                except Exception as e:
                    self.emit_log("ERROR", f"[BACKUP-ALL] Could not resolve profiles: {e}\n")
                    return

            if not targets:
                self.emit_log("WARN", "[BACKUP-ALL] No existing local save folders found for managed profiles.\n")
                return

            done = 0
            for path, prof in targets.items():
                if os.path.isdir(path):
                    if self._backup_worker(path, prof, self._detected_save_root_name(path), interactive=False):
                        done += 1

            self.emit_log("SUCCESS", f"[BACKUP-ALL] Finished checking {len(targets)} folder(s) ({done} succeeded).\n")
            self._cached_profile_info = None
            self._sig_trigger_profiles_refresh.emit(True, True)

        threading.Thread(target=_worker, daemon=True).start()

    def restore_all_profiles(self):
        """Restore the newest backup for every profile to its original save folder (creating missing folders)."""
        reply = QMessageBox.question(
            self,
            "Restore All Profiles",
            "Restore the newest backup for every profile to its original save folder?\n\n"
            "• Missing save folders will be created automatically (adapted to your current Windows username).\n"
            "• Folders that already match the cloud backup (same SHA-256) will be skipped.\n"
            "• Existing folders with different files will get a safety backup first.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return

        self._append_log("INFO", "[RESTORE-ALL] Scanning profiles to restore...\n")
        self._sig_progress.emit("Scanning profiles for Restore All...", 0.02)

        def _worker():
            restored = 0
            skipped = 0
            failed = 0
            try:
                service = None
                if self.storage_backend == "drive":
                    if not _drive_enabled():
                        self.emit_log("ERROR", "[RESTORE-ALL] Google Drive is not configured.\n")
                        return
                    creds = drive_get_credentials(interactive=True)
                    service = drive_get_service(creds)
                    app_id = self._cached_app_folder_id or drive_get_or_create_app_folder(service)
                    self._cached_app_folder_id = app_id
                    self._drive_connected = True
                    self._drive_offline = False
                    profiles = drive_list_profiles(service, app_id)
                else:
                    profiles = localfs_list_profiles(self.local_backups_root)

                jobs: list[tuple[str, dict, str]] = []
                for pr in profiles or []:
                    _bks, managed = self._list_profile_backups_grouped(service, pr["id"])
                    for _sr, files in managed.items():
                        newest = _pick_newest_by_modifiedTime(files)
                        if not newest:
                            continue
                        target_dir = self._read_backup_manifest_path(
                            service,
                            newest.get("id"),
                            fallback_save_root=None,
                            app_properties=newest.get("appProperties"),
                        )
                        if target_dir:
                            jobs.append((pr["name"], newest, target_dir))

                if not jobs:
                    self.emit_log("WARN", "[RESTORE-ALL] No backups with resolvable original save paths found.\n")
                    return

                total = len(jobs)
                for idx, (prof_name, backup_entry, target_dir) in enumerate(jobs, start=1):
                    self._sig_progress.emit(f"Restore All ({idx}/{total}): {prof_name}", idx / max(1, total))
                    abs_target = os.path.abspath(target_dir)
                    self._restore_in_progress.add(abs_target)
                    try:
                        # Skip if local folder already exists and matches cloud SHA-256
                        parsed = parse_zip_name_for_fields(str(backup_entry.get("name", "")))
                        cloud_sha12 = parsed.get("sha12")
                        has_local = os.path.isdir(target_dir) and bool(os.listdir(target_dir))
                        if has_local and cloud_sha12:
                            local_sha12 = compute_directory_tree_hash(target_dir)[:ZIP_SHA256_PREFIX_LEN]
                            if local_sha12 == cloud_sha12:
                                self.emit_log("INFO", f"[RESTORE-ALL] Skipped '{prof_name}' (already up to date).\n")
                                self._clear_fresh_pc_guard(profile_name=prof_name, path=abs_target)
                                skipped += 1
                                continue

                        os.makedirs(target_dir, exist_ok=True)
                        if has_local:
                            sr = self._detected_save_root_name(target_dir)
                            self.emit_log("INFO", f"[SAFETY] Backing up current state of '{prof_name}' before restoring...\n")
                            self._backup_worker(target_dir, prof_name, sr, skip_cleanup=True, interactive=False)

                        if self.storage_backend == "drive":
                            drive_restore_backup_zip(
                                service,
                                backup_entry["id"],
                                target_dir,
                                temp_dir=self._active_temp_dir(),
                                clean_target=self.clean_restore_enabled,
                            )
                        else:
                            localfs_restore_backup_zip(
                                str(backup_entry["id"]),
                                target_dir,
                                temp_dir=self._active_temp_dir(),
                                clean_target=self.clean_restore_enabled,
                            )

                        self._clear_fresh_pc_guard(profile_name=prof_name, path=abs_target)
                        self._auto_backup_state[abs_target] = {
                            "latest_mtime": time.time(),
                            "hash": compute_directory_tree_hash(abs_target),
                        }
                        self.emit_log("SUCCESS", f"[RESTORE-ALL] Restored '{prof_name}' -> {target_dir}\n")
                        restored += 1
                    except Exception as e:
                        self.emit_log("ERROR", f"[RESTORE-ALL] Failed restoring '{prof_name}': {e}\n")
                        failed += 1
                    finally:
                        self._restore_in_progress.discard(abs_target)

                self.emit_log(
                    "SUCCESS",
                    f"[RESTORE-ALL] Finished: {restored} restored, {skipped} already up to date, {failed} failed.\n",
                )
                if self._auto_backup_enabled:
                    self._spawn_auto_backup_targets_scan()
                self._sig_trigger_profiles_refresh.emit(True, True)
            except Exception as e:
                self.emit_log("ERROR", f"[RESTORE-ALL] Aborted: {e}\n")
            finally:
                self._sig_progress_reset.emit()

        threading.Thread(target=_worker, daemon=True).start()

    def _render_empty_backups_label(self):
        while self.backups_list_layout.count() > 0:
            it = self.backups_list_layout.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        lbl = QLabel("No backups selected  •  Select a profile to view backups")
        lbl.setObjectName("MutedLabel")
        lbl.setContentsMargins(6, 6, 6, 6)
        self.backups_list_layout.addWidget(lbl)
        self.backups_list_layout.addStretch()

    def _render_backups_list(self, backups: list[dict]):
        while self.backups_list_layout.count() > 0:
            it = self.backups_list_layout.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

        if not backups:
            self._render_empty_backups_label()
            return

        meta = load_meta()
        for backup in backups:
            row = QWidget()
            rl = QHBoxLayout(row)
            rl.setContentsMargins(6, 3, 6, 3)
            rl.setSpacing(6)

            bname = str(backup.get("name", ""))
            pinned = is_backup_pinned(bname, meta)
            note = get_backup_pin_note(bname, meta) or ""
            label_text = _format_backup_label(backup)
            if pinned:
                label_text = f"[PIN] {label_text}" + (f"  ·  {note}" if note else "")

            lbl = QLabel(label_text)
            if pinned:
                lbl.setStyleSheet("color: #fbbf24;")
            lbl.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            lbl.setToolTip(f"{bname}\nNote: {note}" if note else bname)
            rl.addWidget(lbl, 1)

            if self.storage_backend == "local":
                open_btn = QPushButton("Open")
                open_btn.setObjectName("SmallBtn")
                open_btn.clicked.connect(
                    lambda _c=False, b=backup: self._open_in_explorer(os.path.dirname(str(b.get("id", ""))))
                )
                rl.addWidget(open_btn)

            pin_btn = QPushButton("Unpin" if pinned else "Pin")
            pin_btn.setObjectName("SmallBtn")
            pin_btn.setIcon(svg_icon("pin_active" if pinned else "pin", 12))
            pin_btn.setToolTip(
                "Remove lock so retention can clean up this backup"
                if pinned
                else "Lock this backup so 'Keep last N' never deletes it"
            )
            pin_btn.clicked.connect(lambda _c=False, b=backup, p=pinned: self._toggle_pin_backup(b, p))

            del_btn = QPushButton("Delete")
            del_btn.setObjectName("SmallDangerBtn")
            del_btn.setIcon(svg_icon("trash", 12))
            del_btn.clicked.connect(lambda _c=False, b=backup: self._delete_backup_file(b))

            dl_btn = QPushButton("Export")
            dl_btn.setObjectName("SmallBtn")
            dl_btn.setIcon(svg_icon("download", 12))
            dl_btn.setToolTip("Export this backup ZIP to a folder on disk")
            dl_btn.clicked.connect(lambda _c=False, b=backup: self._download_backup_file(b))

            res_btn = QPushButton("Restore")
            res_btn.setObjectName("SmallBtn")
            res_btn.setIcon(svg_icon("restore", 12))
            res_btn.clicked.connect(lambda _c=False, b=backup: self._restore_backup_to_folder(b))

            rl.addWidget(pin_btn)
            rl.addWidget(del_btn)
            rl.addWidget(dl_btn)
            rl.addWidget(res_btn)
            self.backups_list_layout.addWidget(row)

        self.backups_list_layout.addStretch()

    def _toggle_pin_backup(self, backup: dict, currently_pinned: bool):
        bname = str(backup.get("name") or "")
        if not bname:
            return
        if currently_pinned:
            unpin_backup(bname)
            self._append_log("INFO", f"[PIN] Unpinned backup: {bname}\n")
        else:
            note, ok = QInputDialog.getText(
                self,
                "Pin Backup",
                "Optional note for this locked backup (e.g. 'Before final boss'):",
            )
            if not ok:
                return
            pin_backup(bname, note.strip())
            self._append_log("SUCCESS", f"[PIN] Pinned backup (protected from retention cleanup): {bname}\n")
        self.refresh_profiles_ui(full_rescan=False)
        threading.Thread(target=lambda: self.sync_library_metadata(silent=True), daemon=True).start()

    def _export_latest_backup_for_profile(self, profile_name: str):
        info = next((p for p in self._all_profile_info if p["name"] == profile_name), None)
        if not info or not info.get("backups"):
            self._append_log("WARN", f"[EXPORT] No backups available for '{profile_name}'.\n")
            return
        newest = _pick_newest_by_modifiedTime(info["backups"])
        if newest:
            self._download_backup_file(newest)

    def import_save_zip_ui(self, profile_name: str | None = None):
        zip_path, _ = QFileDialog.getOpenFileName(
            self,
            "Import SaveFinder Backup ZIP",
            "",
            "ZIP Archives (*.zip);;All Files (*.*)",
        )
        if not zip_path or not os.path.isfile(zip_path):
            return
        try:
            with zipfile.ZipFile(zip_path, "r") as zf:
                manifest = json.loads(zf.read(GOOGLE_DRIVE_MANIFEST_NAME).decode("utf-8"))
        except Exception as e:
            self._append_log("ERROR", f"[IMPORT] Not a valid SaveFinder backup ZIP: {e}\n")
            QMessageBox.warning(self, "Invalid Backup ZIP", f"Could not read SaveFinder manifest:\n{e}")
            return

        orig = manifest.get("original_save_path") or ""
        hint_dir = normalize_save_path_for_current_user(str(orig)) if orig else ""
        default_prof = (profile_name or self._derive_profile_name_from_path(hint_dir) or manifest.get("game_root") or "Imported").strip()
        prof, ok = QInputDialog.getText(self, "Import Save ZIP", "Target profile name:", text=default_prof)
        if not ok or not prof.strip():
            return
        prof = prof.strip()

        target_dir = hint_dir
        if not target_dir:
            target_dir = QFileDialog.getExistingDirectory(self, "Choose Save Folder to Restore Into")
        else:
            box = QMessageBox(self)
            box.setWindowTitle("Import Save ZIP")
            box.setIcon(QMessageBox.Question)
            box.setText(f"Import backup into '{prof}'?")
            box.setInformativeText(f"Restore folder:\n{target_dir}")
            btn_orig = box.addButton("Restore && Upload", QMessageBox.AcceptRole)
            btn_pick = box.addButton("Choose Folder...", QMessageBox.ActionRole)
            box.addButton("Cancel", QMessageBox.RejectRole)
            box.setDefaultButton(btn_orig)
            box.exec()
            if box.clickedButton() == btn_pick:
                target_dir = QFileDialog.getExistingDirectory(self, "Choose Save Folder to Restore Into", target_dir)
            elif box.clickedButton() != btn_orig:
                return
        if not target_dir:
            return

        os.makedirs(target_dir, exist_ok=True)
        abs_target = os.path.abspath(target_dir)
        self._restore_in_progress.add(abs_target)

        def _worker():
            try:
                from save_finder.zip_manifest import restore_zip_to_target

                restore_zip_to_target(
                    zip_path,
                    target_dir,
                    temp_dir=self._active_temp_dir(),
                    clean_target=self.clean_restore_enabled,
                )
                sr = self._detected_save_root_name(target_dir)
                self._backup_worker(target_dir, prof, sr, interactive=True)
                self._clear_fresh_pc_guard(profile_name=prof, path=abs_target)
                self._cached_profile_info = None
                self._sig_trigger_profiles_refresh.emit(True, True)
                self.emit_log("SUCCESS", f"[IMPORT] Imported '{os.path.basename(zip_path)}' into '{prof}' -> {target_dir}\n")
            except Exception as e:
                self.emit_log("ERROR", f"[IMPORT] Failed: {e}\n")
            finally:
                self._restore_in_progress.discard(abs_target)

        threading.Thread(target=_worker, daemon=True).start()

    def rename_profile_ui(self, old_name: str):
        new_name, ok = QInputDialog.getText(
            self,
            "Rename Profile",
            f"New name for '{old_name}':",
            text=old_name,
        )
        if not ok:
            return
        new_name = new_name.strip()
        if not new_name or new_name == old_name:
            return

        def _worker():
            try:
                if self.storage_backend == "drive":
                    creds = drive_get_credentials(interactive=True)
                    service = drive_get_service(creds)
                    app_id = self._cached_app_folder_id or drive_get_or_create_app_folder(service)
                    self._cached_app_folder_id = app_id
                    if not drive_rename_profile_folder(service, app_id, old_name, new_name):
                        self.emit_log("WARN", f"[RENAME] Could not find Drive profile '{old_name}'.\n")
                        return
                else:
                    old_dir = os.path.join(self.local_backups_root, old_name)
                    new_dir = os.path.join(self.local_backups_root, new_name)
                    if not os.path.isdir(old_dir):
                        self.emit_log("WARN", f"[RENAME] Local profile folder not found: {old_dir}\n")
                        return
                    if os.path.exists(new_dir):
                        self.emit_log("ERROR", f"[RENAME] A profile named '{new_name}' already exists.\n")
                        return
                    os.rename(old_dir, new_dir)

                rename_profile_icon(old_name, new_name)
                rename_launcher(old_name, new_name)
                rename_profile_meta(old_name, new_name)
                for k in [k for k in self._profile_icon_cache if k[0] == old_name]:
                    self._profile_icon_cache.pop(k, None)
                if self.selected_profile_name == old_name:
                    self.selected_profile_name = new_name
                    save_setting(self._settings_path, APP_SETTINGS_SELECTED_PROFILE, new_name)
                for p, pr in list(self._auto_backup_targets.items()):
                    if pr == old_name:
                        self._auto_backup_targets[p] = new_name
                self.emit_log("SUCCESS", f"[RENAME] Renamed profile '{old_name}' -> '{new_name}'.\n")
                self._cached_profile_info = None
                self._sig_trigger_profiles_refresh.emit(False, True)
                self.sync_library_metadata(silent=True)
            except Exception as e:
                self.emit_log("ERROR", f"[RENAME] Failed: {e}\n")

        threading.Thread(target=_worker, daemon=True).start()

    def sync_library_metadata(self, silent: bool = False):
        """Sync pinned backups, playtime, and custom covers via SaveFinderBackups/savefinder_meta.json."""
        meta_filename = "savefinder_meta.json"

        def _worker():
            try:
                if self.storage_backend == "drive":
                    if not _drive_enabled():
                        return
                    creds = drive_get_credentials(interactive=not silent)
                    service = drive_get_service(creds)
                    app_id = self._cached_app_folder_id or drive_get_or_create_app_folder(service)
                    self._cached_app_folder_id = app_id
                    remote_bytes = drive_download_json_bytes(service, app_id, meta_filename)
                    if remote_bytes:
                        remote = json.loads(remote_bytes.decode("utf-8"))
                        merge_remote_meta(remote)
                        import_custom_covers_bundle(remote.get("custom_covers") or {})
                    bundle = load_meta()
                    bundle["custom_covers"] = export_custom_covers_bundle()
                    payload = json.dumps(bundle, indent=2).encode("utf-8")
                    drive_upsert_json_file(service, app_id, meta_filename, payload)
                else:
                    local_meta_path = os.path.join(self.local_backups_root, meta_filename)
                    if os.path.isfile(local_meta_path):
                        with open(local_meta_path, "r", encoding="utf-8") as fh:
                            remote = json.load(fh)
                        merge_remote_meta(remote)
                        import_custom_covers_bundle(remote.get("custom_covers") or {})
                    bundle = load_meta()
                    bundle["custom_covers"] = export_custom_covers_bundle()
                    os.makedirs(self.local_backups_root, exist_ok=True)
                    with open(local_meta_path, "w", encoding="utf-8") as fh:
                        json.dump(bundle, fh, indent=2)

                self._profile_icon_cache.clear()
                self._sig_refresh_badges.emit()
                if not silent:
                    self.emit_log("SUCCESS", "[META] Library metadata synced (pins, playtime & custom covers).\n")
            except (DriveOfflineError, DriveAuthRequiredError):
                return
            except Exception as e:
                if not silent:
                    self.emit_log("WARN", f"[META] Metadata sync failed: {e}\n")

        threading.Thread(target=_worker, daemon=True).start()

    def add_profile_ui(self):
        default_name = self._default_backup_profile_name(self.path_entry.text().strip() or None)
        name, ok = QInputDialog.getText(self, "Add Profile", "Profile name:", text=default_name)
        if not ok or not name.strip():
            return
        name = name.strip()
        self.selected_profile_name = name
        save_setting(self._settings_path, APP_SETTINGS_SELECTED_PROFILE, name)

        def _worker():
            try:
                if self.storage_backend == "drive":
                    creds = drive_get_credentials(log_callback=lambda m: self.emit_log("INFO", m))
                    service = drive_get_service(creds)
                    app_id = drive_get_or_create_app_folder(service)
                    drive_get_or_create_profile_folder(service, app_id, name)
                else:
                    localfs_get_or_create_profile_folder(self.local_backups_root, name)
                self._sig_trigger_profiles_refresh.emit(False, True)
            except Exception as e:
                self.emit_log("ERROR", f"[ERROR] Add profile failed: {e}\n")

        threading.Thread(target=_worker, daemon=True).start()

    def delete_selected_profile_ui(self):
        if not self.selected_profile_name:
            self._append_log("ERROR", "[ERROR] No profile selected.\n")
            return
        profile_name = self.selected_profile_name.strip()
        reply = QMessageBox.warning(
            self,
            "Confirm Delete",
            f"Delete selected profile '{profile_name}'?\n\n"
            "All backups stored for this profile will be permanently removed.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return

        def _worker():
            try:
                if self.storage_backend == "local":
                    folder = os.path.join(self.local_backups_root, profile_name)
                    if os.path.exists(folder):
                        shutil.rmtree(folder, ignore_errors=True)
                    self.emit_log("SUCCESS", f"[SUCCESS] Deleted local profile: {profile_name}\n")
                else:
                    creds = drive_get_credentials()
                    service = drive_get_service(creds)
                    app_id = drive_get_or_create_app_folder(service)
                    if drive_delete_profile_folder(service, app_id, profile_name):
                        self.emit_log("SUCCESS", f"[SUCCESS] Deleted Drive profile: {profile_name}\n")
                    else:
                        self.emit_log("WARN", f"[WARN] Drive profile not found: {profile_name}\n")
            except Exception as e:
                self.emit_log("ERROR", f"[ERROR] Failed deleting profile: {e}\n")
            finally:
                self._cached_profile_info = None
                self._sig_trigger_profiles_refresh.emit(False, True)

        threading.Thread(target=_worker, daemon=True).start()

    def _open_selected_profile_folder(self):
        if not self.selected_profile_name:
            self._append_log("ERROR", "[ERROR] No profile selected.\n")
            return
        if self.storage_backend == "local":
            folder = os.path.join(self.local_backups_root, self.selected_profile_name)
            if os.path.exists(folder):
                self._open_in_explorer(folder)
            else:
                self._append_log("ERROR", f"[ERROR] Local profile folder not found: {folder}\n")
            return

        profile_name = self.selected_profile_name

        def _worker():
            try:
                creds = drive_get_credentials()
                service = drive_get_service(creds)
                app_id = drive_get_or_create_app_folder(service)
                prof_id = drive_get_or_create_profile_folder(service, app_id, profile_name)
                url = f"https://drive.google.com/drive/folders/{prof_id}"
                webbrowser.open(url)
                self.emit_log("INFO", f"[DRIVE] Opened profile folder in browser: {url}\n")
            except Exception as e:
                self.emit_log("ERROR", f"[ERROR] Could not open Drive profile folder: {e}\n")

        threading.Thread(target=_worker, daemon=True).start()

    def view_storage_root(self):
        if self.storage_backend == "local":
            if os.path.exists(self.local_backups_root):
                self._open_in_explorer(self.local_backups_root)
            else:
                self._append_log("ERROR", f"[ERROR] Local root does not exist: {self.local_backups_root}\n")
            return

        def _worker():
            try:
                creds = drive_get_credentials()
                service = drive_get_service(creds)
                app_id = drive_get_or_create_app_folder(service)
                url = f"https://drive.google.com/drive/folders/{app_id}"
                webbrowser.open(url)
                self.emit_log("INFO", f"[DRIVE] Opened Drive folder in browser: {url}\n")
            except Exception as e:
                self.emit_log("ERROR", f"[ERROR] Could not open Drive folder: {e}\n")

        threading.Thread(target=_worker, daemon=True).start()

    def _update_manifest_async(self):
        def _worker():
            idx = refresh_manifest_index(log_callback=lambda m: self.emit_log("INFO", m))
            if idx:
                self.emit_log("SUCCESS", "[LUDUSAVI] Manifest updated successfully.\n")
            else:
                self.emit_log("WARN", "[LUDUSAVI] Manifest update failed.\n")

        threading.Thread(target=_worker, daemon=True).start()

    # =========================================================================
    # BACKUP & RESTORE
    # =========================================================================

    def _suggest_backup_profile_name(self, root_path: str) -> str:
        """Pick the right default profile name when clicking Backup on a detected save folder."""
        # 1. If this exact save folder is already tracked under an existing profile, reuse it.
        by_save = _match_profile_by_save_paths([root_path], self._auto_backup_targets)
        if by_save:
            return by_save
        # 2. If a game folder is loaded (from Scan or Game Auto-Detect), derive from that game
        #    rather than whatever unrelated profile happens to be selected in the Profiles list.
        if self.path_entry.text().strip():
            return self._default_backup_profile_name(root_path)
        # 3. Otherwise (e.g. manual '+ Add Save Folder' with no game scanned), use selected profile.
        return self.selected_profile_name or self._default_backup_profile_name(root_path)

    def start_backup(self, root_path: str):
        if not root_path or not os.path.isdir(root_path):
            self._append_log("ERROR", "[ERROR] Backup target is not a valid directory.\n")
            return
        save_root = self._detected_save_root_name(root_path)
        default_profile = self._suggest_backup_profile_name(root_path)
        profile_name, ok = QInputDialog.getText(
            self, "Backup Profile", f"Profile name for '{save_root}':", text=default_profile
        )
        if not ok or not profile_name.strip():
            self._append_log("INFO", "[STORAGE] Backup cancelled.\n")
            return

        profile_name = profile_name.strip()
        self.selected_profile_name = profile_name
        save_setting(self._settings_path, APP_SETTINGS_SELECTED_PROFILE, profile_name)
        self._clear_fresh_pc_guard(profile_name=profile_name, path=root_path)

        def _worker():
            ok_run = self._backup_worker(root_path, profile_name, save_root)
            if ok_run:
                self._cached_profile_info = None
                self._sig_trigger_profiles_refresh.emit(True, True)
                if self._auto_backup_enabled:
                    self._spawn_auto_backup_targets_scan()

        threading.Thread(target=_worker, daemon=True).start()

    def _backup_worker(
        self,
        root_path: str,
        profile_name: str,
        save_root: str,
        skip_cleanup: bool = False,
        interactive: bool = True,
    ) -> bool:
        def _log(msg: str):
            self.emit_log(_classify_log_level(msg), msg)

        try:
            _log(f"[STORAGE] Backup started... (backend={self.storage_backend})\n")
            service = None
            if self.storage_backend == "drive":
                creds = drive_get_credentials(log_callback=_log, interactive=interactive)
                service = drive_get_service(creds, log_callback=_log)
                app_id = drive_get_or_create_app_folder(service, log_callback=_log)
                profile_folder_id = drive_get_or_create_profile_folder(service, app_id, profile_name, log_callback=_log)
                self._drive_connected = True
                self._drive_offline = False
            else:
                profile_folder_id = localfs_get_or_create_profile_folder(
                    self.local_backups_root, profile_name, log_callback=_log
                )

            timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            content_hash = compute_directory_tree_hash(root_path)
            sha12 = content_hash[:ZIP_SHA256_PREFIX_LEN]
            location_id = compute_save_location_id(root_path)

            # Dedupe BEFORE creating temp zip
            if self.storage_backend == "drive":
                if drive_has_sha_dedupe_match(service, profile_folder_id, sha12, location_id=location_id, log_callback=_log):
                    _log(f"[SUCCESS] Backup skipped (save contents unchanged; SHA: {sha12}).\n")
                    return True
            else:
                if localfs_has_sha_dedupe_match(profile_folder_id, sha12, location_id=location_id, log_callback=_log):
                    _log(f"[SUCCESS] Backup skipped (save contents unchanged; SHA: {sha12}).\n")
                    return True

            manifest = {
                "timestamp": timestamp,
                "game_root": save_root,
                "original_save_path": root_path,
                "restore_target_hint": "original_save_path",
                "content_hash": content_hash,
                "save_location_id": location_id,
            }

            with tempfile.TemporaryDirectory(prefix="savefinder_backup_", dir=self._active_temp_dir()) as tmp:
                zip_path = os.path.join(tmp, "backup.zip")
                create_zip_with_manifest(zip_path, manifest, root_path, log_callback=_log)

                if self.storage_backend == "drive":
                    self._sig_progress.emit("Uploading backup to Drive...", 0.0)
                    try:
                        fid = drive_upload_backup_zip(
                            service,
                            profile_folder_id=profile_folder_id,
                            zip_path=zip_path,
                            manifest=manifest,
                            sha256_hex=content_hash,
                            log_callback=_log,
                            progress_callback=lambda lbl, frac: self._sig_progress.emit(lbl, frac),
                        )
                    finally:
                        self._sig_progress_reset.emit()
                    if not skip_cleanup:
                        drive_cleanup_old_backups(
                            service,
                            profile_folder_id,
                            save_root,
                            keep_file_id=fid,
                            location_id=location_id,
                            keep_count=self.backup_retention_count,
                            pinned_names=get_pinned_backup_names(),
                            log_callback=_log,
                        )
                    _log(f"[SUCCESS] Backup uploaded to Drive (id={fid}).\n")
                else:
                    dest = localfs_upload_backup_zip(
                        profile_folder_id, zip_path, manifest, content_hash, log_callback=_log
                    )
                    if not skip_cleanup:
                        localfs_cleanup_old_backups(
                            profile_folder_id,
                            save_root,
                            keep_path=dest,
                            location_id=location_id,
                            keep_count=self.backup_retention_count,
                            pinned_names=get_pinned_backup_names(),
                            log_callback=_log,
                        )
                    _log(f"[SUCCESS] Backup saved locally ({dest}).\n")

            self._last_backup_time = datetime.now().strftime("%H:%M:%S")
            self._sig_status_refresh.emit()
            return True
        except DriveOfflineError:
            self._log_offline_throttled("backup")
            return False
        except DriveAuthRequiredError as e:
            _log(f"[WARN] {e}\n")
            return False
        except Exception as e:
            _log(f"[ERROR] Backup failed: {e}\n")
            return False

    def _on_label_double_click_restore(self, path: str):
        reply = QMessageBox.question(
            self,
            "Confirm Restore",
            f"Restore newest backup into:\n{path}?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply == QMessageBox.Yes:
            self.start_restore(path)

    def start_restore(self, root_path: str):
        if not root_path or not os.path.isdir(root_path):
            self._append_log("ERROR", "[ERROR] Restore target is not a valid directory.\n")
            return
        save_root = self._detected_save_root_name(root_path)
        abs_root = os.path.abspath(root_path)
        self._restore_in_progress.add(abs_root)

        def _worker():
            def _log(msg: str):
                self.emit_log(_classify_log_level(msg), msg)

            try:
                _log(f"[STORAGE] Restore started for '{root_path}'...\n")
                service = None
                app_id = None
                if self.storage_backend == "drive":
                    creds = drive_get_credentials(log_callback=_log)
                    service = drive_get_service(creds, log_callback=_log)
                    app_id = drive_get_or_create_app_folder(service, log_callback=_log)

                profile_name = self.selected_profile_name or save_root
                if self.storage_backend == "drive":
                    prof_id = drive_get_or_create_profile_folder(service, app_id, profile_name, log_callback=_log)
                    backups = drive_list_profile_backups(service, prof_id, save_root=save_root, log_callback=_log)
                else:
                    prof_id = localfs_get_or_create_profile_folder(self.local_backups_root, profile_name, log_callback=_log)
                    backups = localfs_list_profile_backups(prof_id, save_root=save_root, log_callback=_log)

                newest = _pick_newest_by_modifiedTime(backups)
                if not newest:
                    _log(f"[ERROR] No backups found in profile '{profile_name}' for '{save_root}'.\n")
                    return

                if os.path.isdir(root_path) and os.listdir(root_path):
                    _log(f"[SAFETY] Backing up current state of '{root_path}' before restoring...\n")
                    self._backup_worker(root_path, profile_name, save_root, skip_cleanup=True)

                if self.storage_backend == "drive":
                    res = drive_restore_backup_zip(
                        service,
                        newest["id"],
                        root_path,
                        log_callback=_log,
                        temp_dir=self._active_temp_dir(),
                        clean_target=self.clean_restore_enabled,
                    )
                else:
                    res = localfs_restore_backup_zip(
                        newest["id"],
                        root_path,
                        log_callback=_log,
                        temp_dir=self._active_temp_dir(),
                        clean_target=self.clean_restore_enabled,
                    )

                stats = res.get("stats", {})
                _log(f"[SUCCESS] Restore complete (copied={stats.get('copied')}, total={stats.get('total')}).\n")
                self._auto_backup_state[abs_root] = {
                    "latest_mtime": time.time(),
                    "hash": compute_directory_tree_hash(abs_root),
                }
                self._sig_trigger_profiles_refresh.emit(True, True)
            except Exception as e:
                _log(f"[ERROR] Restore failed: {e}\n")
            finally:
                self._restore_in_progress.discard(abs_root)

        threading.Thread(target=_worker, daemon=True).start()

    def _resolve_original_restore_hint(self, backup_entry: dict) -> str | None:
        """Best-effort lookup of the original save folder for 1-click restore."""
        parsed = parse_zip_name_for_fields(str(backup_entry.get("name", "")))
        sr = parsed.get("save_root")
        if sr:
            for p in self.discovered_paths:
                if self._detected_save_root_name(p).lower() == sr.lower():
                    return p
        # Check local zip manifest directly (fast, no network)
        bid = str(backup_entry.get("id", ""))
        if bid and os.path.isfile(bid):
            try:
                with zipfile.ZipFile(bid, "r") as zf:
                    manifest = json.loads(zf.read(GOOGLE_DRIVE_MANIFEST_NAME).decode("utf-8"))
                orig = manifest.get("original_save_path")
                if orig:
                    return normalize_save_path_for_current_user(str(orig))
            except Exception:
                pass
        return None

    def _restore_backup_to_folder(self, backup_entry: dict):
        hint_path = self._resolve_original_restore_hint(backup_entry)
        target_dir = ""

        if hint_path:
            box = QMessageBox(self)
            box.setWindowTitle("Restore Backup")
            box.setIcon(QMessageBox.Question)
            box.setText(f"Restore '{_format_backup_label(backup_entry)}'?")
            box.setInformativeText(f"Original save folder:\n{hint_path}")
            btn_orig = box.addButton("Restore to Original", QMessageBox.AcceptRole)
            btn_pick = box.addButton("Choose Folder...", QMessageBox.ActionRole)
            box.addButton("Cancel", QMessageBox.RejectRole)
            box.setDefaultButton(btn_orig)
            box.exec()

            clicked = box.clickedButton()
            if clicked == btn_orig:
                target_dir = hint_path
            elif clicked == btn_pick:
                target_dir = QFileDialog.getExistingDirectory(self, "Choose Restore Target Folder", hint_path)
            else:
                return
        else:
            target_dir = QFileDialog.getExistingDirectory(self, "Choose Restore Target Folder")

        if not target_dir:
            return
        os.makedirs(target_dir, exist_ok=True)
        abs_target = os.path.abspath(target_dir)
        self._restore_in_progress.add(abs_target)

        def _worker():
            try:
                if os.path.isdir(target_dir) and os.listdir(target_dir):
                    prof = self.selected_profile_name or self._detected_save_root_name(target_dir)
                    sr = self._detected_save_root_name(target_dir)
                    self.emit_log("INFO", f"[SAFETY] Backing up current state of '{target_dir}' before restoring...\n")
                    self._backup_worker(target_dir, prof, sr, skip_cleanup=True)

                if self.storage_backend == "drive":
                    creds = drive_get_credentials()
                    service = drive_get_service(creds)
                    res = drive_restore_backup_zip(
                        service,
                        backup_entry["id"],
                        target_dir,
                        temp_dir=self._active_temp_dir(),
                        clean_target=self.clean_restore_enabled,
                    )
                else:
                    res = localfs_restore_backup_zip(
                        str(backup_entry["id"]),
                        target_dir,
                        temp_dir=self._active_temp_dir(),
                        clean_target=self.clean_restore_enabled,
                    )
                stats = res.get("stats", {})
                self.emit_log("SUCCESS", f"[SUCCESS] Restore complete (copied={stats.get('copied')}, total={stats.get('total')}).\n")
                self._clear_fresh_pc_guard(profile_name=self.selected_profile_name, path=abs_target)
                self._auto_backup_state[abs_target] = {
                    "latest_mtime": time.time(),
                    "hash": compute_directory_tree_hash(abs_target),
                }
                if self._auto_backup_enabled:
                    self._spawn_auto_backup_targets_scan()
                self._sig_trigger_profiles_refresh.emit(True, True)
            except Exception as e:
                self.emit_log("ERROR", f"[ERROR] Restore failed: {e}\n")
            finally:
                self._restore_in_progress.discard(abs_target)

        threading.Thread(target=_worker, daemon=True).start()

    def _download_backup_file(self, backup_entry: dict):
        name = backup_entry.get("name", "backup.zip")
        dest, _ = QFileDialog.getSaveFileName(self, "Save Backup ZIP", name, "ZIP Archives (*.zip)")
        if not dest:
            return

        def _worker():
            try:
                if self.storage_backend == "drive":
                    creds = drive_get_credentials()
                    service = drive_get_service(creds)
                    drive_download_file(service, backup_entry["id"], dest)
                else:
                    localfs_download_file(str(backup_entry["id"]), dest)
                self.emit_log("SUCCESS", f"[SUCCESS] Backup downloaded to {dest}\n")
            except Exception as e:
                self.emit_log("ERROR", f"[ERROR] Download failed: {e}\n")

        threading.Thread(target=_worker, daemon=True).start()

    def _delete_backup_file(self, backup_entry: dict):
        name = backup_entry.get("name", "backup")
        reply = QMessageBox.warning(
            self,
            "Confirm Delete",
            f"Delete backup '{_format_backup_label(backup_entry)}'?\nThis cannot be undone.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return

        def _worker():
            try:
                if self.storage_backend == "drive":
                    creds = drive_get_credentials()
                    service = drive_get_service(creds)
                    service.files().delete(fileId=backup_entry["id"]).execute()
                else:
                    p = str(backup_entry["id"])
                    if os.path.exists(p):
                        os.remove(p)
                self.emit_log("SUCCESS", f"[SUCCESS] Backup deleted: {name}\n")
                self._cached_profile_info = None
                self._sig_trigger_profiles_refresh.emit(True, True)
            except Exception as e:
                self.emit_log("ERROR", f"[ERROR] Delete failed: {e}\n")

        threading.Thread(target=_worker, daemon=True).start()

    # =========================================================================
    # AUTO-BACKUP (WATCHDOG + DEBOUNCE)
    # =========================================================================

    def _on_auto_backup_toggled(self, enabled: bool):
        self._auto_backup_enabled = bool(enabled)
        self._tray_auto_act.setChecked(self._auto_backup_enabled)
        save_setting(self._settings_path, APP_SETTINGS_AUTO_BACKUP, "1" if self._auto_backup_enabled else "0")
        if self._auto_backup_enabled:
            self._spawn_auto_backup_targets_scan()
        else:
            self._stop_watches()
        self._update_status_bar()

    def _refresh_auto_backup_targets_if_enabled(self):
        if self._auto_backup_enabled:
            self._spawn_auto_backup_targets_scan()

    def _spawn_auto_backup_targets_scan(self):
        def _worker():
            targets: dict[str, str] = {}
            missing_targets: dict[str, list[str]] = {}
            try:
                service = None
                if self.storage_backend == "drive":
                    if not _drive_enabled():
                        return
                    creds = drive_get_credentials(interactive=False)
                    service = drive_get_service(creds)
                    app_id = self._cached_app_folder_id or drive_get_or_create_app_folder(service)
                    self._cached_app_folder_id = app_id
                    self._drive_connected = True
                    self._drive_offline = False
                    profiles = drive_list_profiles(service, app_id)
                else:
                    profiles = localfs_list_profiles(self.local_backups_root)

                for pr in profiles or []:
                    _bks, managed = self._list_profile_backups_grouped(service, pr["id"])
                    for _sr, files in managed.items():
                        newest = _pick_newest_by_modifiedTime(files)
                        if not newest:
                            continue
                        resolved = self._read_backup_manifest_path(
                            service,
                            newest.get("id"),
                            fallback_save_root=None,
                            app_properties=newest.get("appProperties"),
                        )
                        if not resolved:
                            continue
                        if os.path.isdir(resolved) and os.listdir(resolved):
                            targets[resolved] = pr["name"]
                        else:
                            missing_targets.setdefault(pr["name"], [])
                            if resolved not in missing_targets[pr["name"]]:
                                missing_targets[pr["name"]].append(resolved)
            except DriveOfflineError:
                self._log_offline_throttled("auto-backup target scan")
                return
            except DriveAuthRequiredError:
                return
            except Exception as e:
                self.emit_log("WARN", f"[WARN] Auto-backup target scan failed: {e}\n")

            self._auto_backup_targets = targets
            self._missing_cloud_save_targets = missing_targets
            self._sig_sync_watches.emit()

        threading.Thread(target=_worker, daemon=True).start()

    def _mark_path_dirty(self, path: str):
        if os.path.abspath(path) in self._restore_in_progress:
            return
        with self._dirty_lock:
            was_clean = path not in self._dirty_paths
            self._dirty_paths[path] = time.time()
        if was_clean:
            self._sig_refresh_badges.emit()

    def _sync_watches(self):
        if Observer is None:
            self._update_status_bar()
            return
        if not self._auto_backup_enabled:
            self._stop_watches()
            return

        if self._watch_observer is None or not self._watch_observer.is_alive():
            self._watch_observer = Observer()
            self._watch_observer.daemon = True
            self._watch_observer.start()
            self._watched_paths = {}

        desired = {p for p in self._auto_backup_targets.keys() if os.path.isdir(p)}
        for path in list(self._watched_paths.keys()):
            if path not in desired:
                w = self._watched_paths.pop(path, None)
                if w is not None:
                    try:
                        self._watch_observer.unschedule(w)
                    except Exception:
                        pass
                with self._dirty_lock:
                    self._dirty_paths.pop(path, None)

        for path in desired:
            if path in self._watched_paths:
                continue
            try:
                handler = _SaveDirEventHandler(self, path)
                self._watched_paths[path] = self._watch_observer.schedule(handler, path, recursive=True)
                self._append_log("INFO", f"[AUTO-BACKUP] Watching for changes: {path}\n")
            except Exception as e:
                self._append_log("WARN", f"[AUTO-BACKUP] Could not watch '{path}': {e}\n")

        self._update_status_bar()

    def _stop_watches(self):
        if self._watch_observer is not None:
            try:
                self._watch_observer.unschedule_all()
                self._watch_observer.stop()
            except Exception:
                pass
            self._watch_observer = None
        self._watched_paths = {}
        with self._dirty_lock:
            self._dirty_paths.clear()
        self._update_status_bar()

    def _auto_backup_tick(self):
        if not self._auto_backup_enabled:
            return
        if Observer is not None:
            now = time.time()
            ready: list[str] = []
            with self._dirty_lock:
                for path, last_ts in list(self._dirty_paths.items()):
                    norm_path = os.path.normcase(os.path.abspath(path))
                    last_backup_ts = self._last_auto_backup_ts.get(norm_path, 0.0)
                    if should_flush_dirty_path(
                        now,
                        last_ts,
                        last_backup_ts,
                        debounce_s=self._auto_backup_debounce_s,
                        cooldown_mode=self.auto_backup_cooldown,
                    ):
                        del self._dirty_paths[path]
                        ready.append(path)

            for path in ready:
                if not os.path.isdir(path):
                    continue
                if path in self._auto_backup_in_progress:
                    with self._dirty_lock:
                        self._dirty_paths.setdefault(path, now)
                    continue
                self._auto_backup_in_progress.add(path)
                threading.Thread(target=self._check_and_backup_path, args=(path,), daemon=True).start()

    def _flush_dirty_paths_for_profile(self, profile_name: str):
        """Immediately upload any pending save changes for profile_name (e.g. right after game exit)."""
        if not self._auto_backup_enabled or not profile_name:
            return
        ready: list[str] = []
        with self._dirty_lock:
            for path in list(self._dirty_paths.keys()):
                if self._auto_backup_targets.get(path) == profile_name:
                    del self._dirty_paths[path]
                    ready.append(path)
        for path in ready:
            if not os.path.isdir(path) or path in self._auto_backup_in_progress:
                continue
            self._auto_backup_in_progress.add(path)
            threading.Thread(target=self._check_and_backup_path, args=(path,), daemon=True).start()

    def _check_and_backup_path(self, path: str):
        try:
            norm_path = os.path.normcase(os.path.abspath(path))
            if norm_path in self._fresh_pc_protected_paths:
                profile_name = self._auto_backup_targets.get(path) or self._default_backup_profile_name(path)
                self.emit_log(
                    "WARN",
                    f"[GUARD] Skipped Auto-Backup for '{profile_name}' so your existing cloud save isn't overwritten. "
                    "Restore your cloud backup or click Backup manually to resume.\n",
                )
                return
            current_hash = compute_directory_tree_hash(path)
            prev = self._auto_backup_state.get(path)
            if prev is not None and current_hash == prev.get("hash"):
                return
            profile_name = self._auto_backup_targets.get(path) or self._default_backup_profile_name(path)
            self.emit_log("INFO", f"[AUTO-BACKUP] Change detected in '{path}' (profile: {profile_name})...\n")
            ok = self._backup_worker(path, profile_name, self._detected_save_root_name(path), interactive=False)
            if ok:
                now_ts = time.time()
                self._auto_backup_state[path] = {"latest_mtime": now_ts, "hash": current_hash}
                self._last_auto_backup_ts[norm_path] = now_ts
                self._sig_refresh_badges.emit()
                self._sig_tray_notify.emit("SaveFinder Auto-Backup", f"Backed up {profile_name}")
            else:
                # Back off 60s when offline so we don't spin every 10s
                retry_anchor = time.time() + (50.0 if self._drive_offline else 0.0)
                with self._dirty_lock:
                    self._dirty_paths[path] = retry_anchor
        except Exception as e:
            self.emit_log("ERROR", f"[AUTO-BACKUP] Failed for '{path}': {e}\n")
        finally:
            self._auto_backup_in_progress.discard(path)

    # =========================================================================
    # AUTO-DETECT LAUNCHED GAMES
    # =========================================================================

    def _poll_launched_games(self):
        if self.game_detect_mode == "off" and not self._auto_backup_enabled:
            return
        known_map: dict[str, str] = {}
        for n in self._known_profile_names:
            exact = self._normalize_profile_name_for_match(n)
            if exact:
                known_map.setdefault(exact, n)
            vkey = normalize_game_match_key(n)
            if vkey:
                known_map.setdefault(vkey, n)
        try:
            self._game_tracker.poll(known_map)
        except Exception:
            pass

    def _on_known_game_exited(self, profile_name: str, game_root: str, elapsed_seconds: float = 0.0):
        """Record playtime and flush any cooldown-deferred auto-backup immediately on game exit."""
        if elapsed_seconds >= 5.0:
            try:
                record_playtime(profile_name, elapsed_seconds)
                self._sig_refresh_badges.emit()
            except Exception:
                pass
        if not self._auto_backup_enabled:
            return
        # Short 2s delay so the game finishes flushing its final autosave to disk
        QTimer.singleShot(2000, lambda p=profile_name: self._flush_dirty_paths_for_profile(p))

    def _on_known_game_launched(self, profile_name: str, game_root: str, exe_path: str):
        """Called when a launched game (possibly an updated folder) matches an existing profile."""
        self._sync_exe_launcher_if_needed(profile_name, exe_path)

        # Fresh-PC Launch Guard: if this game has a cloud backup whose local save folder
        # didn't exist before launch, pause Auto-Backup on it and alert the user so a
        # brand-new Level 1 save can never overwrite their cloud backup.
        missing_paths = self._missing_cloud_save_targets.get(profile_name) or []
        if missing_paths:
            for mp in missing_paths:
                self._fresh_pc_protected_paths.add(os.path.normcase(os.path.abspath(mp)))
            self._append_log(
                "WARN",
                f"[GUARD] '{profile_name}' was launched without a local save, but a cloud backup exists! "
                "Auto-Backup is paused for this game so your cloud save stays safe — click Restore in SaveFinder.\n",
            )
            try:
                if self._tray.isVisible():
                    self._tray.showMessage(
                        f"Cloud Save Exists: {profile_name}",
                        "No local save was found before launch. Auto-Backup is paused so your cloud save stays safe — restore it in SaveFinder.",
                        QSystemTrayIcon.Warning,
                        7000,
                    )
            except Exception:
                pass

    def _on_detected_game_exited(self, game_root: str):
        """Called on the main thread when an untracked game exits."""
        if self.game_detect_mode == "off":
            return
        game_name = self._derive_profile_name_from_path(game_root) or os.path.basename(game_root)
        self._append_log("INFO", f"[GAME-DETECT] Detected game exit: '{game_name}' ({game_root}) — scanning for saves...\n")

        def _start_scan_bg():
            def _log_bg(msg: str):
                self.emit_log(_classify_log_level(msg), msg)

            def _done_bg(paths: list[str]):
                self._sig_game_detect_results.emit(game_root, list(paths or []))

            threading.Thread(
                target=run_save_finder,
                args=(game_root, _log_bg, _done_bg),
                kwargs={"use_ludusavi": self.ludusavi_enabled},
                daemon=True,
            ).start()

        # Wait 2s so the game finishes flushing its final autosave to disk
        QTimer.singleShot(2000, _start_scan_bg)

    def _handle_detected_game_results(self, game_root: str, paths: list[str]):
        if not paths:
            return
        game_name = self._derive_profile_name_from_path(game_root) or os.path.basename(game_root)
        self.path_entry.setText(os.path.normpath(game_root))
        self._show_results_for_paths(paths)

        # Match by existing tracked save path first (only trust the primary external
        # save hit so a stray lower-ranked heuristic result can never hijack another
        # game's profile), then by version-agnostic profile name.
        norm_root = os.path.normcase(os.path.abspath(game_root))
        primary_external = [
            p for p in paths
            if p and not os.path.normcase(os.path.abspath(p)).startswith(norm_root + os.sep)
        ][:1]
        matched_by_save = _match_profile_by_save_paths(primary_external, self._auto_backup_targets)
        target_profile = matched_by_save or self._match_existing_profile_name(game_name)
        is_existing_profile = bool(matched_by_save) or (target_profile in self._known_profile_names)

        # Auto-bind (or update for a newer game version) the detected executable
        detected_exe = self._game_tracker.last_exe_by_root.get(norm_root) or find_best_game_exe(game_root)
        if detected_exe:
            self._sync_exe_launcher_if_needed(target_profile, detected_exe)

        if is_existing_profile:
            self.selected_profile_name = target_profile
            save_setting(self._settings_path, APP_SETTINGS_SELECTED_PROFILE, target_profile)
            self._append_log(
                "INFO",
                f"[GAME-DETECT] Matched '{os.path.basename(game_root)}' to existing profile '{target_profile}'.\n",
            )

        if self.game_detect_mode == "auto":
            profile_name = target_profile
            self.selected_profile_name = profile_name
            save_setting(self._settings_path, APP_SETTINGS_SELECTED_PROFILE, profile_name)
            save_path = paths[0]
            self._append_log("SUCCESS", f"[GAME-DETECT] Auto-backing up '{profile_name}' from '{save_path}'...\n")

            def _auto_worker():
                ok = self._backup_worker(
                    save_path,
                    profile_name,
                    self._detected_save_root_name(save_path),
                    interactive=False,
                )
                if ok:
                    self._cached_profile_info = None
                    self._sig_trigger_profiles_refresh.emit(True, True)
                    if self._auto_backup_enabled:
                        self._spawn_auto_backup_targets_scan()
                    self._sig_tray_notify.emit(
                        "SaveFinder — Auto-Backed Up",
                        f"Backed up saves for {profile_name}!",
                    )

            threading.Thread(target=_auto_worker, daemon=True).start()
        elif matched_by_save and self._auto_backup_enabled:
            # Already watched by Auto-Backup under an existing profile — no duplicate prompt needed
            self._append_log(
                "SUCCESS",
                f"[GAME-DETECT] Save folder already tracked under '{target_profile}' (Auto-Backup active).\n",
            )
        else:
            # Notify mode: show results in app + clickable Windows tray notification
            self._append_log(
                "SUCCESS",
                f"[GAME-DETECT] Found {len(paths)} save location(s) for '{target_profile}'. Click Backup to track it.\n",
            )
            try:
                if self._tray.isVisible():
                    self._tray.showMessage(
                        f"New Game Detected: {target_profile}",
                        f"Found {len(paths)} save location(s). Click here to review & back up in SaveFinder.",
                        QSystemTrayIcon.Information,
                        5000,
                    )
            except Exception:
                pass


_SINGLE_INSTANCE_SERVER_NAME = "SaveFinder_SingleInstance_IPC"


def _notify_existing_instance(wake: bool = True) -> bool:
    """If another SaveFinder instance is already running, optionally tell it to show itself."""
    sock = QLocalSocket()
    sock.connectToServer(_SINGLE_INSTANCE_SERVER_NAME)
    if sock.waitForConnected(250):
        try:
            if wake:
                sock.write(b"SHOW\n")
                sock.flush()
                sock.waitForBytesWritten(250)
        finally:
            sock.disconnectFromServer()
        return True
    return False


def main():
    import traceback

    start_minimized = "--minimized" in sys.argv

    try:
        app = QApplication(sys.argv)
        app.setApplicationName("SaveFinder")

        # Single-instance check: if SaveFinder is already running (e.g. in the
        # system tray), wake that window (unless booting --minimized) and exit.
        if _notify_existing_instance(wake=not start_minimized):
            sys.exit(0)

        app.setStyleSheet(DARK_QSS)
        app.setQuitOnLastWindowClosed(False)

        window = SaveFinderWindow()

        # Start local IPC server so future launches restore this window.
        QLocalServer.removeServer(_SINGLE_INSTANCE_SERVER_NAME)
        ipc_server = QLocalServer(window)

        def _on_ipc_connection():
            show_requested = False
            while ipc_server.hasPendingConnections():
                conn = ipc_server.nextPendingConnection()
                if conn is not None:
                    conn.waitForReadyRead(100)
                    data = bytes(conn.readAll())
                    if b"SHOW" in data:
                        show_requested = True
                    conn.disconnectFromServer()
                    conn.deleteLater()
            if show_requested:
                window._restore_from_tray()

        ipc_server.newConnection.connect(_on_ipc_connection)
        ipc_server.listen(_SINGLE_INSTANCE_SERVER_NAME)
        window._ipc_server = ipc_server
        app.aboutToQuit.connect(ipc_server.close)

        if start_minimized:
            window._minimize_to_tray()
        else:
            window.show()
            window.raise_()
            window.activateWindow()
        rc = app.exec()
        ipc_server.close()
        # Force-exit after Qt's event loop has cleanly shut down so blocked
        # Windows watchdog (ReadDirectoryChangesW) or HTTP threads can never
        # leave a ghost python.exe process behind.
        os._exit(rc)
    except Exception:
        tb = traceback.format_exc()
        if sys.stderr is not None:
            print(tb, file=sys.stderr, flush=True)
        try:
            with open(os.path.join(get_app_dir(), "save_finder.log"), "a", encoding="utf-8") as fh:
                fh.write(f"\n--- Crash {datetime.now().isoformat()} ---\n{tb}\n")
        except Exception:
            pass
        raise


if __name__ == "__main__":
    main()
