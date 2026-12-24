# agents/bookmark_store.py

"""
Read/write helpers for the staged Chrome "Bookmarks" JSON file at
core.path_settings.DATA_DIR / "Bookmarks".

This is the same file preprocessing/bookmark_loader.py stages from the browser and
preprocessing/precompute_embeddings.py indexes into Chroma (via core.bookmark_parser).
The agent's write tools (add_bookmark/move_bookmark/tag_bookmark in agents/tools.py) mutate
this file directly -- instead of only touching Chroma -- so a later
`precompute_embeddings.py --force` re-index stays consistent with what the agent has done.

Chrome bookmark node shapes:
    folder: {"type": "folder", "id": "...", "name": "...", "children": [...], ...}
    url:    {"type": "url", "id": "...", "name": "...", "url": "...", ...}

Note: the "tags" key written by tag_bookmark() is a custom extension of ours. Chrome
itself ignores unknown keys and won't round-trip it, which is fine here since this file
is a one-way staged copy that never gets written back into a real browser profile.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import json

from core.path_settings import DATA_DIR

BOOKMARKS_FILE = DATA_DIR / "Bookmarks"


class BookmarkStoreError(Exception):
    pass


def load() -> Dict[str, Any]:
    if not BOOKMARKS_FILE.exists():
        raise BookmarkStoreError(
            f"Staged bookmarks file not found at {BOOKMARKS_FILE}. "
            "Run preprocessing/bookmark_loader.py first."
        )
    with open(BOOKMARKS_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def save(data: Dict[str, Any]) -> None:
    """Atomic write: temp file in the same directory, then os.replace()."""
    BOOKMARKS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = BOOKMARKS_FILE.with_name(f"{BOOKMARKS_FILE.name}.tmp{os.getpid()}")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=3)
    os.replace(tmp, BOOKMARKS_FILE)


def chrome_time_now() -> str:
    """Chrome/WebKit timestamp: microseconds since 1601-01-01. Good enough for a staged,
    non-browser-facing file -- derived from the current Unix time."""
    return str(int((time.time() + 11644473600) * 1_000_000))


def _walk_nodes(node: Dict[str, Any]):
    """Yield every node (folders and urls) in the subtree rooted at `node`, depth-first."""
    yield node
    for child in node.get("children", []) or []:
        yield from _walk_nodes(child)


def _all_roots(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [r for r in data.get("roots", {}).values() if isinstance(r, dict)]


def next_id(data: Dict[str, Any]) -> str:
    """Mint an id that can't collide with any id already present in the staged file."""
    seen = 0
    for root in _all_roots(data):
        for node in _walk_nodes(root):
            try:
                seen = max(seen, int(node.get("id", 0)))
            except (TypeError, ValueError):
                continue
    return str(max(seen, 999_999) + 1)


def _find_in_children(
    children: List[Dict[str, Any]],
    path: str,
    bookmark_id: Optional[str],
    url: Optional[str],
):
    for child in children:
        if child.get("type") == "url":
            if bookmark_id and str(child.get("id")) == str(bookmark_id):
                return child, children, path
            if url and child.get("url") == url:
                return child, children, path
        elif child.get("type") == "folder":
            sub_path = f"{path}/{child.get('name', '')}" if path else child.get("name", "")
            found = _find_in_children(child.get("children", []) or [], sub_path, bookmark_id, url)
            if found:
                return found
    return None


def find_url_node(
    data: Dict[str, Any],
    *,
    bookmark_id: Optional[str] = None,
    url: Optional[str] = None,
) -> Optional[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]:
    """
    Locate a url-type node by id (preferred) or exact url match.
    Returns (node, parent_children_list, folder_path) or None.
    """
    for root in _all_roots(data):
        found = _find_in_children(root.get("children", []) or [], root.get("name", ""), bookmark_id, url)
        if found:
            return found
    return None


def resolve_folder(data: Dict[str, Any], folder_path: Optional[str]) -> Tuple[List[Dict[str, Any]], str]:
    """
    Resolve a '/'-separated folder path (e.g. 'Bookmarks bar/Work/Docs') to that folder's
    children list, creating intermediate folders as needed, and return the canonical path
    string alongside it. The first segment must match an existing root's name (e.g.
    'Bookmarks bar', 'Other bookmarks') -- new top-level roots can't be created.

    When folder_path is empty, defaults to the top level of the 'other' root.
    """
    parts = [p for p in (folder_path or "").split("/") if p.strip()]

    if not parts:
        other = data.get("roots", {}).get("other")
        if not other:
            raise BookmarkStoreError("No 'other' root found in staged bookmarks file.")
        return other.setdefault("children", []), other.get("name", "other")

    roots = _all_roots(data)
    root = next((r for r in roots if r.get("name") == parts[0]), None)
    if root is None:
        known = ", ".join(repr(r.get("name", "")) for r in roots)
        raise BookmarkStoreError(f"Unknown root folder {parts[0]!r}. Known roots: {known}")

    children = root.setdefault("children", [])
    path_parts = [root.get("name", parts[0])]
    for name in parts[1:]:
        existing = next((c for c in children if c.get("type") == "folder" and c.get("name") == name), None)
        if existing is None:
            existing = {
                "children": [],
                "date_added": chrome_time_now(),
                "date_modified": chrome_time_now(),
                "id": next_id(data),
                "name": name,
                "type": "folder",
            }
            children.append(existing)
        children = existing.setdefault("children", [])
        path_parts.append(name)

    return children, "/".join(path_parts)
