# preprocessing/precompute_embeddings.py

"""
Precompute embeddings for bookmarks and store them in ChromaDB.
- Loads bookmarks (with folder hierarchy).
- Normalizes consistently before embedding.
- Encodes all bookmarks into embeddings.
- Stores both original and normalized metadata for flexible filtering and display.

Changes vs previous version:
- No top-level work: everything runs from main()
- Change detection using Bookmarks file mtime (skip unchanged)
- CLI flags: --force, --bookmarks-path, --collection-name, --batch-size
- ✅ Portable export payload: --emit-artifact writes JSONL or JSONL.GZ
- ✅ Embeddings are coerced to JSON-serializable lists of floats
"""

from __future__ import annotations

import os
import sys
import logging
import argparse
import hashlib
import json
from pathlib import Path
from typing import List, Tuple, Any

from core.bootstrap import ensure_repo_root_on_path
ensure_repo_root_on_path(levels_up=1, marker=".git")   # repo root is one level above preprocessing/

# IMPORTANT: configure logging early BEFORE importing other modules that use logging
from core.logging_setup import setup_logging

ts = os.getenv("LOG_TIMESTAMP")

# Route preprocessing logs to repo-root/logs explicitly
_repo_root = Path(__file__).resolve().parents[1]
_preprocess_logs_dir = _repo_root / "logs"
logger = setup_logging("preprocess", timestamp=ts, log_dir=_preprocess_logs_dir)
# ------------------------------------------------------------------------------

from core.path_settings import DATA_DIR
from core.bookmark_parser import load_bookmarks_from_file
from core.text_normalization import normalize_doc_fields
from core.embedding_generator import load_model, generate_embeddings, DEFAULT_MODEL
from core.vector_db import (
    initialize_chroma_client, get_or_create_collection,
    add_documents_to_collection, Credentials, load_credentials_from_env, AuthError
)

# -----------------------------
# Helpers
# -----------------------------
def _default_bookmarks_path() -> Path:
    return (DATA_DIR / "Bookmarks").resolve()

def _index_stamp_path() -> Path:
    return (DATA_DIR / ".bookmarks.index.mtime").resolve()

def _read_last_index_mtime(stamp: Path) -> float | None:
    if not stamp.exists():
        return None
    try:
        return float(stamp.read_text().strip())
    except Exception:
        return None

def _write_last_index_mtime(stamp: Path, mtime: float) -> None:
    stamp.parent.mkdir(parents=True, exist_ok=True)
    stamp.write_text(str(mtime), encoding="utf-8")

def _needs_reindex(bookmarks_file: Path, stamp: Path, force: bool) -> bool:
    if force:
        return True
    if not bookmarks_file.exists():
        return True
    last = _read_last_index_mtime(stamp)
    if last is None:
        return True
    try:
        if bookmarks_file.stat().st_mtime > last:
            return True
    except FileNotFoundError:
        return True

    return False
    
def _stable_id(norm_url: str, norm_path: str) -> str:
    """
    Deterministic ID for cases where Chrome 'id' is missing/empty.
    Prevents collisions and keeps upserts stable across runs.
    """
    raw = f"{norm_url}|{norm_path}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()

def _build_payloads(raw: List[Tuple[str, str, str, str]]) -> tuple[List[str], List[str], List[dict]]:
    documents: List[str] = []
    ids: List[str] = []
    metadatas: List[dict] = []

    for bookmark_id, title, url, path in raw:
        doc, norm_title, norm_url, norm_path = normalize_doc_fields(title, url, path)
        documents.append(doc)

        bid = (bookmark_id or "").strip()
        ids.append(bid if bid else _stable_id(norm_url, norm_path))

        metadatas.append(
            {
                "title": title,
                "url": url,
                "path": path,
                "title_norm": norm_title,
                "url_norm": norm_url,
                "path_norm": norm_path,
                "source": "chrome_bookmarks",
            }
        )

    return documents, ids, metadatas

def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Precompute bookmark embeddings.")
    parser.add_argument(
        "--bookmarks-path",
        type=Path,
        default=_default_bookmarks_path(),
        help="Path to the Chrome Bookmarks JSON (default: %(default)s)",
    )
    parser.add_argument(
        "--collection-name",
        default=os.getenv("CHROMA_COLLECTION", "bookmarks"),
        help='Chroma collection name (default: "bookmarks" or CHROMA_COLLECTION env)',
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=int(os.getenv("UPSERT_BATCH", "200")),
        help="Upsert batch size for Chroma (default: 200 or UPSERT_BATCH env)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force re-index even if Bookmarks file mtime is unchanged.",
    )
    parser.add_argument(
        "--emit-artifact",
        action="store_true",
        help="Write JSONL artifact for Azure-side upsert job (no remote writes required).",
    )
    parser.add_argument(
        "--artifact-path",
        type=Path,
        default=(_repo_root / "artifacts" / "bookmarks_embeddings.jsonl.gz"),
        help="Path to write JSONL artifact (default: %(default)s). Use .jsonl or .jsonl.gz",
    )
    return parser.parse_args(argv)

def _load_and_prepare_bookmarks(bookmarks_path: Path) -> tuple[List[str], List[str], List[dict]] | None:
    if not bookmarks_path.exists():
        logger.error("Bookmarks file not found: %s", bookmarks_path)
        return None
    try:
        raw_bookmarks = load_bookmarks_from_file(str(bookmarks_path))
    except Exception: # Let the logger capture the exception info
        logger.exception("Failed to parse bookmarks file: %s", bookmarks_path)
        return None
    if not raw_bookmarks:
        logger.warning("No bookmarks found in file '%s'; index will be empty.", bookmarks_path)
        return [], [], []
    return _build_payloads(raw_bookmarks)

