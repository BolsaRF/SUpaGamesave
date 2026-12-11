"""Optional Ludusavi manifest integration for accurate game save path lookup.

Downloads and indexes the community-maintained Ludusavi manifest
(https://github.com/mtkennerly/ludusavi-manifest) into a compact local JSON
cache with zero third-party dependencies. Falls back gracefully when offline.
"""
from __future__ import annotations

import glob
import json
import os
import re
import time
import urllib.request

from .app_config import get_app_dir

LUDUSAVI_MANIFEST_URL = (
    "https://raw.githubusercontent.com/mtkennerly/ludusavi-manifest/master/data/manifest.yaml"
)
_INDEX_FILENAME = "ludusavi_index.json"


def _index_cache_path() -> str:
    return os.path.join(get_app_dir(), _INDEX_FILENAME)


def normalize_game_title(name: str) -> str:
    """Normalize a game title for fuzzy exact-match lookup."""
    s = (name or "").lower().strip()
    s = re.sub(r"['’`]", "", s)
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return s


def _unquote_yaml_scalar(raw: str) -> str:
    s = raw.strip()
    if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'")):
        if s[0] == '"':
            try:
                return json.loads(s)
            except Exception:
                return s[1:-1]
        return s[1:-1].replace("''", "'")
    return s


def parse_ludusavi_yaml(yaml_text: str) -> dict:
    """Parse Ludusavi's manifest.yaml into a compact lookup index.

    Extracts Windows-applicable save paths keyed by both Steam AppID and
    normalized game name without requiring PyYAML.
    """
    by_steam_id: dict[str, list[str]] = {}
    by_name: dict[str, list[str]] = {}

    current_game: str | None = None
    current_section: str | None = None
    current_steam_id: str | None = None
    # List of (path_str, tags_list, os_list)
    current_files: list[tuple[str, list[str], list[str]]] = []

    active_file_path: str | None = None
    active_tags: list[str] = []
    active_os: list[str] = []
    active_sub: str | None = None  # "tags" or "when"

    def _flush_file():
        nonlocal active_file_path, active_tags, active_os, active_sub
        if active_file_path is not None:
            current_files.append((active_file_path, list(active_tags), list(active_os)))
        active_file_path = None
        active_tags = []
        active_os = []
        active_sub = None

    def _flush_game():
        nonlocal current_game, current_steam_id, current_files
        _flush_file()
        if not current_game or not current_files:
            current_game = None
            current_steam_id = None
            current_files = []
            return

        windows_save_paths: list[str] = []
        for path_str, tags, os_list in current_files:
            # Keep if no OS filter or Windows is included
            if os_list and "windows" not in os_list:
                continue
            # Keep if tagged as save or untagged (exclude pure config-only when tags exist)
            if tags and "save" not in tags:
                continue
            windows_save_paths.append(path_str)

        if windows_save_paths:
            deduped = list(dict.fromkeys(windows_save_paths))
            norm_name = normalize_game_title(current_game)
            if norm_name:
                by_name[norm_name] = deduped
            if current_steam_id:
                by_steam_id[current_steam_id] = deduped

        current_game = None
        current_steam_id = None
        current_files = []

    for line in yaml_text.splitlines():
        if not line or line.lstrip().startswith("#"):
            continue

        indent = len(line) - len(line.lstrip(" "))
        stripped = line.strip()

        # Top-level game entry (indent 0, ends with ':')
        if indent == 0 and stripped.endswith(":"):
            _flush_game()
            current_game = _unquote_yaml_scalar(stripped[:-1])
            current_section = None
            continue

        if current_game is None:
            continue

        # Level 1 section under game (indent 2)
        if indent == 2:
            _flush_file()
            if stripped == "files:":
                current_section = "files"
            elif stripped == "steam:":
                current_section = "steam"
            else:
                current_section = None
            continue

        if current_section == "steam" and indent == 4:
            if stripped.startswith("id:"):
                val = stripped[3:].strip()
                if val.isdigit():
                    current_steam_id = val
            continue

        if current_section == "files":
            if indent == 4 and stripped.endswith(":"):
                _flush_file()
                active_file_path = _unquote_yaml_scalar(stripped[:-1])
                continue

            if active_file_path is None:
                continue

            if indent == 6:
                if stripped == "tags:":
                    active_sub = "tags"
                elif stripped == "when:":
                    active_sub = "when"
                else:
                    active_sub = None
            elif indent == 8 and stripped.startswith("- "):
                item = stripped[2:].strip()
                if active_sub == "tags":
                    active_tags.append(_unquote_yaml_scalar(item).lower())
                elif active_sub == "when":
                    if item.startswith("os:"):
                        active_os.append(_unquote_yaml_scalar(item[3:]).lower())
            elif indent == 10 and active_sub == "when" and stripped.startswith("os:"):
                active_os.append(_unquote_yaml_scalar(stripped[3:]).lower())

    _flush_game()
    return {
        "updated_at": time.time(),
        "by_steam_id": by_steam_id,
        "by_name": by_name,
    }


def load_cached_index(max_age_days: int = 14) -> dict | None:
    cache_path = _index_cache_path()
    if not os.path.isfile(cache_path):
        return None
    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        updated_at = float(data.get("updated_at", 0))
        if max_age_days > 0 and (time.time() - updated_at) > max_age_days * 86400:
            return None
        if isinstance(data.get("by_steam_id"), dict) and isinstance(data.get("by_name"), dict):
            return data
    except Exception:
        return None
    return None


