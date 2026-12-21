"""Zero-config Windows game launch/exit detector.

Uses built-in Win32 ctypes APIs (no extra pip dependencies, no admin rights)
to detect when a game is played and exited, then hands the game's root folder
to SaveFinder's scanner.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes
import json
import os
import re
import time

from .app_config import get_app_dir
from .game_icons import normalize_game_match_key

_SEEN_GAMES_FILE = "seen_games.json"
_EXCLUDED_GAMES_FILE = "excluded_games.json"

# Common non-game executables that should never be treated as games
_IGNORED_EXES = {
    "explorer.exe", "searchhost.exe", "shellexperiencehost.exe", "startmenuexperiencehost.exe",
    "applicationframehost.exe", "taskmgr.exe", "cmd.exe", "powershell.exe", "pwsh.exe",
    "windowsterminal.exe", "conhost.exe", "msiexec.exe", "regedit.exe", "mmc.exe",
    "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe", "arc.exe",
    "discord.exe", "slack.exe", "teams.exe", "ms-teams.exe", "telegram.exe", "whatsapp.exe",
    "spotify.exe", "vlc.exe", "mpv.exe", "mpc-hc64.exe", "mpc-be64.exe", "potplayermini64.exe",
    "code.exe", "cursor.exe", "antigravity.exe", "devenv.exe", "pycharm64.exe", "idea64.exe",
    "notepad.exe", "notepad++.exe", "sublime_text.exe",
    "steam.exe", "steamwebhelper.exe", "epicgameslauncher.exe", "upc.exe", "eadesktop.exe",
    "galaxyclient.exe", "playnite.desktopapp.exe", "playnite.fullscreenapp.exe",
    "battle.net.exe", "riotclientservices.exe", "xboxpcapp.exe", "gamingservices.exe",
    "obs64.exe", "obs32.exe", "nvidia share.exe", "nvcontainer.exe", "geforceexperience.exe",
    "nvidia app.exe", "nvidia overlay.exe", "wallpaper32.exe", "wallpaper64.exe", "ui32.exe",
    "legionspace.exe", "stove.exe", "stovelauncher.exe",
    "python.exe", "pythonw.exe", "savefinder.exe",
    "winword.exe", "excel.exe", "powerpnt.exe", "outlook.exe", "acrobat.exe",
    "photoshop.exe", "premiere.exe", "afterfx.exe", "blender.exe", "gimp-2.10.exe",
    "7zfm.exe", "winrar.exe", "qbittorrent.exe", "everything.exe",
}

# Subfolder names that sit below the real game root (walk upward past these)
_BIN_SUBDIRS = {
    "bin", "bin64", "bin32", "binaries", "win64", "win32", "x64", "x86",
    "shipping", "release", "retail", "game", "client", "launcher", "system",
    "engine", "windows", "windowsnoeditor",
}

# Specific filenames/DLLs that strongly identify a game folder
_GAME_FINGERPRINT_FILES = {
    "unityplayer.dll", "gameassembly.dll",
    "steam_api.dll", "steam_api64.dll", "steam_emu.ini", "steam_api.ini", "steam_api64.ini",
    "flt.ini", "tenoke.ini", "rune.ini", "epic_emu.ini", "uplay_emu.ini",
    "uplay_r1_loader.dll", "uplay_r1_loader64.dll", "uplay_r2_loader.dll", "uplay_r2_loader64.dll",
    "eossdk-win64-shipping.dll", "eossdk-win32-shipping.dll",
    "galaxy.dll", "galaxy64.dll",
    "bink2w64.dll", "binkw64.dll", "binkw32.dll",
    "fmod.dll", "fmod64.dll", "fmodstudio.dll",
    "nvngx_dlss.dll", "amd_fidelityfx_dx12.dll",
    "xinput1_3.dll", "xinput1_4.dll",
    "data.win",  # GameMaker
}

_GAME_ASSET_EXTENSIONS = {
    ".pak", ".pck", ".vpk", ".bsa", ".ba2", ".forge", ".rpf", ".rgss3a", ".rgss2a", ".rgssad",
}


def get_steam_library_folders() -> list[str]:
    """Read Steam's libraryfolders.vdf to discover all Steam steamapps/common roots."""
    if os.name != "nt":
        return []
    steam_path = None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            val, _ = winreg.QueryValueEx(key, "SteamPath")
            if val and os.path.isdir(val):
                steam_path = os.path.normpath(val)
    except Exception:
        pass

    if not steam_path:
        for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
            if base and os.path.isdir(os.path.join(base, "Steam")):
                steam_path = os.path.join(base, "Steam")
                break

    if not steam_path:
        return []

    roots: list[str] = []
    default_common = os.path.join(steam_path, "steamapps", "common")
    if os.path.isdir(default_common):
        roots.append(os.path.normcase(os.path.abspath(default_common)))

    vdf_path = os.path.join(steam_path, "steamapps", "libraryfolders.vdf")
    if os.path.isfile(vdf_path):
        try:
            with open(vdf_path, "r", encoding="utf-8", errors="replace") as vf:
                text = vf.read()
            for match in re.finditer(r'"path"\s+"([^"]+)"', text):
                lib = match.group(1).replace("\\\\", "\\")
                common = os.path.join(lib, "steamapps", "common")
                if os.path.isdir(common):
                    roots.append(os.path.normcase(os.path.abspath(common)))
        except Exception:
            pass

    return list(dict.fromkeys(roots))


