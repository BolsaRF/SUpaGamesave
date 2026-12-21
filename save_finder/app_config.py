import configparser
import os
import sys
from datetime import datetime

# App settings file
APP_SETTINGS_FILE = "save_finder.ini"
APP_SETTINGS_SECTION = "app"
APP_SETTINGS_SELECTED_PROFILE = "selected_profile"
APP_SETTINGS_STORAGE_BACKEND = "storage_backend"
APP_SETTINGS_LOCAL_ROOT = "local_backups_root"
APP_SETTINGS_AUTO_BACKUP = "auto_backup_enabled"
APP_SETTINGS_START_AT_LOGIN = "start_at_login"
APP_SETTINGS_WINDOW_GEOMETRY = "window_geometry"
APP_SETTINGS_PANEL_SPLIT = "panel_split_x"
APP_SETTINGS_TEMP_DIR = "temp_dir"
APP_SETTINGS_RETENTION_COUNT = "backup_retention_count"
APP_SETTINGS_CLEAN_RESTORE = "clean_restore"
APP_SETTINGS_LUDUSAVI_ENABLED = "ludusavi_enabled"
APP_SETTINGS_PROFILE_VIEW_MODE = "profile_view_mode"
APP_SETTINGS_PROFILE_SORT = "profile_sort_mode"
APP_SETTINGS_TRAY_NOTIFICATIONS = "tray_notifications"
APP_SETTINGS_GAME_DETECT_MODE = "game_detect_mode"
APP_SETTINGS_CLOSE_TO_TRAY = "close_to_tray"
APP_SETTINGS_AUTO_BACKUP_COOLDOWN = "auto_backup_cooldown_s"


def get_app_dir() -> str:
    """Directory for app-owned data files (settings, caches, OAuth tokens).

    When frozen with PyInstaller, resolve next to the executable so user
    config/tokens aren't buried inside an internal bundle directory.
    """
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def _get_script_dir() -> str:
    return get_app_dir()


def load_setting(settings_path: str, key: str, fallback: str | None = None) -> str | None:
    try:
        if not os.path.exists(settings_path):
            return fallback
        cfg = configparser.ConfigParser()
        cfg.read(settings_path, encoding="utf-8")
        value = cfg.get(APP_SETTINGS_SECTION, key, fallback=fallback or "")
        value = (value or "").strip()
        return value or fallback
    except Exception:
        return fallback


def save_setting(settings_path: str, key: str, value: str | None):
    try:
        cfg = configparser.ConfigParser()
        if os.path.exists(settings_path):
            cfg.read(settings_path, encoding="utf-8")
        if not cfg.has_section(APP_SETTINGS_SECTION):
            cfg.add_section(APP_SETTINGS_SECTION)
        cfg.set(APP_SETTINGS_SECTION, key, value or "")
        os.makedirs(os.path.dirname(settings_path) or ".", exist_ok=True)
        with open(settings_path, "w", encoding="utf-8") as f:
            cfg.write(f)
    except Exception:
        pass


def _resolve_windowless_python(python_exe: str) -> str:
    """Prefer pythonw.exe over python.exe on Windows so startup launches have no console window."""
    if not python_exe:
        return python_exe
    if os.path.basename(python_exe).lower() == "python.exe":
        candidate = os.path.join(os.path.dirname(python_exe), "pythonw.exe")
        if os.path.isfile(candidate):
            return candidate
    return python_exe


def set_start_at_login(enabled: bool) -> bool:
    """Enable/disable start-at-login for current user (Windows HKCU Run).

    Returns True if operation succeeded or not applicable on this platform.
    """
    if os.name != "nt":
        return False

    try:
        import winreg as reg

        key = r"Software\Microsoft\Windows\CurrentVersion\Run"
        app_name = "SaveFinder"

        if enabled:
            if getattr(sys, "frozen", False):
                cmd = f'"{sys.executable}" --minimized'
            else:
                # Run windowless Python (pythonw.exe) with the script path (top-level save_finder.py)
                py_exe = _resolve_windowless_python(sys.executable)
                repo_root = os.path.abspath(os.path.join(_get_script_dir(), ".."))
                script_path = os.path.join(repo_root, "save_finder.py")
                cmd = f'"{py_exe}" "{script_path}" --minimized'

            with reg.OpenKey(reg.HKEY_CURRENT_USER, key, 0, reg.KEY_SET_VALUE) as rk:
                reg.SetValueEx(rk, app_name, 0, reg.REG_SZ, cmd)
        else:
            try:
                with reg.OpenKey(reg.HKEY_CURRENT_USER, key, 0, reg.KEY_SET_VALUE) as rk:
                    reg.DeleteValue(rk, app_name)
            except FileNotFoundError:
                pass

        return True
    except Exception:
        return False