def refresh_manifest_index(log_callback=None, timeout: int = 15) -> dict | None:
    """Download the Ludusavi manifest and write the compact local JSON index."""
    if log_callback:
        log_callback("   [LUDUSAVI] Downloading community save-path manifest...\n")
    try:
        req = urllib.request.Request(
            LUDUSAVI_MANIFEST_URL,
            headers={"User-Agent": "SaveFinder/1.0"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw_yaml = resp.read().decode("utf-8", errors="replace")
        index = parse_ludusavi_yaml(raw_yaml)
        cache_path = _index_cache_path()
        os.makedirs(os.path.dirname(cache_path) or ".", exist_ok=True)
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(index, f)
        if log_callback:
            log_callback(
                f"   [LUDUSAVI] Indexed {len(index['by_name'])} games "
                f"({len(index['by_steam_id'])} with Steam IDs).\n"
            )
        return index
    except Exception as e:
        if log_callback:
            log_callback(f"   [LUDUSAVI] Could not refresh manifest (offline or error): {e}\n")
        return None


def ensure_manifest_index(log_callback=None, max_age_days: int = 14) -> dict | None:
    cached = load_cached_index(max_age_days=max_age_days)
    if cached is not None:
        return cached
    return refresh_manifest_index(log_callback=log_callback)


def resolve_ludusavi_path(pattern: str, game_directory: str | None = None) -> list[str]:
    """Expand Ludusavi placeholders and wildcards into existing local directories."""
    if not pattern:
        return []

    user_profile = os.environ.get("USERPROFILE", os.path.expanduser("~"))
    appdata = os.environ.get("APPDATA", os.path.join(user_profile, "AppData", "Roaming"))
    local_appdata = os.environ.get("LOCALAPPDATA", os.path.join(user_profile, "AppData", "Local"))
    locallow = os.path.join(user_profile, "AppData", "LocalLow")
    documents = os.path.join(user_profile, "Documents")
    public_dir = os.environ.get("PUBLIC", r"C:\Users\Public")
    program_data = os.environ.get("PROGRAMDATA", r"C:\ProgramData")
    win_dir = os.environ.get("WINDIR", r"C:\Windows")

    replacements = {
        "<winAppData>": appdata,
        "<winLocalAppData>": local_appdata,
        "<winLocalAppDataLow>": locallow,
        "<winDocuments>": documents,
        "<winPublic>": public_dir,
        "<winProgramData>": program_data,
        "<winDir>": win_dir,
        "<home>": user_profile,
        "<storeUserId>": "*",
        "<osUserName>": os.path.basename(user_profile.rstrip("\\/")),
    }
    if game_directory:
        norm_game = os.path.normpath(game_directory)
        replacements["<base>"] = norm_game
        replacements["<game>"] = os.path.basename(norm_game)
        replacements["<root>"] = os.path.dirname(norm_game)

    expanded = pattern
    for token, value in replacements.items():
        if token in expanded:
            expanded = expanded.replace(token, value)

    # Skip unresolved placeholders (e.g. Linux/Proton-only tokens)
    if "<" in expanded and ">" in expanded:
        return []

    expanded = os.path.normpath(expanded)
    matches: list[str] = []

    if any(ch in expanded for ch in ("*", "?", "[")):
        for hit in glob.glob(expanded):
            if os.path.isdir(hit):
                matches.append(os.path.normpath(hit))
            elif os.path.isfile(hit):
                matches.append(os.path.normpath(os.path.dirname(hit)))
    else:
        if os.path.isdir(expanded):
            matches.append(expanded)
        elif os.path.isfile(expanded):
            matches.append(os.path.dirname(expanded))

    return list(dict.fromkeys(matches))


def lookup_ludusavi_saves(
    game_directory: str,
    app_id: str | None = None,
    game_name_hints: list[str] | None = None,
    log_callback=None,
    index: dict | None = None,
) -> list[str]:
    """Look up verified existing save directories for a game using the Ludusavi index."""
    idx = index if index is not None else ensure_manifest_index(log_callback=log_callback)
    if not idx:
        return []

    patterns: list[str] = []
    if app_id and str(app_id).strip() in idx.get("by_steam_id", {}):
        patterns.extend(idx["by_steam_id"][str(app_id).strip()])
        if log_callback:
            log_callback(f"   [LUDUSAVI] Matched Steam AppID {app_id} in manifest.\n")

    if not patterns:
        raw_folder = os.path.basename(os.path.normpath(game_directory))
        cleaned_folder = re.sub(
            r"[._\s-](v\d+|build|update|patch|repack|edition|goty).*$",
            "",
            raw_folder,
            flags=re.IGNORECASE,
        )
        candidates = [raw_folder, cleaned_folder] + list(game_name_hints or [])
        by_name = idx.get("by_name", {})
        for cand in candidates:
            norm = normalize_game_title(cand)
            if norm and norm in by_name:
                patterns.extend(by_name[norm])
                if log_callback:
                    log_callback(f"   [LUDUSAVI] Matched title '{cand}' in manifest.\n")
                break

    found_dirs: list[str] = []
    for pat in patterns:
        for resolved in resolve_ludusavi_path(pat, game_directory=game_directory):
            if os.path.isdir(resolved):
                found_dirs.append(resolved)

    return list(dict.fromkeys(found_dirs))