def _is_system_or_app_path(exe_path: str) -> bool:
    norm = os.path.normcase(os.path.abspath(exe_path))
    windir = os.path.normcase(os.environ.get("WINDIR", r"C:\Windows"))
    if norm.startswith(windir + os.sep):
        return True
    local_app = os.path.normcase(os.environ.get("LOCALAPPDATA", ""))
    if local_app:
        for sub in ("programs", "microsoft", "packages", "discord", "google"):
            if norm.startswith(os.path.join(local_app, sub) + os.sep):
                return True
    for pf in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")):
        if pf:
            pf_norm = os.path.normcase(pf)
            for sub in (
                "windowsapps", "common files", "microsoft", "google", "mozilla firefox",
                "videolan", "nvidia corporation", "lenovo", "razer", "corsair", "asus",
            ):
                if norm.startswith(os.path.join(pf_norm, sub) + os.sep):
                    return True
    for bad_seg in (
        f"{os.sep}wallpaper_engine{os.sep}",
        f"{os.sep}legionspace{os.sep}",
        f"{os.sep}nvidia app{os.sep}",
        f"{os.sep}smilegate{os.sep}stove{os.sep}",
    ):
        if bad_seg in norm:
            return True
    return False


def _has_game_fingerprints(folder: str) -> bool:
    """Return True if folder contains clear game engine / loader / asset files."""
    try:
        entries = os.listdir(folder)
    except Exception:
        return False

    for entry in entries:
        low = entry.lower()
        if low in _GAME_FINGERPRINT_FILES:
            return True
        if low.startswith(("physx", "fmod", "wwise", "bink", "uplay_r", "eossdk")):
            if low.endswith(".dll"):
                return True
        _, ext = os.path.splitext(low)
        if ext in _GAME_ASSET_EXTENSIONS:
            return True
        if low == "engine" and os.path.isdir(os.path.join(folder, entry)):
            return True
        if low.endswith("_data") and os.path.isdir(os.path.join(folder, entry)):
            return True
        if low == "renpy" and os.path.isdir(os.path.join(folder, entry)):
            return True
    return False


