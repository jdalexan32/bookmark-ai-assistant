# vector_db.py

"""
ChromaDB helpers: client init, collection access, batch upserts, queries, and simple auth.

Key improvements:
- No top-level execution.
- initialize_chroma_client(): single, reusable PersistentClient bound to CHROMA_DIR.
- get_or_create_collection(): idempotent and explicit (no embedding function).
- add_documents_to_collection(): chunked upserts for large datasets.
- search_collection(): thin, version-friendly wrapper over .query().
- authenticate_user(): bcrypt verification against AUTH_FILE, ignoring comments/blank lines.

Env/paths are taken from path_settings.py:
  - DATA_DIR, CHROMA_DIR, AUTH_FILE
"""

from __future__ import annotations

import os
import logging
from pathlib import Path
from datetime import datetime, timezone

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import bcrypt  # type: ignore

import chromadb # type: ignore
from chromadb.api import ClientAPI, Collection
from chromadb.config import Settings

from .path_settings import REPO_ROOT, CHROMA_DIR, AUTH_FILE

logger = logging.getLogger(__name__) # Use a module-specific logger

from dotenv import load_dotenv
load_dotenv(override=False)  # pulls .env into os.environ for CLI tools too

# ────────────────────────────────────────────────────────────────────────────────
# Authentication & Credential Management
# ────────────────────────────────────────────────────────────────────────────────
class AuthError(Exception):
    pass

@dataclass(frozen=True)
class Credentials:
    username: str
    password: str

def _read_pass_from_file(path: str) -> Optional[str]:
    try:
        p = Path(path)
        if not p.exists():
            logging.warning("⚠️ Password file not found: %s", path)
            return None
        if p.stat().st_size > 1024 * 1024:  # 1 MB safety cap
            logging.error("⚠️ Password file too large; refusing to read.")
            return None
        return p.read_text(encoding="utf-8").strip()
    except Exception as e:
        logging.warning("⚠️ Failed to read password file: %s", e)
        return None

def load_credentials_from_env() -> Optional[Credentials]:
    """
    Non-interactive creds loader for scheduled/CLI usage.

    Supported env vars:
      - CHROMADB_USER       : required if using env auth
      - CHROMADB_PASS_FILE  : path to file that contains the password (preferred)
      - CHROMADB_PASS       : password value (fallback; less secure)
      - CHROMADB_BYPASS_AUTH= "1" to disable auth (NOT RECOMMENDED; for local dev only)
    """
    if os.getenv("CHROMADB_BYPASS_AUTH") == "1":
        logging.warning("⚠️ AUTH BYPASS ENABLED")
        return Credentials(username="__bypass__", password="__bypass__")

    user = os.getenv("CHROMADB_USER", "").strip()
    if not user:
        logging.warning("⚠️ CHROMADB_USER not set")
        return None

    pw = None
    pw_file = os.getenv("CHROMADB_PASS_FILE", "").strip()
    if pw_file:
        try:
            # NEW: resolve relative to REPO_ROOT
            _p = Path(pw_file)
            if not _p.is_absolute():
                _p = (REPO_ROOT / pw_file).resolve()
            if _p.exists():
                pw = _read_pass_from_file(str(_p))
            else:
                logging.warning("⚠️ CHROMADB_PASS_FILE path does not exist: %s", pw_file)
        except Exception as e:  # pragma: no cover
            logging.warning("⚠️ Failed to read CHROMADB_PASS_FILE: %s", e)
        
    if not pw:
        pw = os.getenv("CHROMADB_PASS", "").strip() or None

    if not pw:
        logging.warning("⚠️ CHROMADB_PASS or CHROMADB_PASS_FILE not set or empty")
        return None

    return Credentials(username=user, password=pw)


