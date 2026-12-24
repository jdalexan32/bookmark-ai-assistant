# core/path_settings.py

"""
Centralized path resolution for Bookmark Assistant.

- Computes absolute paths relative to the repository root (parent of core/).
- Supports platform-specific subfolders (desktop/ or docker/).
- Allows environment overrides for Chroma and auth locations.
- Provides lightweight logging helpers to surface configuration and missing paths
  without leaking sensitive data.

Environment (optional):
  APP_PLATFORM             : 'desktop' (default) | 'docker' | 'azure'
  CHROMADB_PATH            : override absolute/relative path to Chroma directory
  CHROMADB_AUTH_DIR        : override directory containing htpasswd file
  CHROMADB_AUTH_FILE       : override full path to htpasswd file
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Dict, Optional, Iterable, Tuple

# ------------------------------------------------------------------------------
# Core resolution (repo-root aware)
# ------------------------------------------------------------------------------

# repo root = parent of core/
REPO_ROOT = Path(__file__).resolve().parents[1]

# Determine platform from environment ('desktop' or 'docker'), default to 'desktop'
APP_PLATFORM = os.getenv("APP_PLATFORM", "desktop").strip().lower()
if APP_PLATFORM not in ("desktop", "docker", "azure"):
    raise ValueError(f"Invalid APP_PLATFORM '{APP_PLATFORM}'. Must be 'desktop' or 'docker' or 'azure'.")

PLATFORM_DIR = (REPO_ROOT / APP_PLATFORM).resolve()

# Shared data/ at repo root
DATA_DIR = (REPO_ROOT / "data").resolve()

# Chroma vector DB directory (default under repo root, overridable)
CHROMA_DIR = Path(
    os.getenv("CHROMADB_PATH", str(REPO_ROOT / "chroma_db"))
).resolve()

# Auth (htpasswd) directory/file (default under <platform>/htpasswd_auth, overridable)
AUTH_DIR = Path(
    os.getenv("CHROMADB_AUTH_DIR", str(PLATFORM_DIR / "htpasswd_auth"))
).resolve()

AUTH_FILE = Path(
    os.getenv("CHROMADB_AUTH_FILE", str(AUTH_DIR / "server.htpasswd"))
).resolve()

def log_path_warnings(logger: Optional[logging.Logger] = None) -> None:
    log = logger or logging.getLogger("path_settings")
    for label, p in [
        ("DATA_DIR", DATA_DIR),
        ("CHROMA_DIR", CHROMA_DIR),
        ("AUTH_DIR", AUTH_DIR),
        ("AUTH_FILE", AUTH_FILE),
    ]:
        if not p.exists():
            log.warning("Path does not exist: %s -> %s", label, p)