def _resolve_game_root(exe_path: str, steam_common_roots: list[str]) -> str:
    """Walk upward from exe_path past Binaries/Win64/bin/etc. to find the game's root folder."""
    abs_exe = os.path.abspath(exe_path)
    exe_norm = os.path.normcase(abs_exe)

    # If inside a Steam steamapps/common/<GameFolder>/..., return <GameFolder> directly!
    for common in steam_common_roots:
        prefix = common + os.sep
        if exe_norm.startswith(prefix):
            rel = abs_exe[len(prefix):]
            first = rel.split(os.sep)[0]
            if first:
                return os.path.join(common, first)

    cur = os.path.dirname(abs_exe)
    # Walk up at most 4 levels while inside known binary/engine subfolders
    for _ in range(4):
        base = os.path.basename(cur).lower()
        parent = os.path.dirname(cur)
        if not parent or parent == cur:
            break
        # Unreal layout: <Root>/<Project>/Binaries/Win64/Exe.exe -> parent of Binaries -> <Root>
        if base in _BIN_SUBDIRS:
            cur = parent
            continue
        # If parent has an "Engine" directory, parent is the true Unreal root
        if os.path.isdir(os.path.join(parent, "Engine")):
            cur = parent
            continue
        break

    return cur


def detect_game_root_from_exe(
    exe_path: str,
    is_fullscreen: bool = False,
    steam_common_roots: list[str] | None = None,
) -> str | None:
    """Determine if exe_path belongs to a game and return its root directory, else None."""
    if not exe_path or not os.path.isfile(exe_path):
        return None

    exe_name = os.path.basename(exe_path).lower()
    if exe_name in _IGNORED_EXES:
        return None
    if any(tok in exe_name for tok in ("unins", "setup", "install", "updater", "crash", "redist")):
        return None
    if _is_system_or_app_path(exe_path):
        return None

    # 0. Respect user-configured exclusions (excluded_games.json)
    if is_user_excluded(exe_path):
        return None

    steam_roots = steam_common_roots if steam_common_roots is not None else get_steam_library_folders()
    exe_norm = os.path.normcase(os.path.abspath(exe_path))

    # 1. Inside a known Steam library -> definitely a game
    for common in steam_roots:
        if exe_norm.startswith(common + os.sep):
            root = _resolve_game_root(exe_path, steam_roots)
            return None if is_user_excluded(exe_path, root) else root

    # 2. Check game fingerprints in exe dir and resolved game root
    exe_dir = os.path.dirname(os.path.abspath(exe_path))
    game_root = _resolve_game_root(exe_path, steam_roots)
    if is_user_excluded(exe_path, game_root):
        return None
    if "-win64-shipping.exe" in exe_name or "-win32-shipping.exe" in exe_name:
        return game_root
    if _has_game_fingerprints(exe_dir) or (game_root != exe_dir and _has_game_fingerprints(game_root)):
        return game_root

    # 3. Fullscreen fallback for standalone/retro/indie games not in system dirs
    if is_fullscreen:
        return game_root

    return None


def get_foreground_process_info() -> tuple[int | None, str | None, bool]:
    """Return (pid, exe_path, is_fullscreen) for the current Windows foreground window."""
    if os.name != "nt":
        return None, None, False
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32

        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None, None, False

        pid = ctypes.wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return None, None, False

        # PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = kernel32.OpenProcess(0x1000, False, pid.value)
        if not handle:
            return pid.value, None, False
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = ctypes.wintypes.DWORD(len(buf))
            if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return pid.value, None, False
            exe_path = buf.value
        finally:
            kernel32.CloseHandle(handle)

        # Check if window covers its monitor (exclusive fullscreen OR borderless
        # windowed fullscreen, including on secondary monitors with different resolutions)
        is_fullscreen = False
        try:
            rect = ctypes.wintypes.RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                w = rect.right - rect.left
                h = rect.bottom - rect.top

                class _MONITORINFO(ctypes.Structure):
                    _fields_ = [
                        ("cbSize", ctypes.wintypes.DWORD),
                        ("rcMonitor", ctypes.wintypes.RECT),
                        ("rcWork", ctypes.wintypes.RECT),
                        ("dwFlags", ctypes.wintypes.DWORD),
                    ]

                # MONITOR_DEFAULTTONEAREST = 2
                hmon = user32.MonitorFromWindow(hwnd, 2)
                mi = _MONITORINFO()
                mi.cbSize = ctypes.sizeof(_MONITORINFO)
                if hmon and user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                    mw = mi.rcMonitor.right - mi.rcMonitor.left
                    mh = mi.rcMonitor.bottom - mi.rcMonitor.top
                else:
                    mw = user32.GetSystemMetrics(0)
                    mh = user32.GetSystemMetrics(1)

                if mw > 0 and mh > 0 and w >= mw - 24 and h >= mh - 64:
                    is_fullscreen = True
        except Exception:
            pass

        return pid.value, exe_path, is_fullscreen
    except Exception:
        return None, None, False


