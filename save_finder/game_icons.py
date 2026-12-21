"""Fetch and locally cache real Steam game thumbnails for profile list icons.

Zero extra dependencies (uses urllib.request + Steam's public storesearch API).
Caches thumbnails under `<app_dir>/icon_cache/` so they load instantly and work
completely offline after the first fetch.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
import urllib.request

from .app_config import get_app_dir

_CACHE_DIR_NAME = "icon_cache"
_INDEX_FILE_NAME = "index.json"
_MISS_TTL_SECONDS = 7 * 86400  # retry misses after 7 days


def _cache_dir() -> str:
    return os.path.join(get_app_dir(), _CACHE_DIR_NAME)


def _index_path() -> str:
    return os.path.join(_cache_dir(), _INDEX_FILE_NAME)


_BRACKETED_TAG_RE = re.compile(
    r"(?i)\s*[\(\[]"
    r"(?:v\d|ver(?:sion)?|build|update|patch|hotfix|early[._\s-]*access|"
    r"repack|p2p|cracked|portable|gog|steam|epic|demo|beta|alpha|playtest|"
    r"fitgirl|dodi|elamigos|rune|tenoke|codex|flt)"
    r"[^\)\]]*[\)\]]"
)

_TRAILING_VERSION_TAG_RE = re.compile(
    r"(?i)(?:[._\s-]+)"
    r"(?:v\d+(?:\.\d+)*|ver(?:sion)?[._\s-]*\d+(?:\.\d+)*|"
    r"build(?:\b|[._\s-]*\d+)|update(?:\b|[._\s-]*\d+)|"
    r"patch(?:\b|[._\s-]*\d+)|hotfix(?:\b|[._\s-]*\d+)|"
    r"early[._\s-]*access|repack|p2p|cracked|portable|"
    r"gog|steam|epic|demo|beta|alpha|playtest|data|"
    r"fitgirl|dodi|elamigos|rune|tenoke|codex|flt|"
    r"goty|deluxe|ultimate|complete|edition)"
    r"(?:[._\s-].*)?$"
)


def strip_game_version_tags(name: str) -> str:
    """Strip version numbers and release/repack tags from a game or profile name.

    Examples:
        'Grounded.2.v0.4.2.1.Early.Access' -> 'Grounded.2'
        'Aether.and.Iron.Build.18293'      -> 'Aether.and.Iron'
        'ANOMALITH (v1.0.4) [RUNE]'        -> 'ANOMALITH'
    """
    s = (name or "").strip()
    if not s:
        return ""
    stripped = _BRACKETED_TAG_RE.sub("", s).strip(" ._-")
    if stripped:
        s = stripped
    stripped = _TRAILING_VERSION_TAG_RE.sub("", s).strip(" ._-")
    return stripped or s


def normalize_game_match_key(name: str) -> str:
    """Version-agnostic alphanumeric key for matching updated game folders to existing profiles.

    Examples:
        'Grounded.2.v0.4.2.1.Early.Access' -> 'grounded2'
        'Grounded.2.v0.5.0.0.Early.Access' -> 'grounded2'
        'Grounded 2 (v0.6.0)'              -> 'grounded2'
    """
    base = strip_game_version_tags(name)
    key = re.sub(r"[^a-z0-9]+", "", base.lower())
    if key:
        return key
    return re.sub(r"[^a-z0-9]+", "", (name or "").lower())


def clean_profile_name_for_search(name: str) -> str:
    """Turn a profile/folder name into a clean Steam search query.

    Examples:
        'Grounded.2.v0.4.2.1.Early.Access' -> 'Grounded 2'
        'TheOuterWorlds2'                  -> 'The Outer Worlds 2'
        'Aether.and.Iron'                  -> 'Aether and Iron'
        'Kaiju.Princess.2'                 -> 'Kaiju Princess 2'
    """
    s = strip_game_version_tags(name)
    if not s:
        return ""
    # Replace dots/underscores with spaces
    s = re.sub(r"[._]+", " ", s)
    # Split CamelCase & word-number boundaries (e.g. TheOuterWorlds2 -> The Outer Worlds 2)
    s = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", s)
    s = re.sub(r"(?<=[A-Za-z])(?=\d)", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _norm_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (name or "").lower())


def _load_index() -> dict:
    try:
        with open(_index_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_index(index: dict):
    try:
        os.makedirs(_cache_dir(), exist_ok=True)
        with open(_index_path(), "w", encoding="utf-8") as f:
            json.dump(index, f, indent=2)
    except Exception:
        pass


def get_cached_icon_path(profile_name: str) -> str | None:
    """Return local cached image path if already downloaded at header/custom quality, else None."""
    key = _norm_key(profile_name)
    if not key:
        return None
    entry = _load_index().get(key)
    if not isinstance(entry, dict):
        return None
    # Allow older tiny_image entries (without quality=='header' or custom) to upgrade once
    if not entry.get("custom") and entry.get("quality") != "header":
        return None
    fname = entry.get("file")
    if fname:
        full = os.path.join(_cache_dir(), fname)
        if os.path.isfile(full):
            return full
    return None


def set_custom_profile_icon(profile_name: str, source_image_path: str) -> str:
    """Copy a user-selected image into icon_cache and bind it to profile_name."""
    import shutil

    key = _norm_key(profile_name)
    if not key:
        raise ValueError("Invalid profile name")
    if not os.path.isfile(source_image_path):
        raise FileNotFoundError(source_image_path)

    ext = os.path.splitext(source_image_path)[1].lower() or ".png"
    if ext not in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
        ext = ".png"

    os.makedirs(_cache_dir(), exist_ok=True)
    fname = f"custom_{key}{ext}"
    dest = os.path.join(_cache_dir(), fname)
    shutil.copy2(source_image_path, dest)

    index = _load_index()
    existing_appid = index.get(key, {}).get("appid") if isinstance(index.get(key), dict) else None
    new_entry = {"custom": True, "quality": "custom", "file": fname, "ts": time.time()}
    if existing_appid:
        new_entry["appid"] = existing_appid
    index[key] = new_entry
    _save_index(index)
    return dest


def save_custom_profile_icon_bytes(profile_name: str, img_bytes: bytes, ext: str = ".png") -> str:
    """Save raw image bytes into icon_cache as a custom icon for profile_name."""
    key = _norm_key(profile_name)
    if not key:
        raise ValueError("Invalid profile name")
    if not img_bytes:
        raise ValueError("Empty image data")
    ext = ext.lower() if ext.startswith(".") else f".{ext.lower()}"
    if ext not in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
        ext = ".png"

    os.makedirs(_cache_dir(), exist_ok=True)
    fname = f"custom_{key}{ext}"
    dest = os.path.join(_cache_dir(), fname)
    with open(dest, "wb") as fh:
        fh.write(img_bytes)

    index = _load_index()
    existing_appid = index.get(key, {}).get("appid") if isinstance(index.get(key), dict) else None
    new_entry = {"custom": True, "quality": "custom", "file": fname, "ts": time.time()}
    if existing_appid:
        new_entry["appid"] = existing_appid
    index[key] = new_entry
    _save_index(index)
    return dest


def get_cached_steam_appid(profile_name: str) -> str | None:
    """Return cached Steam AppID string for profile_name, if known."""
    key = _norm_key(profile_name)
    if not key:
        return None
    entry = _load_index().get(key)
    if not isinstance(entry, dict):
        return None
    raw = str(entry.get("appid") or "").strip()
    return raw if raw.isdigit() else None


def resolve_steam_appid(profile_name: str, timeout: int = 5) -> str | None:
    """Return cached Steam AppID or query Steam storesearch and cache the match."""
    cached = get_cached_steam_appid(profile_name)
    if cached:
        return cached
    key = _norm_key(profile_name)
    query = clean_profile_name_for_search(profile_name)
    if not key or not query:
        return None
    try:
        items = search_steam_covers(query, timeout=timeout, max_results=1)
        if not items:
            return None
        app_id = str(items[0].get("id") or "").strip()
        if not app_id.isdigit():
            return None
        index = _load_index()
        cur = index.get(key) if isinstance(index.get(key), dict) else {}
        cur = dict(cur)
        cur["appid"] = app_id
        index[key] = cur
        _save_index(index)
        return app_id
    except Exception:
        return None


def build_steam_store_uri(profile_name: str, app_id: str | None = None) -> str:
    """Build a steam:// URI that opens the Steam desktop app directly to the game page."""
    clean_id = str(app_id or "").strip()
    if clean_id.isdigit():
        return f"steam://store/{clean_id}"
    query = clean_profile_name_for_search(profile_name) or (profile_name or "").strip()
    search_url = "https://store.steampowered.com/search/?term=" + urllib.parse.quote_plus(query)
    return f"steam://openurl/{search_url}"


