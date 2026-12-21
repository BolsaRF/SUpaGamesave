import json
import os
import shutil
import tempfile

from .hashing import (
    ZIP_SHA256_PREFIX_LEN,
    DRIVE_ZIP_NAME_DELIM,
    drive_safe_filename_fragment,
    parse_zip_name_for_fields,
)
from .zip_manifest import (
    create_zip_with_manifest,
    extract_zip_contents,
    copy_contents_into_target,
    restore_zip_to_target,
)


def _safe_makedirs(p: str):
    os.makedirs(p, exist_ok=True)


def localfs_backups_root(default_root: str | None = None, script_dir: str | None = None) -> str:
    if default_root:
        root = default_root
    else:
        if script_dir is None:
            script_dir = os.path.dirname(os.path.abspath(__file__))
        root = os.path.join(script_dir, "..", "backups")
        root = os.path.abspath(root)
    _safe_makedirs(root)
    return root


def list_profiles(backups_root: str, log_callback=None):
    _safe_makedirs(backups_root)
    items = []
    try:
        for name in os.listdir(backups_root):
            p = os.path.join(backups_root, name)
            if os.path.isdir(p):
                items.append({"id": p, "name": name})
    except Exception as e:
        if log_callback:
            log_callback(f"[LOCAL] Failed to list profiles in {backups_root}: {e}\n")
    return items


def get_or_create_profile_folder(backups_root: str, profile_name: str, log_callback=None) -> str:
    if not profile_name or not str(profile_name).strip():
        profile_name = "Default"
    profile_name = str(profile_name).strip()
    dest = os.path.join(backups_root, profile_name)
    _safe_makedirs(dest)
    if log_callback:
        log_callback(f"[LOCAL] Using profile folder: {dest}\n")
    return dest


