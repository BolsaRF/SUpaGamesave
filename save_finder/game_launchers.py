"""Per-profile game executable / Steam URI launcher storage and execution."""
from __future__ import annotations

import ctypes
import json
import os
import re
import subprocess
import sys
import webbrowser

from .app_config import get_app_dir

_LAUNCHERS_FILENAME = "game_launchers.json"

_IGNORE_EXE_SUBSTRINGS = (
    "unins",
    "setup",
    "install",
    "redist",
    "vcredist",
    "dxsetup",
    "ueprereq",
    "crashreport",
    "crashhandler",
    "unitycrashhandler",
    "epicwebhelper",
    "cefprocess",
    "updater",
    "easyanticheat_setup",
    "battleye",
)


def _launchers_path() -> str:
    return os.path.join(get_app_dir(), _LAUNCHERS_FILENAME)


def _norm_key(profile_name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (profile_name or "").lower())


def _load_all() -> dict:
    try:
        with open(_launchers_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_all(data: dict):
    try:
        os.makedirs(os.path.dirname(_launchers_path()) or ".", exist_ok=True)
        with open(_launchers_path(), "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception:
        pass


def get_launcher(profile_name: str) -> dict | None:
    """Return saved launcher dict {'type': 'exe'|'steam', 'target': ...} or None."""
    key = _norm_key(profile_name)
    if not key:
        return None
    entry = _load_all().get(key)
    if not isinstance(entry, dict) or not entry.get("target"):
        return None
    if entry.get("type") == "exe" and not os.path.isfile(str(entry["target"])):
        return None
    return entry


def set_exe_launcher(profile_name: str, exe_path: str) -> dict:
    """Bind a local game .exe to a profile."""
    key = _norm_key(profile_name)
    if not key:
        raise ValueError("Invalid profile name")
    norm_exe = os.path.normpath(os.path.abspath(exe_path))
    if not os.path.isfile(norm_exe):
        raise FileNotFoundError(norm_exe)
    entry = {"type": "exe", "target": norm_exe, "label": os.path.basename(norm_exe)}
    data = _load_all()
    data[key] = entry
    _save_all(data)
    return entry


def set_steam_launcher(profile_name: str, app_id: str) -> dict:
    """Bind a steam://rungameid/<app_id> URI to a profile."""
    key = _norm_key(profile_name)
    if not key:
        raise ValueError("Invalid profile name")
    clean_id = re.sub(r"[^0-9]", "", str(app_id or ""))
    if not clean_id:
        raise ValueError("Invalid Steam AppID")
    entry = {"type": "steam", "target": f"steam://rungameid/{clean_id}", "label": f"Steam #{clean_id}"}
    data = _load_all()
    data[key] = entry
    _save_all(data)
    return entry


def clear_launcher(profile_name: str):
    key = _norm_key(profile_name)
    if not key:
        return
    data = _load_all()
    if key in data:
        del data[key]
        _save_all(data)


def rename_launcher(old_name: str, new_name: str):
    old_k = _norm_key(old_name)
    new_k = _norm_key(new_name)
    if not old_k or not new_k or old_k == new_k:
        return
    data = _load_all()
    if old_k in data:
        data[new_k] = data.pop(old_k)
        _save_all(data)


def find_best_game_exe(game_directory: str, max_depth: int = 3) -> str | None:
    """Heuristically pick the main game executable inside game_directory."""
    if not game_directory or not os.path.isdir(game_directory):
        return None

    abs_root = os.path.abspath(game_directory)
    root_sep_count = abs_root.count(os.sep)
    folder_tokens = set(re.findall(r"[a-z0-9]+", os.path.basename(abs_root).lower()))

    candidates: list[tuple[int, int, str]] = []
    for dirpath, dirnames, files in os.walk(abs_root, topdown=True):
        depth = dirpath.count(os.sep) - root_sep_count
        if depth >= max_depth:
            dirnames[:] = []

        for fn in files:
            if not fn.lower().endswith(".exe"):
                continue
            low = fn.lower()
            if any(bad in low for bad in _IGNORE_EXE_SUBSTRINGS):
                continue

            full_path = os.path.join(dirpath, fn)
            try:
                size = os.path.getsize(full_path)
            except Exception:
                size = 0

            score = 0
            if depth == 0:
                score += 40
            if "-win64-shipping.exe" in low or "-win32-shipping.exe" in low:
                score += 50
            stem_tokens = set(re.findall(r"[a-z0-9]+", os.path.splitext(low)[0]))
            if folder_tokens and (folder_tokens & stem_tokens):
                score += 35
            if "launcher" in low:
                score -= 15

            candidates.append((score, size, full_path))

    if not candidates:
        return None
    candidates.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return os.path.normpath(candidates[0][2])


def _clean_launch_env() -> dict[str, str]:
    """Return an environment stripped of PyInstaller/Qt variables that can crash launched games."""
    env = dict(os.environ)
    meipass = getattr(sys, "_MEIPASS", None)
    for k in list(env.keys()):
        ku = k.upper()
        if ku in ("_MEIPASS", "_MEIPASS2", "PYTHONHOME", "PYTHONPATH") or ku.startswith(("QT_", "PYSIDE")):
            env.pop(k, None)
    if meipass and "PATH" in env:
        norm_mei = os.path.normcase(os.path.abspath(meipass))
        parts = [
            p for p in env["PATH"].split(os.pathsep)
            if p and os.path.normcase(os.path.abspath(p)) != norm_mei
        ]
        env["PATH"] = os.pathsep.join(parts)
    return env


def launch_game_entry(entry: dict) -> None:
    """Launch a game from a saved launcher dict (detached from SaveFinder)."""
    if not isinstance(entry, dict) or not entry.get("target"):
        raise ValueError("Missing game launcher target.")

    kind = entry.get("type", "exe")
    target = str(entry["target"])

    if kind == "steam" or target.lower().startswith("steam://"):
        if os.name == "nt":
            os.startfile(target)  # type: ignore[attr-defined]
        else:
            webbrowser.open(target)
        return

    if not os.path.isfile(target):
        raise FileNotFoundError(f"Game executable not found: {target}")

    cwd = os.path.dirname(target) or None
    if os.name == "nt":
        # Use Windows ShellExecuteW — the exact same API Windows Explorer uses on double-click.
        # Avoids DETACHED_PROCESS & inherited PyInstaller/Qt env vars that crash Unity/Unreal games.
        rc = ctypes.windll.shell32.ShellExecuteW(None, "open", target, None, cwd, 1)
        if rc > 32:
            return
        # Fallback if ShellExecuteW fails for any reason
        subprocess.Popen(
            [target],
            cwd=cwd,
            env=_clean_launch_env(),
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            close_fds=True,
        )
        return

    subprocess.Popen([target], cwd=cwd, env=_clean_launch_env(), close_fds=True)
