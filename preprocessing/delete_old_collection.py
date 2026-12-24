# delete_old_collection.py

r"""
Safely delete a ChromaDB collection.

Features:
- --list                : list existing collections and exit
- [-y | --yes]          : delete without interactive prompt (for CI/cron)
- [name]                : collection name to delete (default: "bookmarks")
- --dry-run             : show what would be deleted, but make no changes
Exit codes:
  0 = success / no-op
  1 = runtime error (client issues, API failure)
  2 = collection not found
  3 = deletion cancelled by user

Usage examples to run from repo root:
    conda run -n ai-env python -m preprocessing.delete_old_collection bookmarks --list
    conda run -n ai-env python -m preprocessing.delete_old_collection bookmarks -y
"""

from __future__ import annotations

import argparse
import sys
from typing import List

# Ensure repo root is on sys.path so `core` imports work when running from preprocessing/ ------
import sys
from pathlib import Path

repo_root = Path(__file__).resolve().parents[1]
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))
# ----------------------------------------------------------------------------------------------

from core.vector_db import initialize_chroma_client, Credentials, load_credentials_from_env, AuthError


def list_collections() -> List[str]:
    try:
        creds = load_credentials_from_env()
        if creds is None:
            raise AuthError("Missing CHROMADB_USER/CHROMADB_PASS_FILE|CHROMADB_PASS")
        client = initialize_chroma_client(creds=creds)
        cols = client.list_collections()
        return sorted(getattr(c, "name", str(c)) for c in cols)
    except AuthError as e:
        print(f"❌ Auth error: {e}", file=sys.stderr)
        return []
    except Exception as e:
        print(f"⚠️ Failed to list collections: {e}", file=sys.stderr)
        return []

# previous version without auth:
# def list_collections() -> List[str]:
#     """Return a list of all existing collection names."""
#     try:
#         client = initialize_chroma_client()
#         cols = client.list_collections()
#         return sorted(getattr(c, "name", str(c)) for c in cols)
#     except Exception as e:
#         print(f"⚠️ Failed to list collections: {e}", file=sys.stderr)
#         return []


def delete_collection(name: str, assume_yes: bool = False, dry_run: bool = False) -> int:
    try:
        creds = load_credentials_from_env()
        if creds is None:
            raise AuthError("Missing CHROMADB_USER/CHROMADB_PASS_FILE|CHROMADB_PASS")
        client = initialize_chroma_client(creds=creds)
    except AuthError as e:
        print(f"❌ Auth error: {e}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"❌ Could not initialize Chroma client: {e}", file=sys.stderr)
        return 1

# Previous version without auth:
# def delete_collection(name: str, assume_yes: bool = False, dry_run: bool = False) -> int:
#     """Delete the specified collection. Returns an exit code."""
#     try:
#         client = initialize_chroma_client()
#     except Exception as e:
#         print(f"❌ Could not initialize Chroma client: {e}", file=sys.stderr)
#         return 1

    try:
        existing = [c.name for c in client.list_collections()]
    except Exception as e:
        print(f"❌ Failed to fetch collections: {e}", file=sys.stderr)
        return 1

    if name not in existing:
        print(f"ℹ️ Collection '{name}' not found. Existing: {', '.join(sorted(existing)) or '(none)'}")
        return 2

    if dry_run:
        print(f"🧪 DRY-RUN: Would delete collection '{name}'. No changes made.")
        return 0

    if not assume_yes:
        try:
            confirm = input(f"Are you sure you want to delete collection '{name}'? (y/N): ").strip().lower()
        except EOFError:
            # Non-interactive TTY without --yes
            confirm = "n"

        if confirm != "y":
            print("❌ Deletion cancelled.")
            return 3

    try:
        client.delete_collection(name)
        print(f"✅ Collection '{name}' deleted successfully.")
        return 0
    except Exception as e:
        print(f"⚠️ Failed to delete collection '{name}': {e}", file=sys.stderr)
        return 1


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Delete a ChromaDB collection safely.")
    p.add_argument(
        "name",
        nargs="?",
        default="bookmarks",
        help="Collection name to delete (default: %(default)s)",
    )
    p.add_argument(
        "-y", "--yes",
        action="store_true",
        help="Do not prompt for confirmation; delete immediately.",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would happen, but make no changes.",
    )
    p.add_argument(
        "--list",
        action="store_true",
        help="List existing collections and exit.",
    )
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    if args.list:
        cols = list_collections()
        if cols:
            print("📚 Existing collections:")
            for c in cols:
                print(f"  - {c}")
        else:
            print("📚 No collections found.")
        return 0

    return delete_collection(args.name, assume_yes=args.yes, dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