def rename_profile_icon(old_name: str, new_name: str):
    """Move a cached icon & Steam AppID entry when a profile is renamed."""
    old_k = _norm_key(old_name)
    new_k = _norm_key(new_name)
    if not old_k or not new_k or old_k == new_k:
        return
    index = _load_index()
    if old_k in index:
        index[new_k] = index.pop(old_k)
        _save_index(index)


def _strip_steam_news_markup(text: str, max_len: int = 260) -> str:
    """Convert Steam BBCode/HTML news bodies into short plain text."""
    s = str(text or "")
    # Remove BBCode tags like [img]...[/img], [url=...], [h1], etc.
    s = re.sub(r"\[img\].*?\[/img\]", "", s, flags=re.IGNORECASE | re.DOTALL)
    s = re.sub(r"\[/?[a-z0-9_]+(?:=[^\]]*)?\]", "", s, flags=re.IGNORECASE)
    # Remove HTML tags
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > max_len:
        s = s[: max_len - 1].rstrip() + "…"
    return s


def fetch_steam_news(app_id: str, count: int = 6, timeout: int = 6) -> list[dict]:
    """Fetch recent official news / patch notes for a Steam AppID via Steam's free public API."""
    clean_id = str(app_id or "").strip()
    if not clean_id.isdigit():
        return []

    def _query(official_only: bool) -> list[dict]:
        params = {"appid": clean_id, "count": int(count), "maxlength": 400, "format": "json"}
        if official_only:
            params["feeds"] = "steam_community_announcements"
        url = "https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={"User-Agent": "SaveFinder/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        return (data.get("appnews") or {}).get("newsitems") or []

    raw_items = _query(official_only=True)
    if not raw_items:
        raw_items = _query(official_only=False)

    out: list[dict] = []
    for it in raw_items:
        gid = str(it.get("gid") or "").strip()
        raw_url = str(it.get("url") or "").strip()
        feedname = str(it.get("feedname") or "").strip()
        # Use store.steampowered.com/news/app/<id>/view/<gid> instead of Steam's
        # steamstore-a.akamaihd.net redirect URL so steam://openurl/ opens natively
        # inside the Steam desktop app rather than bouncing to the external browser.
        if gid.isdigit() and feedname == "steam_community_announcements":
            final_url = f"https://store.steampowered.com/news/app/{clean_id}/view/{gid}"
        elif "steamstore-a.akamaihd.net/news/externalpost/steam_community_announcements/" in raw_url:
            tail_id = raw_url.rstrip("/").split("/")[-1]
            final_url = f"https://store.steampowered.com/news/app/{clean_id}/view/{tail_id}" if tail_id.isdigit() else raw_url
        else:
            final_url = raw_url
        out.append(
            {
                "title": str(it.get("title") or "").strip(),
                "url": final_url,
                "date": int(it.get("date") or 0),
                "feedlabel": str(it.get("feedlabel") or "").strip(),
                "summary": _strip_steam_news_markup(it.get("contents") or ""),
            }
        )
    return out


