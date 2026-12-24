# path_settings.py

"""
Centralized path resolution for Bookmark Assistant.

Container layout assumption:
- Application code and files live in /app
- Persistence is controlled via environment variables (recommended in Azure)

Environment (optional):
  APP_PLATFORM             : 'desktop' | 'docker' | 'azure' (label only)
  DATA_DIR                 : base data directory (default: /app/data)
  CHROMADB_PATH            : Chroma directory (default: /app/chroma_db)
  CHROMADB_AUTH_DIR        : directory containing htpasswd file (default: /app/htpasswd_auth)
  CHROMADB_AUTH_FILE       : full path to htpasswd file (default: <AUTH_DIR>/server.htpasswd)
"""

from __future__ import annotations
import logging, os
from pathlib import Path
from typing import Optional

# All files live in /app (same folder as this file)
APP_ROOT = Path(__file__).resolve().parent  # -> /app in container
REPO_ROOT = APP_ROOT
PLATFORM_DIR = APP_ROOT

# Keep this as a label only (optional)
APP_PLATFORM = os.getenv("APP_PLATFORM", "azure").strip().lower()

# Paths under /app by default (override with env vars as needed)
DATA_DIR = Path(os.getenv("DATA_DIR", str(APP_ROOT / "data"))).resolve()
CHROMA_DIR = Path(os.getenv("CHROMADB_PATH", str(APP_ROOT / "chroma_db"))).resolve()
AUTH_DIR = Path(os.getenv("CHROMADB_AUTH_DIR", str(APP_ROOT / "htpasswd_auth"))).resolve()
AUTH_FILE = Path(os.getenv("CHROMADB_AUTH_FILE", str(AUTH_DIR / "server.htpasswd"))).resolve()

def log_path_warnings(logger: Optional[logging.Logger] = None) -> None:
    log = logger or logging.getLogger("path_settings")
    log.info("APP_ROOT=%s APP_PLATFORM=%s", APP_ROOT, APP_PLATFORM)
    for label, p in [
        ("DATA_DIR", DATA_DIR),
        ("CHROMA_DIR", CHROMA_DIR),
        ("AUTH_DIR", AUTH_DIR),
        ("AUTH_FILE", AUTH_FILE),
    ]:
        if not p.exists():
            log.warning("Path does not exist: %s -> %s", label, p)