def _write_jsonl_artifact(
    out_path: Path,
    ids: List[str],
    documents: List[str],
    metadatas: List[dict],
    embeddings: Any,
    *,
    header: dict | None = None,
) -> None:
    """
    Write an offline ingestion artifact (JSONL or JSONL.GZ) that can be uploaded
    to Azure Storage and later upserted by an Azure-side job.

    Key properties:
    - Portable across Chroma versions (no internal DB files)
    - Embeddings are coerced to JSON-serializable lists of floats
    - Supports .jsonl and .jsonl.gz output based on filename suffix
    """

    if not (len(ids) == len(documents) == len(metadatas) == len(embeddings)):
        raise ValueError("ids, documents, metadatas, embeddings must be the same length")

    out_path.parent.mkdir(parents=True, exist_ok=True)

    is_gz = out_path.suffix.lower() == ".gz"
    if is_gz:
        import gzip
        open_fn = lambda p: gzip.open(p, "wt", encoding="utf-8")
    else:
        open_fn = lambda p: p.open("w", encoding="utf-8")

    def to_jsonable_embedding(e: Any) -> list[float]:
        # numpy array -> list
        if hasattr(e, "tolist"):
            e = e.tolist()
        # ensure plain floats (keeps JSON stable)
        return [float(x) for x in e]

    with open_fn(out_path) as f:
        if header:
            f.write(json.dumps(header, ensure_ascii=False) + "\n")

        for _id, doc, meta, emb in zip(ids, documents, metadatas, embeddings):
            rec = {
                "id": _id,
                "document": doc,
                "metadata": meta or {},
                "embedding": to_jsonable_embedding(emb),
            }
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

# -----------------------------
# Main
# -----------------------------
def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)

    logger.debug("precompute script: %s", __file__)

    # Load model
    model_name = os.getenv("EMBEDDING_MODEL", DEFAULT_MODEL)
    model = load_model(model_name)

    bookmarks_path: Path = args.bookmarks_path.resolve()
    index_stamp = _index_stamp_path()

    # Log model + dim (fast, no embeddings computed yet)
    emb_dim = None
    try:
        emb_dim = getattr(model, "get_sentence_embedding_dimension", lambda: None)()
    except Exception:
        emb_dim = None

    logger.info("Starting preprocessing...")
    logger.info("BOOKMARKS_PATH = %s", bookmarks_path)
    logger.info("DATA_DIR       = %s", DATA_DIR)
    logger.info("Embedding model: %s", model_name)
    if emb_dim:
        logger.info("Embedding dim (model): %s", emb_dim)

    # Change detection
    if not _needs_reindex(bookmarks_path, index_stamp, args.force):
        logger.info("No changes detected in Bookmarks. Skipping re-index.")
        return 0

    # 1) Load bookmarks
    payloads = _load_and_prepare_bookmarks(bookmarks_path)
    if payloads is None: # Error during loading/parsing
        return 3
    documents, ids, metadatas = payloads
    logger.info("Prepared %d bookmarks for embedding.", len(ids))

    # 3) Embed
    try:
        embeddings = generate_embeddings(model, documents) # Use the already-loaded model
    except Exception:
        logger.exception("Failed to generate embeddings")
        return 4

    if len(embeddings) != len(ids):
        logger.error("Embeddings count mismatch with documents/ids.")
        return 5

    # 3.5) Optionally emit offline artifact for Azure-side upsert job
    if args.emit_artifact:
        try:
            artifact_path: Path = args.artifact_path.resolve()
            logger.info("Writing artifact JSONL: %s", artifact_path)

            # Optional header record (handy for debugging / traceability)
            header = {
                "_schema": "bookmark-assistant.upsert.v1",
                "embedding_model": model_name,
                "embedding_dim": emb_dim,
                "record_count": len(ids),
                "source": "desktop_preprocessing",
            }

            _write_jsonl_artifact(
                out_path=artifact_path,
                ids=ids,
                documents=documents,
                metadatas=metadatas,
                embeddings=embeddings,
                header=header,
            )
            logger.info("✅ Artifact written (%d records).", len(ids))
        except Exception:
            logger.exception("Failed to write artifact")
            return 7

    # 4) Upsert into Chroma
    try:
        creds = load_credentials_from_env()
        if creds is None:
            # Optional interactive fallback for manual runs; skip this if you only use env vars
            import getpass
            user = os.getenv("CHROMADB_USER") or input("Chroma username: ").strip()
            pw = getpass.getpass("Chroma password: ")
            creds = Credentials(username=user, password=pw)
        
        client = initialize_chroma_client(creds=creds)
        collection = get_or_create_collection(client, name=args.collection_name, allow_create=True)
        add_documents_to_collection(
            collection,
            documents=documents,
            embeddings=embeddings,
            ids=ids,
            metadatas=metadatas,
            batch=args.batch_size
        )

    except AuthError as e:
        logger.error("Authentication failed: %s", e)
        return 6
    except Exception:
        logger.exception("Failed to upsert into Chroma")
        return 6
    
    # 5) Stamp last processed mtime
    try:
        _write_last_index_mtime(index_stamp, bookmarks_path.stat().st_mtime)
    except Exception as e:
        logger.warning("Could not write index stamp file: %s", e)

    # 6) Final status and clean exit
    try:
        try:
            total = collection.count()
        except Exception as e:
            total = -1
            logger.warning("Could not fetch collection count: %s", e)

        logger.info("✅ Preprocessing complete. Bookmarks normalized, indexed, and stored.")
        logger.info("📌 Collection '%s' count: %d", collection.name, total)
        return 0
    except Exception as e:
        logger.error("❌ Unexpected error while finalizing preprocessing: %s", e)
        return 1

if __name__ == "__main__":
    sys.exit(main())
