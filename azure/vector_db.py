# vector_db.py

"""
ChromaDB helpers for a remote Chroma server (separate container/service).

- initialize_chroma_client(): connects via HttpClient(host, port)
- get_or_create_collection(): idempotent access (no embedding function)
- add_documents_to_collection(): chunked upserts
- search_collection(): thin wrapper over .query()

Authentication is handled at the application layer (Streamlit login).
"""

from __future__ import annotations

import os
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import chromadb
from chromadb.config import Settings
from chromadb.api.models.Collection import Collection

logger = logging.getLogger(__name__) # Use a module-specific logger

# Optional: only for local dev
try:
    from dotenv import load_dotenv
    if os.getenv("LOAD_DOTENV", "0") == "1":
        load_dotenv(override=False) # Pulls .env into os.environ for imports, doesm't override existing vars
except Exception:
    pass


# ────────────────────────────────────────────────────────────────────────────────
# Client / Collection
# ────────────────────────────────────────────────────────────────────────────────
from chromadb.config import Settings

def initialize_chroma_client() -> chromadb.HttpClient:
    """
    Connect to a remote Chroma server (separate container/service).

    Required env vars (recommended):
      CHROMADB_HOST : hostname or FQDN of the chromadb service (e.g. 'chromadb')
      CHROMADB_PORT : port (default 8000)

    Note: CHROMA_DIR is not used in HttpClient mode; persistence is handled by the Chroma server container.
    """

    chroma_host = os.getenv("CHROMADB_HOST", "chromadb").strip()
    chroma_port = int(os.getenv("CHROMADB_PORT", "8000"))

    client_settings = Settings(
        anonymized_telemetry=False,
        # allow_reset=True,  # only if you explicitly need it (dangerous in prod)
    )

    logger.info("Connecting to Chroma via HttpClient host=%s port=%s (remote server)", chroma_host, chroma_port)

    client = chromadb.HttpClient(
        host=chroma_host,
        port=chroma_port,
        settings=client_settings,
    )

    # Preflight connectivity check (highly recommended in Azure)
    try:
        client.heartbeat()
        logger.info("Chroma heartbeat OK")
    except Exception:
        logger.exception("Chroma heartbeat failed (connectivity/auth)")
        raise

    logger.debug("Initialized Chroma HttpClient host=%s port=%s", chroma_host, chroma_port)
    return client

def _is_not_found_error(exc: Exception) -> bool:
    # Chroma error types vary by version; fall back to message check.
    try:
        from chromadb.errors import NotFoundError  # type: ignore
    except Exception:
        NotFoundError = ()  # type: ignore
    if NotFoundError and isinstance(exc, NotFoundError):
        return True
    return "not found" in str(exc).lower()


def get_or_create_collection(
    client: chromadb.HttpClient,
    name: str = "bookmarks",
    metadata: Optional[Dict[str, Any]] = None,
    *,
    allow_create: bool = True,
) -> Collection:
    """
    Get an existing collection. Optionally create it when missing.
    We compute embeddings client-side, so no embedding_function is set here.
    """
    logger.info("Accessing Chroma collection '%s'", name)
    try:
        col = client.get_collection(name=name)
        return col
    except Exception as e:
        if not allow_create:
            raise RuntimeError(
                f"Chroma collection '{name}' not found or unavailable; refusing to create."
            ) from e
        if not _is_not_found_error(e):
            raise

    # Chroma requires non-empty metadata on creation. Add a timestamp if none is provided.
    md = metadata or {}
    if not md:
        md["created_at"] = datetime.now(timezone.utc).isoformat()

    col = client.create_collection(
        name=name,
        metadata=md,
        # NOTE: no embedding_function because we precompute embeddings.
    )
    logger.info("Created Chroma collection '%s' (metadata=%s)", name, md or "{}")
    return col


# ────────────────────────────────────────────────────────────────────────────────
# Upserts
# ────────────────────────────────────────────────────────────────────────────────

def add_documents_to_collection(
    collection: Collection,
    documents: List[str],
    embeddings: List[List[float]],
    ids: List[str],
    metadatas: Optional[List[Dict[str, Any]]] = None,
    batch: int = 200,
) -> None:
    """
    Upsert documents/embeddings/ids (+ optional metadatas) in batches.
    """
    if not (len(documents) == len(embeddings) == len(ids)):
        raise ValueError("documents, embeddings, and ids must have the same length")
    if metadatas is not None and len(metadatas) != len(ids):
        raise ValueError("metadatas length must match ids length when provided")

    n = len(ids)
    if n == 0:
        logger.info("Nothing to upsert: empty payload.")
        return

    batch = max(1, int(batch))
    for i in range(0, n, batch):
        j = min(i + batch, n)
        logger.debug("Upserting batch %d-%d of %d into '%s'", i, j, n, collection.name)
        collection.upsert(
            documents=documents[i:j],
            embeddings=embeddings[i:j],
            ids=ids[i:j],
            metadatas=None if metadatas is None else metadatas[i:j],
        )
    logger.info("Upserted %d items into collection '%s' (batch=%d)", n, collection.name, batch)


# ────────────────────────────────────────────────────────────────────────────────
# Search / Query
# ────────────────────────────────────────────────────────────────────────────────

def search_collection(
    collection: Collection,
    *,
    query_embeddings: Optional[List[List[float]]] = None,
    query_texts: Optional[List[str]] = None,
    n_results: int = 10,
    where: Optional[Dict[str, Any]] = None,
    where_document: Optional[Dict[str, Any]] = None,
    include: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Thin wrapper over Chroma's .query(). Supports both query_embeddings and query_texts.
    Use 'where' for server-side metadata filters (operators: gt/gte/lt/lte/ne/eq/in/nin).
    For substring "contains", prefer client-side filtering for compatibility.
    """
    if not query_embeddings and not query_texts:
        raise ValueError("Provide either query_embeddings or query_texts")

    # Default includes: docs, metadatas, distances
    include = include or ["documents", "metadatas", "distances"]

    kwargs: Dict[str, Any] = {
        "n_results": int(n_results),
        "include": include,
    }
    if query_embeddings is not None:
        kwargs["query_embeddings"] = query_embeddings
    if query_texts is not None:
        kwargs["query_texts"] = query_texts
    if where is not None:
        kwargs["where"] = where
    if where_document is not None:
        kwargs["where_document"] = where_document

    result = collection.query(**kwargs)

    # Best-effort compact summary for logs (never break the call path)
    try:
        logger.info(_summarize_query_result(result))
    except Exception:
        pass

    return result

# ────────────────────────────────────────────────────────────────────────────────
# Summarize Query Results
# ────────────────────────────────────────────────────────────────────────────────

def _summarize_query_result(res: Dict[str, Any], sample_limit: int = 3) -> str:
    docs_batches = res.get("documents") or []
    metas_batches = res.get("metadatas") or []
    n_batches = len(docs_batches)
    n_items = sum(len(b or []) for b in docs_batches)
    # Peek a couple of titles/paths for sanity logging
    samples = []
    for batch in metas_batches[:sample_limit]:
        for m in (batch or [])[:sample_limit]:
            title = (m or {}).get("title") or (m or {}).get("title_norm") or ""
            path = (m or {}).get("path") or (m or {}).get("path_norm") or ""
            if title or path:
                samples.append(f"[{path}] {title}")
    s = "; ".join(samples[:sample_limit])
    return f"Query → batches={n_batches}, items={n_items}, sample={s!r}"