def list_profile_backups(profile_folder_path: str, save_root: str | None = None, location_id: str | None = None, log_callback=None, limit: int = 200):
    out = []
    try:
        for fn in os.listdir(profile_folder_path):
            if not fn.lower().endswith(".zip"):
                continue
            if save_root:
                safe_root = drive_safe_filename_fragment(save_root)
                if parse_zip_name_for_fields(fn).get("save_root") != safe_root:
                    continue
            if location_id and parse_zip_name_for_fields(fn).get("path_id") not in (location_id, None):
                continue
            fp = os.path.join(profile_folder_path, fn)
            mtime = os.path.getmtime(fp)
            try:
                size = os.path.getsize(fp)
            except Exception:
                size = 0
            from datetime import datetime, timezone

            out.append(
                {
                    "id": fp,
                    "name": fn,
                    "modifiedTime": datetime.fromtimestamp(mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
                    "size": size,
                }
            )
    except Exception as e:
        if log_callback:
            log_callback(f"[LOCAL] Failed to list backups in {profile_folder_path}: {e}\n")

    out.sort(key=lambda x: x.get("modifiedTime", ""), reverse=True)
    return out[:limit]


def has_sha_dedupe_match(profile_folder_path: str, computed_sha12: str, location_id: str | None = None, log_callback=None) -> bool:
    if not computed_sha12:
        return False
    needle = f"{DRIVE_ZIP_NAME_DELIM}{computed_sha12}"
    try:
        for fn in os.listdir(profile_folder_path):
            parsed = parse_zip_name_for_fields(fn)
            if needle in fn and parsed.get("sha12") == computed_sha12 and (not location_id or parsed.get("path_id") in (location_id, None)):
                return True
    except Exception as e:
        if log_callback:
            log_callback(f"[LOCAL] Dedupe check failed in {profile_folder_path}: {e}\n")
    return False


def upload_backup_zip(profile_folder_path: str, zip_path: str, manifest: dict, sha256_hex: str, log_callback=None) -> str:
    if not sha256_hex:
        raise RuntimeError("Missing sha256 for dedupe/naming")

    timestamp = manifest.get("timestamp", "unknown")
    game_root = manifest.get("game_root", "")
    save_root = drive_safe_filename_fragment(game_root)
    sha12 = sha256_hex[:ZIP_SHA256_PREFIX_LEN]
    location_id = manifest.get("save_location_id")
    suffix = f"__path_{location_id}" if location_id else ""
    filename = f"{save_root}_{timestamp}{DRIVE_ZIP_NAME_DELIM}{sha12}{suffix}.zip"
    dest = os.path.join(profile_folder_path, filename)
    _safe_makedirs(os.path.dirname(dest) or ".")
    shutil.copy2(zip_path, dest)
    if log_callback:
        log_callback(f"[LOCAL] Saved backup: {dest}\n")
    return dest


def cleanup_old_backups(
    profile_folder_path: str,
    save_root: str,
    keep_path: str | None = None,
    location_id: str | None = None,
    keep_count: int = 5,
    pinned_names: set[str] | None = None,
    log_callback=None,
):
    if not save_root:
        return
    keep_count = max(1, int(keep_count or 1))
    pinned = set(pinned_names or ())
    try:
        # Cleanup needs to see every backup for this save_root, not just the
        # UI-display-sized page, or backups beyond the limit could never be
        # cleaned up. list_profile_backups returns newest first.
        backups = list_profile_backups(profile_folder_path, save_root=save_root, location_id=location_id, log_callback=log_callback, limit=2000)
        keep_ids: set[str] = set()
        if keep_path:
            keep_ids.add(os.path.normcase(os.path.abspath(str(keep_path))))

        pinned_ids: set[str] = set()
        for b in backups:
            if str(b.get("name", "")) in pinned and b.get("id"):
                pinned_ids.add(os.path.normcase(os.path.abspath(str(b.get("id")))))

        for b in backups:
            if len(keep_ids) >= keep_count:
                break
            bid = str(b.get("id", ""))
            if bid:
                norm_id = os.path.normcase(os.path.abspath(bid))
                if norm_id not in pinned_ids:
                    keep_ids.add(norm_id)

        all_keep = keep_ids | pinned_ids
        to_remove = [
            b for b in backups
            if str(b.get("id", "")) and os.path.normcase(os.path.abspath(str(b.get("id", "")))) not in all_keep
        ]
        if log_callback:
            log_callback(
                f"[LOCAL] Cleanup: {len(backups)} backup(s) found for '{save_root}', "
                f"keeping {len(backups) - len(to_remove)} (max {keep_count}), removing {len(to_remove)}\n"
            )
        for backup in to_remove:
            path = str(backup.get("id", ""))
            try:
                os.remove(path)
                if log_callback:
                    log_callback(f"[LOCAL] Removed old backup: {path}\n")
            except Exception as e:
                if log_callback:
                    log_callback(f"[WARN] Could not delete old backup {path}: {e}\n")
    except Exception as e:
        if log_callback:
            log_callback(f"[WARN] Backup cleanup failed for '{save_root}': {e}\n")


def download_file(file_path: str, dest_path: str, log_callback=None):
    if log_callback:
        log_callback(f"[LOCAL] Copying file {file_path} -> {dest_path}\n")
    _safe_makedirs(os.path.dirname(dest_path) or ".")
    shutil.copy2(file_path, dest_path)


def restore_backup_zip(
    file_path: str,
    target_dir: str,
    log_callback=None,
    temp_dir: str | None = None,
    clean_target: bool = False,
) -> dict:
    # Backwards-compat wrapper over zip_manifest helpers
    return restore_zip_to_target(
        file_path,
        target_dir,
        log_callback=log_callback,
        temp_dir=temp_dir,
        clean_target=clean_target,
    )


def list_profiles_storage_root(default_root: str | None = None):
    """Backward-compatible helper if needed by GUI refactor."""
    return localfs_backups_root(default_root)


