# azure_ingest_upsert.py

"""
Azure-side ingest job for Bookmark Assistant.

Reads a portable JSONL(.gz) payload (generated on desktop) and upserts into a
running Chroma server via HttpClient.

Supports three input modes:
  1) PAYLOAD_PATH      → local/Azure Files path
  2) BLOB_URL          → direct SAS URL
  3) BLOB_URL_B64      → base64-encoded SAS URL (recommended)

Env vars:
  CHROMADB_HOST      (default: "chromadb")
  CHROMADB_PORT      (default: "8000")
  COLLECTION_NAME    (default: "bookmarks")
  UPSERT_BATCH       (default: "200")
  PAYLOAD_PATH       (optional)
  BLOB_URL           (optional)

Exactly one of PAYLOAD_PATH, BLOB_URL, or BLOB_URL_B64 must be set.
"""

from __future__ import annotations

import os
import gzip
import json
import base64
import tempfile
from typing import Any, Dict, Iterable, Optional

import chromadb
from chromadb.config import Settings
from azure.identity import DefaultAzureCredential
from azure.storage.blob import BlobClient

try:
    import requests
except Exception:
    requests = None


# ---------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------

def _decode_blob_url() -> Optional[str]:
    """Resolve blob URL from env (supports base64)."""
    blob_url = os.environ.get("BLOB_URL")
    blob_url_b64 = os.environ.get("BLOB_URL_B64")

    if blob_url_b64:
        try:
            return base64.b64decode(blob_url_b64).decode("utf-8")
        except Exception as e:
            raise RuntimeError(f"Failed to decode BLOB_URL_B64: {e}")

    return blob_url

def _download_blob_url_to_temp(blob_url: str) -> str:
    """Download a blob from a direct URL (typically SAS URL)."""
    if not requests:
        raise RuntimeError("requests package not installed.")

    print("Downloading payload from Blob URL...")

    r = requests.get(blob_url, stream=True, timeout=60)
    r.raise_for_status()

    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".payload")
    with tmp as f:
        for chunk in r.iter_content(chunk_size=1024 * 1024):
            if chunk:
                f.write(chunk)

    print(f"Downloaded to temp file: {tmp.name}")
    return tmp.name

def _download_blob_identity_to_temp(
    account_url: str,
    container_name: str,
    blob_name: str,
) -> str:
    """Download a blob using Azure AD auth (managed identity in Azure)."""
    print(
        f"Downloading payload via managed identity from "
        f"{account_url}/{container_name}/{blob_name}..."
    )

    credential = DefaultAzureCredential()
    blob = BlobClient(
        account_url=account_url,
        container_name=container_name,
        blob_name=blob_name,
        credential=credential,
    )

    stream = blob.download_blob()

    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".payload")
    with tmp as f:
        for chunk in stream.chunks():
            if chunk:
                f.write(chunk)

    print(f"Downloaded to temp file: {tmp.name}")
    return tmp.name

def _open_payload(path: str):
    """Open payload as text. Supports:
      - gzip-compressed JSONL (magic bytes 1f 8b)
      - plain JSONL
    Does NOT rely on filename extension (important for temp downloads).
    """
    with open(path, "rb") as f:
        head = f.read(2)

    # gzip magic bytes
    if head == b"\x1f\x8b":
        return gzip.open(path, "rt", encoding="utf-8")

    return open(path, "rt", encoding="utf-8")

def _iter_jsonl(fp) -> Iterable[Dict[str, Any]]:
    """Yield JSON objects from JSONL file."""
    for line in fp:
        line = line.strip()
        if not line:
            continue
        yield json.loads(line)

def _to_embedding(e: Any) -> list[float]:
    """Ensure embedding is JSON-serializable list[float]."""
    if hasattr(e, "tolist"):
        e = e.tolist()
    return [float(x) for x in e]


# ---------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------

def main() -> int:
    chroma_host = os.environ.get("CHROMADB_HOST", "chromadb")
    chroma_port = int(os.environ.get("CHROMADB_PORT", "8000"))
    collection_name = os.environ.get("COLLECTION_NAME", "bookmarks")
    batch_size = int(os.environ.get("UPSERT_BATCH", "200"))

    payload_path = os.environ.get("PAYLOAD_PATH")
    blob_url = _decode_blob_url()

    account_url = os.environ.get("ACCOUNT_URL")
    blob_container = os.environ.get("BLOB_CONTAINER")
    blob_name = os.environ.get("BLOB_NAME")

    managed_identity_source = all([account_url, blob_container, blob_name])

    sources = [
        bool(payload_path),
        bool(blob_url),
        bool(managed_identity_source),
    ]
    if sum(sources) != 1:
        raise SystemExit(
            "Set exactly one of PAYLOAD_PATH, BLOB_URL/BLOB_URL_B64, "
            "or ACCOUNT_URL+BLOB_CONTAINER+BLOB_NAME."
        )

    temp_path: Optional[str] = None

    try:
        if blob_url:
            temp_path = _download_blob_url_to_temp(blob_url)
            payload_path = temp_path
        elif managed_identity_source:
            temp_path = _download_blob_identity_to_temp(
                account_url=account_url,
                container_name=blob_container,
                blob_name=blob_name,
            )
            payload_path = temp_path

        assert payload_path is not None
        
        # Connect to Chroma
        print(f"🔌 Connecting to Chroma at {chroma_host}:{chroma_port}...")
        client = chromadb.HttpClient(
            host=chroma_host,
            port=chroma_port,
            settings=Settings(anonymized_telemetry=False),
        )

        client.heartbeat()
        print("✅ Connected to Chroma.")

        # Get or create collection
        try:
            col = client.get_collection(collection_name)
            print(f"📌 Using existing collection: {collection_name}")
        except Exception:
            col = client.create_collection(collection_name)
            print(f"🆕 Created collection: {collection_name}")

        ids, docs, metas, embs = [], [], [], []
        total = 0

        def flush():
            if not ids:
                return
            col.upsert(
                ids=ids,
                documents=docs,
                metadatas=metas,
                embeddings=embs,
            )
            ids.clear()
            docs.clear()
            metas.clear()
            embs.clear()

        print("📦 Processing payload...")

        with _open_payload(payload_path) as fp:
            for obj in _iter_jsonl(fp):

                # Skip optional header schema record
                if "_schema" in obj:
                    continue

                ids.append(str(obj["id"]))
                docs.append(str(obj["document"]))
                metas.append(obj.get("metadata") or {})
                embs.append(_to_embedding(obj["embedding"]))

                total += 1
                if len(ids) >= batch_size:
                    flush()

        flush()

        print(f"✅ Upsert complete: {total} records.")
        try:
            print(f"📊 Collection count: {col.count()}")
        except Exception:
            print("⚠️ Could not fetch collection count.")

        return 0

    finally:
        # Clean temp file
        if temp_path:
            try:
                os.remove(temp_path)
            except Exception:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
