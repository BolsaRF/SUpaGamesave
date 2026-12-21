"""Google Drive backend.

This file is extracted from the original monolithic `save_finder.py`.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import threading
import urllib.error
import urllib.request
import warnings

from datetime import datetime

# Optional cloud dependencies (Google Drive). The app can run without them.
try:
    warnings.filterwarnings(
        "ignore",
        category=FutureWarning,
        module=r"google\.api_core\._python_version_support",
    )
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
    from googleapiclient.http import MediaIoBaseDownload
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from google.auth.transport.requests import Request
    from google.auth.exceptions import RefreshError, TransportError
except Exception:
    build = None
    RefreshError = Exception  # type: ignore
    TransportError = Exception  # type: ignore


class DriveOfflineError(RuntimeError):
    """Raised when Google Drive cannot be reached due to missing internet / network error."""


class DriveAuthRequiredError(RuntimeError):
    """Raised when interactive Google sign-in is required but disabled for background tasks."""


_OAUTH_LOCK = threading.Lock()

from .app_config import get_app_dir
from .hashing import DRIVE_ZIP_NAME_DELIM, ZIP_SHA256_PREFIX_LEN, parse_zip_name_for_fields
from .zip_manifest import GOOGLE_DRIVE_MANIFEST_NAME, extract_zip_contents, copy_contents_into_target, normalize_save_path_for_current_user

GOOGLE_DRIVE_APP_FOLDER_NAME = "SaveFinderBackups"
GOOGLE_DRIVE_ZIP_MIME = "application/zip"
GOOGLE_DRIVE_PROFILE_PARENT_MIME = "application/vnd.google-apps.folder"

GOOGLE_OAUTH_CLIENT_SECRETS_FILE = "credentials.json"
GOOGLE_OAUTH_TOKEN_FILE = "token.json"

GOOGLE_DRIVE_SCOPES = ["https://www.googleapis.com/auth/drive.file"]


def _drive_enabled() -> bool:
    return build is not None


def _debug_mark(message: str, log_callback=None):
    if log_callback:
        try:
            log_callback(message)
            return
        except Exception:
            pass

    # fallback: silent


def _get_script_dir() -> str:
    return get_app_dir()


def _escape_drive_query_value(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace("'", "\\'")


def _list_all_drive_files(service, q: str, fields: str, limit: int | None = None) -> list[dict]:
    """Paginate Drive files.list up to `limit` items (or all items if limit is None)."""
    results: list[dict] = []
    page_token: str | None = None
    while True:
        remaining = (limit - len(results)) if limit is not None else 1000
        if remaining <= 0:
            break
        page_size = min(1000, remaining)
        kwargs = {
            "q": q,
            "spaces": "drive",
            "fields": f"nextPageToken, {fields}",
            "pageSize": page_size,
        }
        if page_token:
            kwargs["pageToken"] = page_token
        resp = service.files().list(**kwargs).execute()
        results.extend(resp.get("files", []))
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
    return results


def _safe_makedirs(p: str):
    os.makedirs(p, exist_ok=True)


def _drive_safe_filename_fragment(s: str, max_len: int = 80) -> str:
    s = re.sub(r"[^a-zA-Z0-9._-]+", "_", str(s)).strip("._-" )
    if not s:
        return "save"
    return s[:max_len]


def _is_network_error(exc: Exception) -> bool:
    """Return True if exc looks like a connectivity/offline error rather than a revoked token."""
    if isinstance(exc, (TransportError, OSError, urllib.error.URLError, TimeoutError, ConnectionError)):
        return True
    msg = str(exc).lower()
    network_markers = (
        "failed to resolve",
        "name resolution",
        "getaddrinfo",
        "connection",
        "network is unreachable",
        "timed out",
        "timeout",
        "max retries exceeded",
        "temporary failure",
        "no route to host",
        "offline",
        "eof occurred",
    )
    return any(m in msg for m in network_markers)


def drive_get_credentials(log_callback=None, interactive: bool = True):
    if not _drive_enabled():
        raise RuntimeError(
            "Google Drive backend unavailable (missing google-api-python-client deps)."
        )

    script_dir = _get_script_dir()
    creds_path = os.path.join(script_dir, GOOGLE_OAUTH_CLIENT_SECRETS_FILE)
    if not os.path.exists(creds_path) and getattr(sys, "frozen", False):
        bundled_creds = os.path.join(getattr(sys, "_MEIPASS", script_dir), GOOGLE_OAUTH_CLIENT_SECRETS_FILE)
        if os.path.exists(bundled_creds):
            creds_path = bundled_creds
    token_path = os.path.join(script_dir, GOOGLE_OAUTH_TOKEN_FILE)

    with _OAUTH_LOCK:
        if log_callback:
            log_callback("[DRIVE] Loading/creating Google credentials...\n")

        expected_client_id = None
        if os.path.exists(creds_path):
            try:
                with open(creds_path, "r", encoding="utf-8") as cf:
                    cdata = json.load(cf)
                expected_client_id = (cdata.get("installed") or cdata.get("web") or {}).get("client_id")
            except Exception:
                expected_client_id = None

        creds = None
        if os.path.exists(token_path):
            try:
                creds = Credentials.from_authorized_user_file(token_path, GOOGLE_DRIVE_SCOPES)
                # If credentials.json was swapped to a new Google Cloud project,
                # or the required OAuth scopes changed, discard the old token
                # so we sign in cleanly with the updated config.
                if expected_client_id and getattr(creds, "client_id", None) and creds.client_id != expected_client_id:
                    if log_callback:
                        log_callback("[DRIVE] Detected new credentials.json — re-authenticating...\n")
                    creds = None
                elif creds is not None and not creds.has_scopes(GOOGLE_DRIVE_SCOPES):
                    if log_callback:
                        log_callback("[DRIVE] OAuth scopes changed — re-authenticating...\n")
                    creds = None
            except Exception:
                creds = None

        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                if log_callback:
                    log_callback("[DRIVE] Refreshing token...\n")
                try:
                    creds.refresh(Request())
                except Exception as e:
                    # Network/offline errors must NOT wipe valid refresh tokens
                    # or pop open browser sign-in tabs.
                    if _is_network_error(e) or not isinstance(e, RefreshError):
                        raise DriveOfflineError(
                            f"Cannot reach Google to refresh Drive token (offline or network error): {e}"
                        ) from e
                    # Token was explicitly rejected/revoked by Google (RefreshError)
                    creds = None

            if not creds or not creds.valid:
                if not interactive:
                    raise DriveAuthRequiredError(
                        "Google Drive sign-in required. Click Refresh or Backup when online to sign in."
                    )
                if not os.path.exists(creds_path):
                    raise FileNotFoundError(
                        f"Missing OAuth client secrets file: {creds_path}. Provide 'credentials.json' in the same folder as this script."
                    )
                if log_callback:
                    log_callback("[DRIVE] Starting OAuth flow...\n")
                flow = InstalledAppFlow.from_client_secrets_file(creds_path, GOOGLE_DRIVE_SCOPES)
                creds = flow.run_local_server(port=0)

            _safe_makedirs(os.path.dirname(token_path) or script_dir)
            with open(token_path, "w", encoding="utf-8") as f:
                f.write(creds.to_json())

        return creds


def drive_get_service(creds, log_callback=None):
    if not _drive_enabled():
        raise RuntimeError("Google Drive backend unavailable.")
    if log_callback:
        log_callback("[DRIVE] Building Drive service...\n")
    return build("drive", "v3", credentials=creds)


def drive_get_or_create_app_folder(service, log_callback=None) -> str:
    q = (
        f"name = '{GOOGLE_DRIVE_APP_FOLDER_NAME}' and "
        "mimeType = 'application/vnd.google-apps.folder' and trashed = false"
    )
    resp = service.files().list(q=q, spaces="drive", fields="files(id, name)").execute()
    files = resp.get("files", [])
    if files:
        fid = files[0]["id"]
        if log_callback:
            log_callback(
                f"[DRIVE] Using existing app folder: {GOOGLE_DRIVE_APP_FOLDER_NAME} (id={fid})\n"
            )
        return fid

    metadata = {"name": GOOGLE_DRIVE_APP_FOLDER_NAME, "mimeType": GOOGLE_DRIVE_PROFILE_PARENT_MIME}
    created = service.files().create(body=metadata, fields="id").execute()
    fid = created["id"]
    if log_callback:
        log_callback(f"[DRIVE] Created app folder: {GOOGLE_DRIVE_APP_FOLDER_NAME} (id={fid})\n")
    return fid


def drive_get_or_create_profile_folder(service, app_folder_id: str, profile_name: str, log_callback=None) -> str:
    if not profile_name or not str(profile_name).strip():
        profile_name = "Default"

    profile_name = str(profile_name).strip()

    # List all profile folders (paginated) and match case-insensitively client-side,
    # rather than Drive's exact-match `name =` query — a profile name
    # confirmed with different casing across sessions (e.g. "octopath
    # traveler 0" vs "Octopath Traveler 0") would otherwise silently create
    # a second, duplicate folder instead of reusing the existing one, and
    # backups would end up split across them (cleanup only ever looks
    # inside the one folder it just uploaded into).
    q = (
        f"'{app_folder_id}' in parents and "
        f"mimeType = '{GOOGLE_DRIVE_PROFILE_PARENT_MIME}' and trashed = false"
    )
    for f in _list_all_drive_files(service, q=q, fields="files(id, name)", limit=None):
        if str(f.get("name", "")).strip().lower() == profile_name.lower():
            fid = f["id"]
            if log_callback:
                log_callback(f"[DRIVE] Using existing profile folder: {f.get('name')} (id={fid})\n")
            return fid

    metadata = {
        "name": profile_name,
        "mimeType": GOOGLE_DRIVE_PROFILE_PARENT_MIME,
        "parents": [app_folder_id],
    }
    created = service.files().create(body=metadata, fields="id").execute()
    fid = created["id"]

    if log_callback:
        log_callback(f"[DRIVE] Created profile folder: {profile_name} (id={fid})\n")

    return fid


def drive_list_profiles(service, app_folder_id: str, log_callback=None, limit: int | None = None):
    q = (
        f"'{app_folder_id}' in parents and "
        f"mimeType = '{GOOGLE_DRIVE_PROFILE_PARENT_MIME}' and trashed = false"
    )
    return _list_all_drive_files(service, q=q, fields="files(id, name)", limit=limit)


def drive_delete_profile_folder(service, app_folder_id: str, profile_name: str, log_callback=None) -> bool:
    """Find and delete a profile folder by name (case-insensitive, safe for apostrophes)."""
    target = str(profile_name or "").strip().lower()
    if not target:
        return False
    profiles = drive_list_profiles(service, app_folder_id, log_callback=log_callback, limit=None)
    matched = [p for p in profiles if str(p.get("name", "")).strip().lower() == target]
    if not matched:
        return False
    for folder in matched:
        fid = str(folder.get("id", ""))
        if fid:
            service.files().delete(fileId=fid).execute()
    return True


def drive_rename_profile_folder(service, app_folder_id: str, old_name: str, new_name: str, log_callback=None) -> bool:
    """Rename an existing profile folder in Drive (case-insensitive lookup)."""
    target = str(old_name or "").strip().lower()
    clean_new = str(new_name or "").strip()
    if not target or not clean_new:
        return False
    profiles = drive_list_profiles(service, app_folder_id, log_callback=log_callback, limit=None)
    matched = [p for p in profiles if str(p.get("name", "")).strip().lower() == target]
    if not matched:
        return False
    fid = str(matched[0].get("id", ""))
    service.files().update(fileId=fid, body={"name": clean_new}).execute()
    if log_callback:
        log_callback(f"[DRIVE] Renamed profile '{old_name}' -> '{clean_new}'\n")
    return True


def drive_upsert_json_file(service, app_folder_id: str, filename: str, payload_bytes: bytes, log_callback=None) -> str:
    """Create or update a small JSON metadata file directly inside SaveFinderBackups."""
    from googleapiclient.http import MediaInMemoryUpload

    safe_name = _escape_drive_query_value(filename)
    q = f"'{app_folder_id}' in parents and trashed = false and name = '{safe_name}'"
    resp = service.files().list(q=q, spaces="drive", fields="files(id, name)", pageSize=5).execute()
    existing = resp.get("files") or []
    media = MediaInMemoryUpload(payload_bytes, mimetype="application/json", resumable=False)
    if existing:
        fid = str(existing[0]["id"])
        service.files().update(fileId=fid, media_body=media).execute()
        if log_callback:
            log_callback(f"[DRIVE] Updated metadata '{filename}'\n")
        return fid
    created = service.files().create(
        body={"name": filename, "parents": [app_folder_id], "mimeType": "application/json"},
        media_body=media,
        fields="id",
    ).execute()
    if log_callback:
        log_callback(f"[DRIVE] Uploaded metadata '{filename}'\n")
    return str(created.get("id", ""))


def drive_download_json_bytes(service, app_folder_id: str, filename: str) -> bytes | None:
    """Download a JSON metadata file from SaveFinderBackups if it exists."""
    import io

    safe_name = _escape_drive_query_value(filename)
    q = f"'{app_folder_id}' in parents and trashed = false and name = '{safe_name}'"
    resp = service.files().list(q=q, spaces="drive", fields="files(id, name)", pageSize=5).execute()
    existing = resp.get("files") or []
    if not existing:
        return None
    fid = str(existing[0]["id"])
    request = service.files().get_media(fileId=fid)
    buf = io.BytesIO()
    downloader = MediaIoBaseDownload(buf, request)
    done = False
    while not done:
        _status, done = downloader.next_chunk()
    return buf.getvalue()


def drive_list_profile_backups(service, profile_folder_id: str, save_root: str | None = None, location_id: str | None = None, log_callback=None, limit: int | None = 200):
    q = (
        f"'{profile_folder_id}' in parents and trashed = false and mimeType = '{GOOGLE_DRIVE_ZIP_MIME}'"
    )
    if save_root:
        safe_root = _escape_drive_query_value(_drive_safe_filename_fragment(save_root))
        q += f" and name contains '{safe_root}_'"  # best-effort

    q += " and not name contains 'manifest'"

    files = _list_all_drive_files(
        service,
        q=q,
        fields="files(id, name, modifiedTime, size, appProperties)",
        limit=limit,
    )
    if save_root:
        expected_root = _drive_safe_filename_fragment(save_root)
        files = [
            f for f in files
            if parse_zip_name_for_fields(str(f.get("name", ""))).get("save_root") == expected_root
        ]
    if location_id:
        files = [
            f for f in files
            if parse_zip_name_for_fields(str(f.get("name", ""))).get("path_id") in (location_id, None)
        ]
    files.sort(key=lambda x: x.get("modifiedTime") or "", reverse=True)
    return files


def drive_has_sha_dedupe_match(service, profile_folder_id: str, computed_sha12: str, location_id: str | None = None, log_callback=None) -> bool:
    if not computed_sha12:
        return False
    needle = _escape_drive_query_value(f"{DRIVE_ZIP_NAME_DELIM}{computed_sha12}")  # contains '__sha256_<sha12>'
    q = (
        f"'{profile_folder_id}' in parents and trashed = false and mimeType = '{GOOGLE_DRIVE_ZIP_MIME}' "
        f"and name contains '{needle}'"
    )
    resp = service.files().list(q=q, spaces="drive", fields="files(id, name)", pageSize=5).execute()
    return any(
        parse_zip_name_for_fields(str(f.get("name", ""))).get("sha12") == computed_sha12
        and (not location_id or parse_zip_name_for_fields(str(f.get("name", ""))).get("path_id") in (location_id, None))
        for f in resp.get("files", [])
    )


def drive_upload_backup_zip(
    service,
    profile_folder_id: str,
    zip_path: str,
    manifest: dict,
    sha256_hex: str,
    log_callback=None,
    progress_callback=None,
) -> str:
    if not sha256_hex:
        raise RuntimeError("Missing sha256 for dedupe/naming")

    timestamp = manifest.get("timestamp", "unknown")
    game_root = manifest.get("game_root", "")
    save_root = _drive_safe_filename_fragment(game_root)

    sha12 = sha256_hex[:ZIP_SHA256_PREFIX_LEN]
    location_id = manifest.get("save_location_id")
    suffix = f"__path_{location_id}" if location_id else ""
    filename = f"{save_root}_{timestamp}{DRIVE_ZIP_NAME_DELIM}{sha12}{suffix}.zip"

    if log_callback:
        log_callback(f"[DRIVE] Upload name: {filename}\n")

    file_metadata = {
        "name": filename,
        "parents": [profile_folder_id],
        "mimeType": GOOGLE_DRIVE_ZIP_MIME,
    }
    media = MediaFileUpload(zip_path, mimetype=GOOGLE_DRIVE_ZIP_MIME, resumable=True)

    request = service.files().create(body=file_metadata, media_body=media, fields="id")
    response = None

    # MediaFileUpload already manages its own file handle for reading
    # chunks — no need to hold zip_path open here too.
    total_size = os.path.getsize(zip_path)
    uploaded_bytes = 0
    while response is None:
        status, response = request.next_chunk(num_retries=3)
        if status is not None:
            uploaded_bytes = int(status.resumable_progress or 0)
            percent = uploaded_bytes / total_size if total_size > 0 else 0.0
            if log_callback:
                log_callback(f"[DRIVE] Upload progress: {percent * 100:.1f}%\n")
            try:
                if progress_callback:
                    progress_callback("Uploading backup to Drive...", percent)
            except Exception:
                pass

    fid = response.get("id")
    if log_callback:
        log_callback(f"[DRIVE] Upload complete (id={fid})\n")

    # Store the resolved local path as file metadata so future profile
    # refreshes can read it back with a single metadata-only call instead
    # of downloading and extracting the whole zip. Best-effort and set
    # *after* the upload succeeds — never let this jeopardize the backup
    # itself. appProperties has a small per-property size limit, so skip
    # it entirely for unusually long paths rather than risk a truncated
    # (silently wrong) path — the zip-manifest fallback always works
    # regardless of length.
    original_save_path = manifest.get("original_save_path")
    if original_save_path and len(original_save_path) <= 100:
        try:
            service.files().update(
                fileId=fid,
                body={"appProperties": {"original_save_path": original_save_path}},
            ).execute()
        except Exception as e:
            if log_callback:
                log_callback(f"[DRIVE] Could not set fast-path metadata (non-fatal): {e}\n")

    return fid


def drive_cleanup_old_backups(
    service,
    profile_folder_id: str,
    save_root: str,
    keep_file_id: str | None = None,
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
        # Paginated listing so backups beyond a single page are still cleaned up.
        # drive_list_profile_backups returns newest first.
        backups = drive_list_profile_backups(
            service,
            profile_folder_id,
            save_root=save_root,
            location_id=location_id,
            log_callback=log_callback,
            limit=None,
        )
        keep_ids: set[str] = set()
        if keep_file_id:
            keep_ids.add(str(keep_file_id))

        # Pinned/locked backups are always kept and don't consume the rolling retention count.
        pinned_ids: set[str] = set()
        for b in backups:
            if str(b.get("name", "")) in pinned and b.get("id"):
                pinned_ids.add(str(b.get("id")))

        for b in backups:
            if len(keep_ids) >= keep_count:
                break
            bid = str(b.get("id", ""))
            if bid and bid not in pinned_ids:
                keep_ids.add(bid)

        all_keep = keep_ids | pinned_ids
        to_remove = [b for b in backups if str(b.get("id", "")) and str(b.get("id", "")) not in all_keep]
        if log_callback:
            log_callback(
                f"[DRIVE] Cleanup: {len(backups)} backup(s) found for '{save_root}', "
                f"keeping {len(backups) - len(to_remove)} (max {keep_count}), removing {len(to_remove)}\n"
            )
        for backup in to_remove:
            fid = str(backup.get("id", ""))
            try:
                service.files().delete(fileId=fid).execute()
                if log_callback:
                    log_callback(f"[DRIVE] Removed old backup id={fid}\n")
            except Exception as e:
                if log_callback:
                    log_callback(f"[WARN] Could not delete old backup id={fid}: {e}\n")
    except Exception as e:
        if log_callback:
            log_callback(f"[WARN] Backup cleanup failed for '{save_root}': {e}\n")


def drive_get_app_property(service, file_id: str, key: str, log_callback=None) -> str | None:
    """Read a single appProperty via a metadata-only call (no content download)."""
    try:
        meta = service.files().get(fileId=file_id, fields="appProperties").execute()
        return (meta.get("appProperties") or {}).get(key)
    except Exception as e:
        if log_callback:
            log_callback(f"[DRIVE] Could not read metadata for file id={file_id}: {e}\n")
        return None


def drive_download_file(service, file_id: str, dest_path: str, log_callback=None):
    if log_callback:
        log_callback(f"[DRIVE] Downloading file id={file_id} -> {dest_path}\n")

    _safe_makedirs(os.path.dirname(dest_path) or ".")

    request = service.files().get_media(fileId=file_id)
    with open(dest_path, "wb") as fh:
        downloader = MediaIoBaseDownload(fh, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()

    if log_callback:
        log_callback("[DRIVE] Download complete\n")


def drive_restore_backup_zip(
    service,
    file_id: str,
    target_dir: str,
    log_callback=None,
    temp_dir: str | None = None,
    clean_target: bool = False,
) -> dict:
    """Downloads zip, extracts, then copies contents/* into target_dir."""
    if log_callback:
        log_callback("[RESTORE] Starting restore...\n")

    with tempfile.TemporaryDirectory(prefix="savefinder_restore_", dir=temp_dir) as tmp:
        zip_path = os.path.join(tmp, "backup.zip")
        drive_download_file(service, file_id=file_id, dest_path=zip_path, log_callback=log_callback)

        manifest_path = extract_zip_contents(zip_path, tmp, log_callback=log_callback)
        with open(manifest_path, "r", encoding="utf-8") as f:
            manifest = json.load(f)

        final_target = target_dir
        if not final_target and manifest.get("original_save_path"):
            final_target = normalize_save_path_for_current_user(str(manifest.get("original_save_path")))
        if not final_target:
            raise RuntimeError(
                "Restore target directory not provided and manifest has no original_save_path."
            )

        final_target = os.path.abspath(final_target)
        _safe_makedirs(final_target)

        stats = copy_contents_into_target(
            tmp,
            final_target,
            log_callback=log_callback,
            clean_target=clean_target,
        )
        return {"manifest": manifest, "target": final_target, "stats": stats}