def export_custom_covers_bundle() -> dict:
    """Return base64-encoded custom cover images for optional cross-PC metadata sync."""
    import base64

    index = _load_index()
    covers: dict[str, dict] = {}
    for key, entry in index.items():
        if not isinstance(entry, dict) or not entry.get("custom"):
            continue
        fname = entry.get("file")
        if not fname:
            continue
        full = os.path.join(_cache_dir(), fname)
        if not os.path.isfile(full):
            continue
        try:
            # Keep synced metadata light (skip giant files > 512 KB)
            if os.path.getsize(full) > 512 * 1024:
                continue
            with open(full, "rb") as fh:
                b64 = base64.b64encode(fh.read()).decode("ascii")
            ext = os.path.splitext(fname)[1].lower() or ".png"
            covers[key] = {"ext": ext, "data": b64, "appid": entry.get("appid")}
        except Exception:
            continue
    return covers


def import_custom_covers_bundle(covers: dict):
    """Restore missing custom covers from a synced metadata bundle (never overwrites local custom)."""
    import base64

    if not isinstance(covers, dict) or not covers:
        return
    index = _load_index()
    changed = False
    os.makedirs(_cache_dir(), exist_ok=True)
    for key, item in covers.items():
        if not isinstance(item, dict) or not item.get("data"):
            continue
        existing = index.get(key)
        if isinstance(existing, dict) and existing.get("custom"):
            fname = existing.get("file")
            if fname and os.path.isfile(os.path.join(_cache_dir(), fname)):
                continue
        ext = str(item.get("ext") or ".png").lower()
        if ext not in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
            ext = ".png"
        try:
            raw = base64.b64decode(item["data"])
            fname = f"custom_{key}{ext}"
            dest = os.path.join(_cache_dir(), fname)
            with open(dest, "wb") as fh:
                fh.write(raw)
            rec = {"custom": True, "quality": "custom", "file": fname, "ts": time.time()}
            if item.get("appid"):
                rec["appid"] = str(item["appid"])
            index[key] = rec
            changed = True
        except Exception:
            continue
    if changed:
        _save_index(index)


