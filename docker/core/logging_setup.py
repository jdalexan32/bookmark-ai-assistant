# core/logging_setup.py

from __future__ import annotations
import os
import sys
import logging
import logging.handlers
from pathlib import Path
from datetime import datetime
import platform
import getpass
from typing import Optional

# Import after standard libs to avoid circular dependency issues
from .path_settings import REPO_ROOT, APP_PLATFORM, CHROMA_DIR, PLATFORM_DIR

def _log_context_banner(logger: logging.Logger) -> None:
    """Logs a banner with application and environment context."""
    show_banner = os.getenv("LOG_BANNER", "1") != "0"
    if not show_banner:
        return

    openai_key_set = "yes" if os.getenv("OPENAI_API_KEY") else "no"

    logger.info("─────────── Application Context ────────────")
    logger.info("User           : %s", getpass.getuser())
    logger.info("Host           : %s", platform.node())
    logger.info("Python         : %s", sys.executable)
    logger.info("Python Version : %s", platform.python_version())
    logger.info("Platform       : %s", APP_PLATFORM)
    logger.info("Repo Root      : %s", REPO_ROOT)
    logger.info("ChromaDB Path  : %s", CHROMA_DIR)
    logger.info("OpenAI Key Set : %s", openai_key_set)
    logger.info("───────────────────────────────────────")


def setup_logging(
    name: str = "preprocess",
    timestamp: str | None = None,
    level: int | None = None,
    log_dir: str | Path | None = None,
) -> logging.Logger:
    """
    Configure logging to a timestamped file with UTF-8.

    Env vars (optional):
      LOG_LEVEL       : "INFO" (default), "DEBUG", "WARNING", ...
      LOG_TO_CONSOLE  : "1" (default) -> also log to console; "0" -> file only
      LOG_BASENAME    : force a log file basename (e.g., "preprocess") across modules

    Args:
      name       : logical logger name and filename prefix
      timestamp  : "YYYYMMDD_HHMMSS" for coordinated multi-file runs
      level      : logging level (overrides LOG_LEVEL if provided)
      log_dir    : override directory for logs (defaults to PLATFORM_DIR/logs)
    """

    # Use provided directory, env override, or fall back to platform-specific logs dir
    env_log_dir = os.getenv("LOG_DIR", "").strip()
    logs_dir = (
        Path(log_dir).resolve()
        if log_dir
        else (Path(env_log_dir).resolve() if env_log_dir else (PLATFORM_DIR / "logs"))
    )
    logs_dir.mkdir(parents=True, exist_ok=True)
    
    ts = timestamp or datetime.now().strftime("%Y%m%d_%H%M%S")
    
    # NEW: allow wrapper to force a single basename across modules
    # e.g., LOG_BASENAME=preprocess  → both bookmark_loader & precompute write into preprocess_<ts>.log
    env_basename = os.getenv("LOG_BASENAME", "").strip()
    basename = env_basename if env_basename else name

    # If multiple modules share the same basename+timestamp, they’ll all write to the same file.
    # That’s intentional for Option B (merge into one canonical log).
    log_path = logs_dir / f"{basename}_{ts}.log"

    # Resolve level (function arg > env > default)
    level_name = os.getenv("LOG_LEVEL", "INFO").upper()
    resolved_level = level if isinstance(level, int) else getattr(logging, level_name, logging.INFO)

    # Use a per-name logger; no propagation to root
    logger = logging.getLogger(basename)
    logger.setLevel(resolved_level)
    logger.propagate = False

    # Clear existing handlers once per process to avoid dupes when re-calling setup
    if logger.handlers:
        for h in list(logger.handlers):
            logger.removeHandler(h)

    # Common formatter
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

    # File handler (UTF-8, rotating)
    fh = logging.handlers.RotatingFileHandler(
        log_path, maxBytes=5_000_000, backupCount=5, encoding="utf-8"
    )
    fh.setLevel(resolved_level)
    fh.setFormatter(fmt)
    logger.addHandler(fh)

    # Optional console handler
    to_console = os.getenv("LOG_TO_CONSOLE", "1") != "0"
    if to_console:
        sh = logging.StreamHandler(stream=sys.stdout)
        sh.setLevel(resolved_level)
        sh.setFormatter(fmt)
        logger.addHandler(sh)

    # Always log init line
    logger.info("Logging initialized -> %s", log_path)

    # Log the context banner after initialization
    _log_context_banner(logger)

    return logger
