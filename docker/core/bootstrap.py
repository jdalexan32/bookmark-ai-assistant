# core/bootstrap.py

from __future__ import annotations
from pathlib import Path
import sys
from typing import Optional

def ensure_repo_root_on_path(levels_up: int = 1, marker: Optional[str] = None) -> None:
    """
    Ensure the repository root is on sys.path.

    If `marker` is provided (e.g., '.git' or 'pyproject.toml'), we search upward
    for a directory containing it; otherwise we go up `levels_up` parents from this file.
    """
    this_file = Path(__file__).resolve()

    if marker:
        cur = this_file.parent
        while True:
            if (cur / marker).exists():
                repo_root = cur
                break
            if cur.parent == cur:
                repo_root = this_file.parent
                break
            cur = cur.parent
    else:
        # parent == parents[0]
        repo_root = this_file.parents[levels_up - 1] if levels_up >= 0 else this_file.parent

    repo_root_str = str(repo_root)
    if repo_root_str not in sys.path:
        sys.path.insert(0, repo_root_str)
