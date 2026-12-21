"""Per-profile metadata store: pinned/locked backups, notes, playtime, and cross-PC sync."""
from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime

from .app_config import get_app_dir

_META_FILENAME = "profile_meta.json"


def _meta_path() -> str:
    return os.path.join(get_app_dir(), _META_FILENAME)


def _norm_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (name or "").lower())


def load_meta() -> dict:
    """Load profile_meta.json with normalized top-level keys."""
    try:
        with open(_meta_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                return {
                    "pinned_backups": data.get("pinned_backups") if isinstance(data.get("pinned_backups"), dict) else {},
                    "playtime": data.get("playtime") if isinstance(data.get("playtime"), dict) else {},
                }
    except Exception:
        pass
    return {"pinned_backups": {}, "playtime": {}}


def save_meta(meta: dict):
    try:
        os.makedirs(os.path.dirname(_meta_path()) or ".", exist_ok=True)
        with open(_meta_path(), "w", encoding="utf-8") as f:
            json.dump(
                {
                    "pinned_backups": meta.get("pinned_backups") or {},
                    "playtime": meta.get("playtime") or {},
                },
                f,
                indent=2,
            )
    except Exception:
        pass


# --- Pinned / Locked Backups ---

def is_backup_pinned(backup_name: str, meta: dict | None = None) -> bool:
    if not backup_name:
        return False
    m = meta if meta is not None else load_meta()
    return str(backup_name) in (m.get("pinned_backups") or {})


def get_backup_pin_note(backup_name: str, meta: dict | None = None) -> str | None:
    if not backup_name:
        return None
    m = meta if meta is not None else load_meta()
    pins = m.get("pinned_backups") or {}
    if str(backup_name) not in pins:
        return None
    val = pins.get(str(backup_name))
    return str(val or "")


def pin_backup(backup_name: str, note: str = ""):
    if not backup_name:
        return
    m = load_meta()
    m.setdefault("pinned_backups", {})[str(backup_name)] = (note or "").strip()
    save_meta(m)


def unpin_backup(backup_name: str):
    if not backup_name:
        return
    m = load_meta()
    pins = m.get("pinned_backups") or {}
    if str(backup_name) in pins:
        del pins[str(backup_name)]
        save_meta(m)


def get_pinned_backup_names() -> set[str]:
    return {str(k) for k in (load_meta().get("pinned_backups") or {}).keys()}


# --- Playtime & Last Played ---

def record_playtime(profile_name: str, elapsed_seconds: float, ended_at: float | None = None):
    key = _norm_key(profile_name)
    if not key:
        return
    secs = max(0.0, float(elapsed_seconds or 0.0))
    now_ts = float(ended_at if ended_at is not None else time.time())
    m = load_meta()
    pt = m.setdefault("playtime", {})
    cur = pt.get(key) if isinstance(pt.get(key), dict) else {}
    pt[key] = {
        "seconds": round(float(cur.get("seconds") or 0.0) + secs, 1),
        "last_played": max(float(cur.get("last_played") or 0.0), now_ts),
    }
    save_meta(m)


def get_playtime_info(profile_name: str, meta: dict | None = None) -> dict:
    key = _norm_key(profile_name)
    if not key:
        return {"seconds": 0.0, "last_played": 0.0}
    m = meta if meta is not None else load_meta()
    cur = (m.get("playtime") or {}).get(key)
    if not isinstance(cur, dict):
        return {"seconds": 0.0, "last_played": 0.0}
    return {
        "seconds": float(cur.get("seconds") or 0.0),
        "last_played": float(cur.get("last_played") or 0.0),
    }


def format_playtime(seconds: float) -> str:
    secs = int(max(0, seconds or 0))
    if secs <= 0:
        return ""
    if secs < 60:
        return "< 1m"
    mins = secs // 60
    hours, rem_mins = divmod(mins, 60)
    if hours > 0:
        return f"{hours}h {rem_mins}m" if rem_mins else f"{hours}h"
    return f"{mins}m"


def format_last_played(ts: float) -> str:
    if not ts or ts <= 0:
        return ""
    try:
        dt = datetime.fromtimestamp(ts)
        today = datetime.now().date()
        delta_days = (today - dt.date()).days
        if delta_days == 0:
            return f"Today {dt.strftime('%H:%M')}"
        if delta_days == 1:
            return f"Yesterday {dt.strftime('%H:%M')}"
        return dt.strftime("%Y-%m-%d")
    except Exception:
        return ""


def rename_profile_meta(old_name: str, new_name: str):
    old_k = _norm_key(old_name)
    new_k = _norm_key(new_name)
    if not old_k or not new_k or old_k == new_k:
        return
    m = load_meta()
    pt = m.get("playtime") or {}
    if old_k in pt:
        old_val = pt.pop(old_k)
        new_val = pt.get(new_k) if isinstance(pt.get(new_k), dict) else {}
        pt[new_k] = {
            "seconds": float(old_val.get("seconds") or 0.0) + float(new_val.get("seconds") or 0.0),
            "last_played": max(float(old_val.get("last_played") or 0.0), float(new_val.get("last_played") or 0.0)),
        }
        save_meta(m)


def merge_remote_meta(remote_data: dict) -> dict:
    """Merge remote metadata JSON into local profile_meta.json and return merged dict."""
    local = load_meta()
    if not isinstance(remote_data, dict):
        return local

    r_pins = remote_data.get("pinned_backups")
    if isinstance(r_pins, dict):
        l_pins = local.setdefault("pinned_backups", {})
        for k, v in r_pins.items():
            if k not in l_pins:
                l_pins[str(k)] = str(v or "")

    r_pt = remote_data.get("playtime")
    if isinstance(r_pt, dict):
        l_pt = local.setdefault("playtime", {})
        for k, rval in r_pt.items():
            if not isinstance(rval, dict):
                continue
            lval = l_pt.get(k) if isinstance(l_pt.get(k), dict) else {}
            l_pt[str(k)] = {
                "seconds": max(float(lval.get("seconds") or 0.0), float(rval.get("seconds") or 0.0)),
                "last_played": max(float(lval.get("last_played") or 0.0), float(rval.get("last_played") or 0.0)),
            }

    save_meta(local)
    return local