def is_pid_running(pid: int) -> bool:
    """Check if a Windows PID is still alive."""
    if os.name != "nt" or not pid:
        return False
    try:
        kernel32 = ctypes.windll.kernel32
        # PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        try:
            exit_code = ctypes.wintypes.DWORD()
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return exit_code.value == 259  # STILL_ACTIVE
            return False
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return False


def _excluded_games_path() -> str:
    return os.path.join(get_app_dir(), _EXCLUDED_GAMES_FILE)


def load_excluded_entries() -> set[str]:
    """Load user-configured Auto-Detect exclusions (exe names, exe paths, or folder paths)."""
    try:
        with open(_excluded_games_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, list):
                out: set[str] = set()
                for item in data:
                    s = str(item or "").strip()
                    if not s:
                        continue
                    if os.sep in s or "/" in s or ":" in s:
                        out.add(os.path.normcase(os.path.abspath(s)))
                    else:
                        out.add(s.lower())
                return out
    except Exception:
        pass
    return set()


def save_excluded_entries(entries: set[str] | list[str]):
    cleaned: set[str] = set()
    for item in entries or []:
        s = str(item or "").strip()
        if not s:
            continue
        if os.sep in s or "/" in s or ":" in s:
            cleaned.add(os.path.normcase(os.path.abspath(s)))
        else:
            cleaned.add(s.lower())
    try:
        os.makedirs(os.path.dirname(_excluded_games_path()) or ".", exist_ok=True)
        with open(_excluded_games_path(), "w", encoding="utf-8") as f:
            json.dump(sorted(cleaned), f, indent=2)
    except Exception:
        pass


def is_user_excluded(
    exe_path: str,
    game_root: str | None = None,
    excluded: set[str] | None = None,
) -> bool:
    """Return True if exe_path or game_root matches any user exclusion entry."""
    items = excluded if excluded is not None else load_excluded_entries()
    if not items or not exe_path:
        return False
    exe_base = os.path.basename(exe_path).lower()
    if exe_base in items:
        return True
    norm_exe = os.path.normcase(os.path.abspath(exe_path))
    if norm_exe in items:
        return True
    norm_root = os.path.normcase(os.path.abspath(game_root)) if game_root else ""
    if norm_root and norm_root in items:
        return True
    for entry in items:
        if os.sep in entry or ":" in entry:
            prefix = entry.rstrip("\\/") + os.sep
            if norm_exe.startswith(prefix) or (norm_root and norm_root.startswith(prefix)):
                return True
    return False