# ────────────────────────────────────────────────────────────────────────────────
# Simple bcrypt-based user authentication (optional)
# ──────────────────────────────────────────────────────────────────────────────── 
def authenticate_user(
    username: str,
    password: str,
    auth_file: Optional[Path] = None,
) -> bool:
    """
    Authenticate a user against an htpasswd file (bcrypt only) stored in AUTH_FILE.
    (format: 'username:<bcrypt_hash>' one per line, lines may contain comments).
    Returns True on successful match, False otherwise.

    Notes / behavior:
    - Requires bcrypt htpasswd entries (e.g., $2y$, $2b$, $2a$).
    - Uses constant-time comparison inside bcrypt.checkpw().
    - Fails closed on any parse / IO / crypto error.
    """
    if not username or not password:
        return False

    auth_file = Path(auth_file) if auth_file else AUTH_FILE

    try:
        if not auth_file.exists():
            logger.error("Auth file not found: %s", auth_file)
            return False

        # Read once; htpasswd is small.
        lines = auth_file.read_text(encoding="utf-8", errors="replace").splitlines()

        # Find matching username line; format is "user:hash"
        stored_hash: Optional[str] = None
        for raw in lines:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if ":" not in line:
                continue
            user, h = line.split(":", 1)
            if user == username:
                stored_hash = h.strip()
                break

        if not stored_hash:
            logger.warning("Auth failed: user '%s' not found in htpasswd.", username)
            return False

        # Only bcrypt supported (Apache htpasswd bcrypt usually starts with $2y$)
        if not stored_hash.startswith(("$2y$", "$2b$", "$2a$")):
            logger.error(
                "Unsupported htpasswd hash format for user '%s'. Expected bcrypt ($2y/$2b/$2a).",
                username,
            )
            return False

        pw_bytes = password.encode("utf-8", errors="strict")

        # bcrypt hashes are ASCII-safe; utf-8 is fine, but keep a conservative fallback.
        try:
            hash_bytes = stored_hash.encode("utf-8", errors="strict")
        except UnicodeEncodeError:
            # extremely unlikely; fail closed or fallback if you prefer
            hash_bytes = stored_hash.encode("latin-1", errors="strict")

        ok = bcrypt.checkpw(pw_bytes, hash_bytes)
        if not ok:
            logger.warning("Auth failed: invalid password for user '%s'.", username)
        return ok

    except Exception as e:
        # Fail closed: no auth on any error.
        logger.exception("Authentication error for user '%s': %s", username, e)
        return False


# ────────────────────────────────────────────────────────────────────────────────
# Central authentication check
# ────────────────────────────────────────────────────────────────────────────────
def _require_authenticated_credentials(creds: Credentials) -> None:
    # Allow explicit local bypass for dev only
    if creds.username == "__bypass__" and creds.password == "__bypass__":
        logger.warning("⚠️ CHROMADB_BYPASS_AUTH=1 set. Authentication is DISABLED.")
        return

    ok = authenticate_user(creds.username, creds.password)
    if not ok:
        raise AuthError("Invalid credentials for Chroma access.")


# ────────────────────────────────────────────────────────────────────────────────
# Client / Collection
# ────────────────────────────────────────────────────────────────────────────────
def initialize_chroma_client(*, creds: Optional[Credentials] = None) -> ClientAPI:
    """
    Auth-enforced creation of a persistent Chroma client.
    You MUST pass credentials explicitly or set env vars (CHROMADB_USER/CHROMADB_PASS_FILE|CHROMADB_PASS).

    Raises:
      - AuthError if authentication fails or creds are missing.
    """
    # 1) Source credentials
    effective = creds or load_credentials_from_env()
    if effective is None:
        raise AuthError(
            "No credentials provided. Set CHROMADB_USER + (CHROMADB_PASS_FILE or CHROMADB_PASS) "
            "or pass creds=Credentials(user, pass)."
        )
    
    # 2) Verify before touching the DB
    _require_authenticated_credentials(effective)

    # 3) Proceed creating the client only after auth
    CHROMA_DIR.mkdir(parents=True, exist_ok=True)
    settings = Settings(
        anonymized_telemetry=False,
        allow_reset=False,
        is_persistent=True,
        persist_directory=str(CHROMA_DIR),
    )
    client = chromadb.PersistentClient(path=str(CHROMA_DIR), settings=settings)
    logger.debug("Initialized Chroma PersistentClient at %s for user '%s'", CHROMA_DIR, effective.username)
    return client

# Code below is the old version without auth, kept for reference.
# def initialize_chroma_client() -> ClientAPI:
#     """
#     Create a persistent Chroma client rooted at CHROMA_DIR.
#     Safe to call multiple times (creates a new client handle).
#     """
#     CHROMA_DIR.mkdir(parents=True, exist_ok=True)
#     settings = Settings(
#         anonymized_telemetry=False,
#         allow_reset=False,
#         is_persistent=True,
#         persist_directory=str(CHROMA_DIR),
#     )
#     client = chromadb.PersistentClient(path=str(CHROMA_DIR), settings=settings)
#     logger.debug("Initialized Chroma PersistentClient at %s", CHROMA_DIR)
#     return client


def get_or_create_collection(
    client: ClientAPI,
    name: str = "bookmarks",
    metadata: Optional[Dict[str, Any]] = None,
    allow_create: bool = True,  # <- add + default
) -> Collection:
    """
    Get existing or create a new collection with the given name.
    We compute embeddings client-side, so no embedding_function is set here.
    """
    try:
        col = client.get_collection(name=name)
        return col
    except Exception:
        # If not found, create it
        pass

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

    # Default includes: docs, metadatas, distances, ids
    include = include or ["documents", "metadatas", "distances", "ids"]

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
