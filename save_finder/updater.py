"""GitHub Releases auto-updater for SaveFinder.

Zero extra dependencies (uses urllib.request + zipfile + a tiny detached
Windows batch helper to swap SaveFinder.exe/_internal while preserving all
user data like token.json, save_finder.ini, icon_cache, and backups).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile

from . import __version__
from .app_config import get_app_dir

GITHUB_REPO = "BolsaRF/SUpaGamesave"
RELEASES_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"


def parse_version(version_str: str) -> tuple[int, ...]:
    """Parse 'v1.2.3' or '1.2.3' into a comparable integer tuple."""
    cleaned = re.sub(r"^[^0-9]*", "", (version_str or "").strip())
    parts = re.findall(r"\d+", cleaned)
    return tuple(int(p) for p in parts) if parts else (0,)


def is_newer_version(latest: str, current: str = __version__) -> bool:
    """Return True if `latest` is strictly newer than `current`."""
    lat = parse_version(latest)
    cur = parse_version(current)
    max_len = max(len(lat), len(cur))
    lat_padded = lat + (0,) * (max_len - len(lat))
    cur_padded = cur + (0,) * (max_len - len(cur))
    return lat_padded > cur_padded


def parse_release_payload(payload: dict, current_version: str = __version__) -> dict | None:
    """Extract update metadata from a GitHub Release JSON dict if newer than current_version."""
    if not isinstance(payload, dict) or payload.get("draft") or payload.get("prerelease"):
        return None
    tag = str(payload.get("tag_name") or "").strip()
    if not tag or not is_newer_version(tag, current_version):
        return None

    download_url = None
    asset_name = None
    for asset in payload.get("assets") or []:
        name = str(asset.get("name") or "")
        url = str(asset.get("browser_download_url") or "")
        if name.lower().endswith(".zip") and url:
            download_url = url
            asset_name = name
            break

    return {
        "tag": tag,
        "version": tag.lstrip("vV"),
        "notes": str(payload.get("body") or "").strip(),
        "html_url": str(payload.get("html_url") or f"https://github.com/{GITHUB_REPO}/releases"),
        "download_url": download_url,
        "asset_name": asset_name,
    }


def check_for_update(
    current_version: str = __version__,
    api_url: str = RELEASES_API_URL,
    timeout: int = 8,
) -> dict | None:
    """Query GitHub Releases for a newer version. Returns update dict or None."""
    req = urllib.request.Request(
        api_url,
        headers={
            "User-Agent": f"SaveFinder/{current_version}",
            "Accept": "application/vnd.github+json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        return parse_release_payload(payload, current_version=current_version)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            # No releases published yet
            return None
        raise


def _safe_extract_zip(zip_path: str, dest_dir: str):
    abs_dest = os.path.abspath(dest_dir)
    os.makedirs(abs_dest, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            target = os.path.abspath(os.path.join(abs_dest, member.filename))
            if os.path.commonpath([abs_dest, target]) != abs_dest:
                raise ValueError(f"Unsafe zip path blocked: {member.filename}")
        zf.extractall(abs_dest)


def _find_extracted_app_root(extract_dir: str) -> str:
    """Find the folder containing SaveFinder.exe inside the extracted release zip."""
    if os.path.isfile(os.path.join(extract_dir, "SaveFinder.exe")):
        return extract_dir
    for entry in os.listdir(extract_dir):
        sub = os.path.join(extract_dir, entry)
        if os.path.isdir(sub) and os.path.isfile(os.path.join(sub, "SaveFinder.exe")):
            return sub
    return extract_dir


def download_and_stage_frozen_update(download_url: str, progress_callback=None) -> str:
    """Download and extract a release zip, returning path to the detached apply_update.bat."""
    if os.name != "nt":
        raise RuntimeError("Automatic .exe update is only supported on Windows.")
    if not getattr(sys, "frozen", False):
        raise RuntimeError("In-place .exe update only applies to packaged builds.")

    app_dir = get_app_dir()
    exe_path = os.path.abspath(sys.executable)
    staging_root = tempfile.mkdtemp(prefix="savefinder_update_")
    zip_path = os.path.join(staging_root, "update.zip")
    extract_dir = os.path.join(staging_root, "extracted")

    req = urllib.request.Request(download_url, headers={"User-Agent": f"SaveFinder/{__version__}"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        total = int(resp.headers.get("Content-Length") or 0)
        downloaded = 0
        with open(zip_path, "wb") as fh:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                fh.write(chunk)
                downloaded += len(chunk)
                if progress_callback and total > 0:
                    progress_callback("Downloading update...", min(0.95, downloaded / total))

    if progress_callback:
        progress_callback("Extracting update...", 0.98)

    _safe_extract_zip(zip_path, extract_dir)
    new_root = _find_extracted_app_root(extract_dir)

    bat_path = os.path.join(staging_root, "apply_update.bat")
    # Preserve user runtime files (token.json, save_finder.ini, icon_cache, backups, caches)
    # by only copying new SaveFinder.exe and _internal/ over the existing install folder.
    # Use `ping` instead of `timeout` (timeout fails in detached/non-interactive shells)
    # and clear PyInstaller env vars before relaunching SaveFinder.exe.
    bat_script = f"""@echo off
ping 127.0.0.1 -n 3 >nul
taskkill /F /IM SaveFinder.exe >nul 2>&1
ping 127.0.0.1 -n 2 >nul
if exist "{new_root}\\SaveFinder.exe" (
    copy /Y "{new_root}\\SaveFinder.exe" "{app_dir}\\" >nul
)
if exist "{new_root}\\_internal" (
    xcopy /E /I /Q /Y "{new_root}\\_internal" "{app_dir}\\_internal" >nul
)
set _MEIPASS=
set _MEIPASS2=
start "" /D "{app_dir}" "{exe_path}"
ping 127.0.0.1 -n 2 >nul
rmdir /S /Q "{staging_root}" >nul 2>&1
"""
    with open(bat_path, "w", encoding="utf-8") as bf:
        bf.write(bat_script)

    return bat_path


def launch_updater_script(bat_path: str):
    """Spawn the detached updater .bat so the current process can exit immediately."""
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(["cmd", "/c", bat_path], creationflags=creationflags, close_fds=True)


def run_git_pull_update(repo_dir: str) -> tuple[bool, str]:
    """Update a source checkout via `git pull --ff-only`."""
    try:
        res = subprocess.run(
            ["git", "-C", repo_dir, "pull", "--ff-only"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        out = (res.stdout or "") + (res.stderr or "")
        return res.returncode == 0, out.strip()
    except Exception as e:
        return False, str(e)