def list_running_user_apps() -> list[dict]:
    """Enumerate currently running non-system Windows user apps (zero extra dependencies)."""
    if os.name != "nt":
        return []
    try:
        kernel32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi

        arr_size = 4096
        pids = (ctypes.wintypes.DWORD * arr_size)()
        bytes_returned = ctypes.wintypes.DWORD()
        if not psapi.EnumProcesses(ctypes.byref(pids), ctypes.sizeof(pids), ctypes.byref(bytes_returned)):
            return []

        count = bytes_returned.value // ctypes.sizeof(ctypes.wintypes.DWORD)
        windir = os.path.normcase(os.environ.get("WINDIR", r"C:\Windows")) + os.sep
        seen_exes: set[str] = set()
        results: list[dict] = []

        for i in range(count):
            pid = int(pids[i])
            if pid <= 4:
                continue
            handle = kernel32.OpenProcess(0x1000, False, pid)
            if not handle:
                continue
            try:
                buf = ctypes.create_unicode_buffer(1024)
                size = ctypes.wintypes.DWORD(len(buf))
                if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                    continue
                exe_path = buf.value
            finally:
                kernel32.CloseHandle(handle)

            if not exe_path:
                continue
            norm_exe = os.path.normcase(os.path.abspath(exe_path))
            if norm_exe in seen_exes:
                continue
            # Filter out Windows core system processes and SaveFinder itself
            if norm_exe.startswith(windir):
                continue
            exe_name = os.path.basename(exe_path)
            if exe_name.lower() in {"savefinder.exe", "python.exe", "pythonw.exe", "conhost.exe"}:
                continue

            seen_exes.add(norm_exe)
            folder = os.path.dirname(os.path.abspath(exe_path))
            results.append(
                {
                    "name": exe_name,
                    "folder_name": os.path.basename(folder),
                    "exe_path": os.path.normpath(exe_path),
                    "norm_exe": norm_exe,
                    "folder_path": folder,
                }
            )

        results.sort(key=lambda d: (d["name"].lower(), d["exe_path"].lower()))
        return results
    except Exception:
        return []


def seed_initial_exclusions_if_needed() -> int:
    """On first launch (when excluded_games.json doesn't exist yet), automatically
    exclude currently running background non-game apps so a fresh PC needs zero setup.

    Returns the number of auto-excluded apps (0 if already initialized).
    """
    path = _excluded_games_path()
    if os.path.exists(path):
        return 0

    running = list_running_user_apps()
    steam_roots = get_steam_library_folders()
    initial: set[str] = set()
    for app in running:
        exe_path = app.get("exe_path") or ""
        if not exe_path:
            continue
        # Safety check: never auto-exclude a real game that happens to be open on first launch
        if detect_game_root_from_exe(exe_path, is_fullscreen=False, steam_common_roots=steam_roots) is not None:
            continue
        initial.add(app["norm_exe"])

    save_excluded_entries(initial)
    return len(initial)


def _seen_games_path() -> str:
    return os.path.join(get_app_dir(), _SEEN_GAMES_FILE)


def load_seen_games() -> set[str]:
    try:
        with open(_seen_games_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, list):
                return {os.path.normcase(os.path.abspath(p)) for p in data if p}
    except Exception:
        pass
    return set()


def mark_game_seen(game_root: str):
    seen = load_seen_games()
    seen.add(os.path.normcase(os.path.abspath(game_root)))
    try:
        os.makedirs(os.path.dirname(_seen_games_path()) or ".", exist_ok=True)
        with open(_seen_games_path(), "w", encoding="utf-8") as f:
            json.dump(sorted(seen), f, indent=2)
    except Exception:
        pass


