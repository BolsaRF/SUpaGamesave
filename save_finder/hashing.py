import hashlib
import os
import re

ZIP_SHA256_PREFIX_LEN = 12
DRIVE_ZIP_NAME_DELIM = "__sha256_"

_TRANSIENT_FILE_NAMES = {
    "player.log",
    "player-prev.log",
    "output_log.txt",
    "lockfile",
    "lock",
    "thumbs.db",
    "desktop.ini",
    ".ds_store",
}

_TRANSIENT_FILE_EXTS = (
    ".lock",
    ".lck",
    ".pid",
    ".tmp",
    ".temp",
    ".dmp",
    ".mdmp",
)

_TRANSIENT_DIR_NAMES = {
    "crashes",
    "crashpad",
    "sentry",
}


def is_transient_save_dir(dirname: str) -> bool:
    """Return True for engine crash/telemetry subdirectories that hold locked runtime files."""
    return (dirname or "").strip().lower() in _TRANSIENT_DIR_NAMES


def is_transient_save_junk(filename: str) -> bool:
    """Return True for transient lock/log/temp files (e.g. sentry-unity.lock, Player.log)
    that games hold open while running and aren't save data."""
    low = (filename or "").strip().lower()
    if not low:
        return False
    if low in _TRANSIENT_FILE_NAMES or low.startswith("~$"):
        return True
    return any(low.endswith(ext) for ext in _TRANSIENT_FILE_EXTS)


def compute_file_hash(path: str, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def compute_directory_tree_hash(root_path: str, chunk_size: int = 1024 * 1024) -> str:
    """Hash the file tree contents deterministically, ignoring timestamps and transient lock/log files."""
    if not os.path.isdir(root_path):
        raise FileNotFoundError(f"Directory not found: {root_path}")

    h = hashlib.sha256()
    for current_root, dirs, files in os.walk(root_path):
        dirs[:] = sorted(d for d in dirs if not is_transient_save_dir(d))
        files = sorted(fn for fn in files if not is_transient_save_junk(fn))

        rel_root = os.path.relpath(current_root, root_path)
        rel_root = "." if rel_root == "." else rel_root.replace("\\", "/")
        if rel_root != ".":
            h.update(rel_root.encode("utf-8"))
            h.update(b"\0")

        for fn in files:
            abs_fp = os.path.join(current_root, fn)
            rel_fp = os.path.join(rel_root, fn) if rel_root != "." else fn
            rel_fp = rel_fp.replace("\\", "/")
            h.update(rel_fp.encode("utf-8"))
            h.update(b"\0")
            # Length-prefix the content so a crafted file's trailing bytes
            # can't be mistaken for the next entry's name+terminator (two
            # genuinely different trees could otherwise hash identically).
            h.update(str(os.path.getsize(abs_fp)).encode("utf-8"))
            h.update(b"\0")
            with open(abs_fp, "rb") as f:
                while True:
                    chunk = f.read(chunk_size)
                    if not chunk:
                        break
                    h.update(chunk)

    return h.hexdigest()


def compute_save_location_id(path: str) -> str:
    normalized = os.path.normcase(os.path.abspath(path)).replace("\\", "/")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:12]


def drive_safe_filename_fragment(s: str, max_len: int = 80) -> str:
    s = re.sub(r"[^a-zA-Z0-9._-]+", "_", str(s)).strip("._- ")
    if not s:
        return "save"
    return s[:max_len]


def parse_zip_name_for_fields(filename: str) -> dict:
    """Parse <save_root>_<timestamp>__sha256_<sha12>.zip."""
    base = filename
    if base.lower().endswith(".zip"):
        base = base[:-4]

    sha_idx = base.find(DRIVE_ZIP_NAME_DELIM)
    if sha_idx == -1:
        return {"save_root": None, "timestamp": None, "sha12": None}

    left = base[:sha_idx]
    right = base[sha_idx + len(DRIVE_ZIP_NAME_DELIM) :]

    sha12 = None
    if right:
        m = re.match(r"^([a-zA-Z0-9]+)", right)
        sha12 = (m.group(1) if m else right)[:ZIP_SHA256_PREFIX_LEN]

    m = re.match(r"^(?P<save_root>.+)_(?P<timestamp>[^_]+)$", left)
    if not m:
        return {"save_root": None, "timestamp": None, "sha12": sha12}

    path_id = None
    path_match = re.search(r"__path_([a-zA-Z0-9]+)$", right or "")
    if path_match:
        path_id = path_match.group(1)[:ZIP_SHA256_PREFIX_LEN]

    return {"save_root": m.group("save_root"), "timestamp": m.group("timestamp"), "sha12": sha12, "path_id": path_id}

