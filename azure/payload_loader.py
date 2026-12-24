# payload_loader.py

"""
Build an in-memory Chroma collection from the precomputed JSONL(.gz) payload.

Source (first match wins):
  PAYLOAD_PATH                                  local file (testing)
  ACCOUNT_URL + BLOB_CONTAINER + BLOB_NAME      private blob, read with managed identity

The blob is the permanent copy of the data. The collection is rebuilt on every
replica start, so no Chroma server or file share is needed.
"""

from __future__ import annotations

import gzip
import io
import json
import logging
import os

import chromadb
from chromadb.config import Settings

from vector_db import add_documents_to_collection, get_or_create_collection

logger = logging.getLogger(__name__)


def _read_payload_bytes() -> bytes:
    path = os.getenv("PAYLOAD_PATH", "").strip()
    if path:
        logger.info("Reading payload from file %s", path)
        with open(path, "rb") as f:
            return f.read()

    names = ("ACCOUNT_URL", "BLOB_CONTAINER", "BLOB_NAME")
    values = {n: os.getenv(n, "").strip() for n in names}
    missing = [n for n, v in values.items() if not v]
    if missing:
        raise RuntimeError(f"Set PAYLOAD_PATH, or set: {', '.join(missing)}")

    from azure.identity import DefaultAzureCredential
    from azure.storage.blob import BlobClient

    logger.info("Downloading payload blob %s/%s", values["BLOB_CONTAINER"], values["BLOB_NAME"])
    blob = BlobClient(
        account_url=values["ACCOUNT_URL"],
        container_name=values["BLOB_CONTAINER"],
        blob_name=values["BLOB_NAME"],
        credential=DefaultAzureCredential(),
    )
    return blob.download_blob().readall()


def _iter_batches(data: bytes, expected_model: str, size: int = 200):
    """Yield lists of records, decompressing line by line to limit memory use."""
    stream = io.BytesIO(data)
    if data[:2] == b"\x1f\x8b":  # gzip magic bytes
        stream = gzip.GzipFile(fileobj=stream)

    batch = []
    for line in io.TextIOWrapper(stream, encoding="utf-8"):
        if not line.strip():
            continue
        record = json.loads(line)
        if "_schema" in record:
            built_with = record.get("embedding_model") or ""
            if built_with.split("/")[-1] != expected_model.split("/")[-1]:
                raise RuntimeError(
                    f"Payload was embedded with '{built_with}', app uses '{expected_model}'."
                )
            continue
        batch.append(record)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


def load_collection(expected_model: str, name: str = "bookmarks"):
    data = _read_payload_bytes()

    client = chromadb.EphemeralClient(settings=Settings(anonymized_telemetry=False))
    collection = get_or_create_collection(client, name=name)

    total = 0
    for rows in _iter_batches(data, expected_model):
        add_documents_to_collection(
            collection,
            documents=[r["document"] for r in rows],
            embeddings=[r["embedding"] for r in rows],
            ids=[str(r["id"]) for r in rows],
            metadatas=[r["metadata"] for r in rows],
        )
        total += len(rows)

    if not total:
        raise RuntimeError("Payload contains no records.")
    logger.info("Loaded %d bookmarks into memory", total)
    return collection