def search_steam_covers(query: str, timeout: int = 6, max_results: int = 8) -> list[dict]:
    """Search Steam Store and return candidate games with header image URLs."""
    q = (query or "").strip()
    if not q:
        return []
    url = (
        "https://store.steampowered.com/api/storesearch/?"
        + urllib.parse.urlencode({"term": q, "l": "english", "cc": "US"})
    )
    req = urllib.request.Request(url, headers={"User-Agent": "SaveFinder/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))

    results: list[dict] = []
    for item in (data.get("items") or [])[:max_results]:
        app_id = str(item.get("id") or "")
        name = str(item.get("name") or "")
        if not app_id:
            continue
        results.append(
            {
                "id": app_id,
                "name": name,
                "header_url": f"https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{app_id}/header.jpg",
                "tiny_url": str(item.get("tiny_image") or ""),
            }
        )
    return results


def fetch_profile_icon(profile_name: str, timeout: int = 5) -> str | None:
    """Return cached icon path, or fetch crisp header.jpg from Steam and cache it.

    Returns None gracefully when offline or if no Steam match is found.
    """
    key = _norm_key(profile_name)
    if not key:
        return None

    index = _load_index()
    entry = index.get(key)
    existing_fallback: str | None = None
    if isinstance(entry, dict):
        fname = entry.get("file")
        if fname:
            full = os.path.join(_cache_dir(), fname)
            if os.path.isfile(full):
                if entry.get("custom") or entry.get("quality") == "header":
                    return full
                existing_fallback = full
        if entry.get("miss") and (time.time() - float(entry.get("ts", 0))) < _MISS_TTL_SECONDS:
            return None

    query = clean_profile_name_for_search(profile_name)
    if not query:
        return existing_fallback

    try:
        url = (
            "https://store.steampowered.com/api/storesearch/?"
            + urllib.parse.urlencode({"term": query, "l": "english", "cc": "US"})
        )
        req = urllib.request.Request(url, headers={"User-Agent": "SaveFinder/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))

        items = data.get("items") or []
        if not items:
            if not existing_fallback:
                index[key] = {"miss": True, "ts": time.time()}
                _save_index(index)
            return existing_fallback

        best = items[0]
        app_id = str(best.get("id") or "")
        candidate_urls: list[tuple[str, str]] = []
        if app_id:
            candidate_urls.append(
                (f"https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{app_id}/header.jpg", "header")
            )
        if best.get("tiny_image"):
            candidate_urls.append((best["tiny_image"], "tiny"))

        img_bytes = b""
        chosen_url = ""
        chosen_quality = "header"
        for img_url, quality in candidate_urls:
            try:
                img_req = urllib.request.Request(img_url, headers={"User-Agent": "SaveFinder/1.0"})
                with urllib.request.urlopen(img_req, timeout=timeout) as img_resp:
                    img_bytes = img_resp.read()
                if img_bytes:
                    chosen_url = img_url
                    chosen_quality = quality
                    break
            except Exception:
                continue

        if not img_bytes:
            return existing_fallback

        os.makedirs(_cache_dir(), exist_ok=True)
        ext = ".png" if ".png" in chosen_url.lower() else ".jpg"
        fname = f"{app_id or key}_header{ext}" if chosen_quality == "header" else f"{app_id or key}{ext}"
        dest = os.path.join(_cache_dir(), fname)
        with open(dest, "wb") as fh:
            fh.write(img_bytes)

        index[key] = {"appid": app_id, "file": fname, "quality": chosen_quality, "ts": time.time()}
        _save_index(index)
        return dest
    except Exception:
        # Network/offline error: keep any existing cached icon and retry when online.
        return existing_fallback
