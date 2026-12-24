# bookmark_loader.py

"""
bookmark_loader.py

Stages the browser "Bookmarks" file into the project's data directory for downstream processing.

Behavior
--------
- By default, the destination directory is: <repo>/data and destination file is <repo>/data/Bookmarks
- Honors environment variables to override defaults:
    - DATA_DIR       : directory to hold staged data (default: <repo>/data)
    - BOOKMARKS_DST  : full destination file path (default: <DATA_DIR>/Bookmarks)
    - BOOKMARKS_SRC  : full source file path; if not provided, auto-detects from Chrome/Edge on this OS

Exit Codes
----------
0  success
2  source file missing or unreadable
3  copy failure (I/O, permissions, etc.)
4  internal/unexpected error

Notes
-----
- Designed to be called from a Windows .cmd script, but works cross-platform.
- Creates parent directories as needed (prevents WinError 3).
"""

from __future__ import annotations

import os
import sys
import shutil
from pathlib import Path
from typing import Optional, List, Tuple

from core.logging_setup import setup_logging
from core.path_settings import DATA_DIR as CORE_DATA_DIR

# share timestamp across all logs if provided by the wrapper
ts = os.getenv("LOG_TIMESTAMP")  # None → uses 'now' inside setup_logging
logger = setup_logging("bookmark_loader", timestamp=ts)


def default_data_dir() -> Path:
    # Use centralized DATA_DIR from core/path_settings.py
    return CORE_DATA_DIR


def env_path(name: str, default: Optional[Path] = None) -> Optional[Path]:
    val = os.getenv(name, "").strip()
    if val:
        return Path(val).expanduser().resolve()
    return default


# -----------------------------
# Source auto-detection
# -----------------------------
def windows_candidates() -> List[Path]:
    """Return likely bookmark file locations for Windows (Chrome / Edge)."""
    local = os.getenv("LOCALAPPDATA", "")
    roaming = os.getenv("APPDATA", "")
    candidates: List[Path] = []

    # Chrome profiles
    # Typical locations:
    #   %LOCALAPPDATA%\Google\Chrome\User Data\Default\Bookmarks
    #   %LOCALAPPDATA%\Google\Chrome\User Data\Profile 1\Bookmarks  (…Profile 2, etc.)
    if local:
        chrome_base = Path(local) / "Google" / "Chrome" / "User Data"
        profiles = ["Default"] + [f"Profile {i}" for i in range(1, 10)]
        candidates += [(chrome_base / p / "Bookmarks") for p in profiles]

    # Edge profiles
    #   %LOCALAPPDATA%\Microsoft\Edge\User Data\Default\Bookmarks
    if local:
        edge_base = Path(local) / "Microsoft" / "Edge" / "User Data"
        profiles = ["Default"] + [f"Profile {i}" for i in range(1, 10)]
        candidates += [(edge_base / p / "Bookmarks") for p in profiles]

    # Chrome (old-style) roaming path fallback (rare)
    if roaming:
        candidates.append(Path(roaming) / "Google" / "Chrome" / "User Data" / "Default" / "Bookmarks")

    return candidates


def autodetect_source() -> Optional[Path]:
    """Try to find a bookmarks source file (Windows only)."""
    cand = windows_candidates()
    for p in cand:
        if p.is_file():
            return p
    return None


# -----------------------------
# Copy logic
# -----------------------------
def ensure_parent_dirs(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def copy_bookmarks(src: Path, dst: Path) -> Tuple[bool, str]:
    """
    Copy src -> dst, creating parents for dst as needed.
    Returns (ok, message).
    """
    try:
        ensure_parent_dirs(dst)
        # If src == dst, skip to avoid unnecessary copy and potential lock issues
        if src.resolve() == dst.resolve():
            return True, f"Destination already current: {dst}"
        shutil.copy2(src, dst)
        return True, f"Copied bookmarks from '{src}' -> '{dst}'"
    except Exception as e:
        return False, f"Error copying file: {e}"


# -----------------------------
# Main
# -----------------------------
def main() -> int:
    try:
        # Resolve destinations
        data_dir = env_path("DATA_DIR", default_data_dir())
        bookmarks_dst = env_path("BOOKMARKS_DST", data_dir / "Bookmarks")

        # Resolve source
        bookmarks_src = env_path("BOOKMARKS_SRC")
        if bookmarks_src is None:
            bookmarks_src = autodetect_source()

        logger.info("bookmark_loader starting...")
        logger.info("DATA_DIR      = %s", data_dir)
        logger.info("BOOKMARKS_DST = %s", bookmarks_dst)
        logger.info("BOOKMARKS_SRC = %s", bookmarks_src if bookmarks_src else '(auto-detect failed)')

        # Validate source
        if not bookmarks_src or not bookmarks_src.is_file():
            logger.error("Source bookmarks file not found.")
            logger.error("Provide BOOKMARKS_SRC env var or ensure a supported browser profile exists.")
            return 2

        # Copy
        ok, msg = copy_bookmarks(bookmarks_src, bookmarks_dst)
        if not ok:
            logger.error("Error copying bookmarks: %s", msg)
            return 3

        logger.info("[OK] %s", msg)
        logger.info("Bookmarks staged successfully.")
        return 0

    except KeyboardInterrupt:
        logger.warning("Interrupted by user.")
        return 4
    except Exception as e:
        logger.error("Unexpected error: %s", e)
        return 4


if __name__ == "__main__":
    sys.exit(main())