class GameSessionTracker:
    """Polls foreground window lightly and fires a callback when an untracked game exits."""

    def __init__(self, on_game_exited, on_known_game_launched=None, on_known_game_exited=None):
        self._on_game_exited = on_game_exited
        self._on_known_game_launched = on_known_game_launched
        self._on_known_game_exited = on_known_game_exited
        self._steam_roots = get_steam_library_folders()
        # Track concurrent active game roots -> set of PIDs so a background launcher
        # or Unreal bootstrapper never blocks detecting the actual foreground game.
        self._active_sessions: dict[str, set[int]] = {}
        self._active_raw_roots: dict[str, str] = {}
        self._active_known_sessions: dict[str, set[int]] = {}
        self._active_known_profiles: dict[str, tuple[str, str]] = {}
        self._active_known_started_at: dict[str, float] = {}
        self._seen_roots: set[str] = load_seen_games()
        self.last_exe_by_root: dict[str, str] = {}

    def is_seen(self, game_root: str) -> bool:
        return os.path.normcase(os.path.abspath(game_root)) in self._seen_roots

    def mark_seen(self, game_root: str):
        norm = os.path.normcase(os.path.abspath(game_root))
        self._seen_roots.add(norm)
        mark_game_seen(game_root)

    def poll(self, known_profiles: set[str] | dict[str, str]):
        """Check active game exits AND detect any newly launched foreground game."""
        # 1. Check all tracked sessions; fire exit only when ALL PIDs for a game root have exited
        for norm_root in list(self._active_sessions.keys()):
            pids = self._active_sessions.get(norm_root) or set()
            alive = {p for p in pids if is_pid_running(p)}
            if alive:
                self._active_sessions[norm_root] = alive
            else:
                self._active_sessions.pop(norm_root, None)
                exited_root = self._active_raw_roots.pop(norm_root, None)
                if exited_root:
                    self.mark_seen(exited_root)
                    self._on_game_exited(exited_root)

        # 1b. Check tracked known-game sessions so pending auto-backups flush immediately on exit
        for norm_root in list(self._active_known_sessions.keys()):
            pids = self._active_known_sessions.get(norm_root) or set()
            alive = {p for p in pids if is_pid_running(p)}
            if alive:
                self._active_known_sessions[norm_root] = alive
            else:
                self._active_known_sessions.pop(norm_root, None)
                info = self._active_known_profiles.pop(norm_root, None)
                started_at = self._active_known_started_at.pop(norm_root, 0.0)
                if info and self._on_known_game_exited is not None:
                    prof_name, raw_root = info
                    elapsed = max(0.0, time.time() - started_at) if started_at > 0 else 0.0
                    try:
                        self._on_known_game_exited(prof_name, raw_root, elapsed)
                    except TypeError:
                        try:
                            self._on_known_game_exited(prof_name, raw_root)
                        except Exception:
                            pass
                    except Exception:
                        pass

        # 2. Always inspect the current foreground window (even if another session is open)
        pid, exe_path, is_fs = get_foreground_process_info()
        if not pid or not exe_path:
            return

        game_root = detect_game_root_from_exe(exe_path, is_fullscreen=is_fs, steam_common_roots=self._steam_roots)
        if not game_root:
            return

        # Check if a profile with this name (exact or version-agnostic) already exists.
        # Done before is_seen() so previously-seen games still auto-link their .exe once.
        norm_root = os.path.normcase(os.path.abspath(game_root))
        base_name = os.path.basename(game_root)
        exact_norm = re.sub(r"[^a-z0-9]+", "", base_name.lower())
        match_key = normalize_game_match_key(base_name)

        matched_profile: str | None = None
        if isinstance(known_profiles, dict):
            matched_profile = known_profiles.get(exact_norm) or known_profiles.get(match_key)
        else:
            if (exact_norm and exact_norm in known_profiles) or (match_key and match_key in known_profiles):
                matched_profile = base_name

        if matched_profile:
            if not self.is_seen(game_root):
                self.mark_seen(game_root)
            self._active_known_sessions.setdefault(norm_root, set()).add(pid)
            self._active_known_profiles[norm_root] = (matched_profile, game_root)
            self._active_known_started_at.setdefault(norm_root, time.time())
            prev_exe = self.last_exe_by_root.get(norm_root)
            norm_exe = os.path.normcase(os.path.abspath(exe_path))
            if prev_exe is None or os.path.normcase(os.path.abspath(prev_exe)) != norm_exe:
                self.last_exe_by_root[norm_root] = exe_path
                if self._on_known_game_launched is not None and isinstance(known_profiles, dict):
                    try:
                        self._on_known_game_launched(matched_profile, game_root, exe_path)
                    except Exception:
                        pass
            return

        if self.is_seen(game_root):
            return

        self._active_sessions.setdefault(norm_root, set()).add(pid)
        self._active_raw_roots[norm_root] = game_root
        self.last_exe_by_root[norm_root] = exe_path
