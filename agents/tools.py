# agents/tools.py

"""
Claude Agent SDK tool wrappers around the existing RAG app.

- search_bookmarks(): semantic search over the Chroma bookmarks collection,
  reusing core.vector_db / core.embedding_generator exactly as desktop/app.py does.
- check_link_alive(): thin HTTP HEAD (falling back to GET) liveness check.
- fetch_page_summary(): thin GET + title/text extraction for a quick preview.

These are registered with create_sdk_mcp_server() elsewhere (agents/bookmark_agent.py);
this module only defines the tools themselves.
"""

import asyncio
import logging
from typing import Annotated, Any, Dict, List, NotRequired, TypedDict

# Deliberately no `from __future__ import annotations` here: TypedDict's
# __required_keys__/__optional_keys__ (which the SDK reads to build tool JSON schemas)
# can't detect NotRequired[...] on postponed (string) annotations, and everything ends
# up marked required.

import requests
from bs4 import BeautifulSoup
from claude_agent_sdk import ToolAnnotations, tool

from core.bootstrap import ensure_repo_root_on_path

ensure_repo_root_on_path(levels_up=1, marker=".git")  # repo root is one level above agents/

from core.embedding_generator import generate_embeddings, load_model
from core.text_normalization import normalize_doc_fields, normalize_text
from core.vector_db import (
    AuthError,
    add_documents_to_collection,
    get_or_create_collection,
    initialize_chroma_client,
    search_collection,
)

from . import bookmark_store
from .credentials import load_agent_credentials

logger = logging.getLogger(__name__)

_HTTP_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; BookmarkAssistant/1.0)"}

# Serializes the write tools (add/move/tag_bookmark) so two concurrent tool calls can't
# read-modify-write the staged bookmarks file out from under each other.
_WRITE_LOCK = asyncio.Lock()

# ────────────────────────────────────────────────────────────────────────────────
# Lazy singletons so every tool call doesn't reconnect to Chroma / reload the model
# ────────────────────────────────────────────────────────────────────────────────
_collection = None
_model = None


def _get_collection():
    global _collection
    if _collection is None:
        # The agent authenticates as its own identity (agents/credentials.py),
        # not the human user's CHROMADB_USER -- see that module for what this
        # does and doesn't buy in terms of least privilege.
        client = initialize_chroma_client(creds=load_agent_credentials())
        _collection = get_or_create_collection(client, name="bookmarks")
    return _collection


def _get_model():
    global _model
    if _model is None:
        _model = load_model()
    return _model


def _fetch_metadata(collection, doc_id: str) -> Dict[str, Any]:
    """Best-effort fetch of a bookmark's existing Chroma metadata, so writes that only
    touch one field (e.g. tags) don't clobber the rest (e.g. title/url/source)."""
    res = collection.get(ids=[doc_id], include=["metadatas"])
    metas = res.get("metadatas") or []
    return dict(metas[0]) if metas and metas[0] else {}


def _error(message: str) -> Dict[str, Any]:
    return {"content": [{"type": "text", "text": f"Error: {message}"}], "is_error": True}


# ────────────────────────────────────────────────────────────────────────────────
# search_bookmarks
# ────────────────────────────────────────────────────────────────────────────────
class SearchBookmarksInput(TypedDict):
    query: Annotated[str, "Natural-language search text, e.g. 'articles about react state management'"]
    n_results: NotRequired[Annotated[int, "Max number of bookmarks to return (default 5)"]]
    path_filter: NotRequired[
        Annotated[str, "Optional bookmark folder/path substring to restrict results to, e.g. 'Work/Docs'"]
    ]


@tool(
    "search_bookmarks",
    "Semantic search over the user's saved Chrome bookmarks. Embeds the query and returns "
    "the most relevant bookmarks by meaning, not just keyword overlap. Use this whenever the "
    "user asks to find, recall, or get recommendations for a saved link on some topic.",
    SearchBookmarksInput,
    annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
)
async def search_bookmarks(args: Dict[str, Any]) -> Dict[str, Any]:
    query = (args.get("query") or "").strip()
    if not query:
        return _error("'query' is required.")

    n_results = int(args.get("n_results") or 5)
    path_filter = (args.get("path_filter") or "").strip() or None

    try:
        collection = _get_collection()
        # Normalize the query the same way indexed documents are normalized (see
        # desktop/app.py) so query and document text stay on the same footing.
        [embedding] = generate_embeddings(_get_model(), [normalize_text(query)])

        where = {"path_norm": {"$eq": normalize_text(path_filter)}} if path_filter else None

        results = search_collection(
            collection=collection,
            query_embeddings=[embedding],
            n_results=n_results,
            where=where,
            include=["documents", "metadatas", "distances"],
        )
    except AuthError as e:
        return _error(f"Chroma authentication failed: {e}")
    except Exception as e:
        logger.exception("search_bookmarks failed")
        return _error(f"search failed: {e}")

    metas = (results.get("metadatas") or [[]])[0]
    dists = (results.get("distances") or [[]])[0]

    if not metas:
        return {"content": [{"type": "text", "text": f"No bookmarks found for query: {query!r}"}]}

    lines = []
    for meta, dist in zip(metas, dists):
        title = meta.get("title") or "(untitled)"
        url = meta.get("url") or ""
        path = meta.get("path") or ""
        lines.append(f"- {title}\n  URL: {url}\n  Folder: {path}\n  Distance: {dist:.4f}")

    return {"content": [{"type": "text", "text": "\n".join(lines)}]}


# ────────────────────────────────────────────────────────────────────────────────
# check_link_alive
# ────────────────────────────────────────────────────────────────────────────────
class CheckLinkAliveInput(TypedDict):
    url: Annotated[str, "The URL to check, e.g. 'https://example.com/article'"]


@tool(
    "check_link_alive",
    "Check whether a bookmarked URL is still reachable via a lightweight HTTP HEAD request "
    "(falling back to GET if the server rejects HEAD). Use this to flag dead or broken "
    "bookmarks before recommending them to the user.",
    CheckLinkAliveInput,
    annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
)
async def check_link_alive(args: Dict[str, Any]) -> Dict[str, Any]:
    url = (args.get("url") or "").strip()
    if not url:
        return _error("'url' is required.")

    try:
        resp = requests.head(url, headers=_HTTP_HEADERS, timeout=8, allow_redirects=True)
        if resp.status_code >= 400:
            # Some servers don't support HEAD (405) or block it outright; retry with GET.
            resp = requests.get(url, headers=_HTTP_HEADERS, timeout=8, allow_redirects=True, stream=True)
    except requests.RequestException as e:
        return {
            "content": [
                {"type": "text", "text": f"{url} -> UNREACHABLE ({e.__class__.__name__}: {e})"}
            ]
        }

    alive = resp.status_code < 400
    text = f"{url} -> {'ALIVE' if alive else 'DEAD'} (HTTP {resp.status_code})"
    if resp.url != url:
        text += f", redirected to {resp.url}"

    return {"content": [{"type": "text", "text": text}]}


# ────────────────────────────────────────────────────────────────────────────────
# fetch_page_summary
# ────────────────────────────────────────────────────────────────────────────────
class FetchPageSummaryInput(TypedDict):
    url: Annotated[str, "The URL to fetch and summarize, e.g. 'https://example.com/article'"]
    max_chars: NotRequired[Annotated[int, "Max characters of extracted body text to return (default 1000)"]]


@tool(
    "fetch_page_summary",
    "Fetch a bookmarked URL and extract its page title plus a short excerpt of visible body "
    "text. Use this to preview what a bookmark actually contains, especially when its saved "
    "title looks vague, generic, or possibly outdated.",
    FetchPageSummaryInput,
    annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
)
async def fetch_page_summary(args: Dict[str, Any]) -> Dict[str, Any]:
    url = (args.get("url") or "").strip()
    if not url:
        return _error("'url' is required.")

    max_chars = int(args.get("max_chars") or 1000)

    try:
        resp = requests.get(url, headers=_HTTP_HEADERS, timeout=10, allow_redirects=True)
        resp.raise_for_status()
    except requests.RequestException as e:
        return _error(f"could not fetch {url}: {e}")

    soup = BeautifulSoup(resp.text, "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else "(no title)"

    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    body_text = " ".join(soup.get_text(separator=" ").split())
    excerpt = body_text[:max_chars] + ("…" if len(body_text) > max_chars else "")

    return {
        "content": [
            {"type": "text", "text": f"Title: {title}\nURL: {resp.url}\n\n{excerpt}"}
        ]
    }


# ────────────────────────────────────────────────────────────────────────────────
# Write tools -- these mutate the staged bookmarks file (agents/bookmark_store.py) and
# the Chroma collection. Unlike the read tools above, they carry destructive/non-read-only
# ToolAnnotations hints so a canUseTool permission callback can gate them behind approval.
# ────────────────────────────────────────────────────────────────────────────────


def _build_metadata(existing: Dict[str, Any], title: str, url: str, path: str) -> tuple[Dict[str, Any], str]:
    """Merge title/url/path (+ derived normalized fields) into existing Chroma metadata,
    returning (metadata, document) where `document` is what gets (re-)embedded."""
    document, norm_title, norm_url, norm_path = normalize_doc_fields(title, url, path)
    meta = {
        **existing,
        "title": title,
        "url": url,
        "path": path,
        "title_norm": norm_title,
        "url_norm": norm_url,
        "path_norm": norm_path,
    }
    return meta, document


# ─── add_bookmark ────────────────────────────────────────────────────────────────
class AddBookmarkInput(TypedDict):
    title: Annotated[str, "Bookmark title/name to display"]
    url: Annotated[str, "The bookmark URL, e.g. 'https://example.com/article'"]
    folder_path: NotRequired[
        Annotated[
            str,
            "Destination folder path, e.g. 'Bookmarks bar/Work/Docs'. "
            "Defaults to the 'Other bookmarks' root when omitted.",
        ]
    ]


@tool(
    "add_bookmark",
    "Add a new bookmark to the staged bookmarks file and index it into the Chroma search "
    "collection immediately. Use this when the user asks to save, bookmark, or add a link. "
    "This mutates the user's bookmarks -- confirm the title, URL, and destination folder "
    "with the user before calling it.",
    AddBookmarkInput,
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True),
)
async def add_bookmark(args: Dict[str, Any]) -> Dict[str, Any]:
    title = (args.get("title") or "").strip()
    url = (args.get("url") or "").strip()
    folder_path = (args.get("folder_path") or "").strip()

    if not title or not url:
        return _error("'title' and 'url' are required.")

    async with _WRITE_LOCK:
        try:
            data = bookmark_store.load()
        except bookmark_store.BookmarkStoreError as e:
            return _error(str(e))

        try:
            children, canonical_path = bookmark_store.resolve_folder(data, folder_path)
        except bookmark_store.BookmarkStoreError as e:
            return _error(str(e))

        if any(c.get("type") == "url" and c.get("url") == url for c in children):
            return {
                "content": [
                    {"type": "text", "text": f"'{url}' is already bookmarked in '{canonical_path}'; skipped."}
                ]
            }

        new_id = bookmark_store.next_id(data)
        node = {
            "date_added": bookmark_store.chrome_time_now(),
            "id": new_id,
            "name": title,
            "type": "url",
            "url": url,
        }

        try:
            meta, document = _build_metadata({"source": "agent_added"}, title, url, canonical_path)
            [embedding] = generate_embeddings(_get_model(), [document])
            add_documents_to_collection(
                _get_collection(),
                documents=[document],
                embeddings=[embedding],
                ids=[new_id],
                metadatas=[meta],
            )
        except Exception as e:
            logger.exception("add_bookmark: Chroma indexing failed for '%s'", url)
            return _error(f"failed to index bookmark in Chroma: {e}")

        children.append(node)
        try:
            bookmark_store.save(data)
        except Exception as e:
            logger.exception("add_bookmark: failed writing staged file after Chroma indexing")
            return _error(f"indexed in Chroma but failed to save staged bookmarks file: {e}")

    return {
        "content": [
            {"type": "text", "text": f"Added '{title}' ({url}) to '{canonical_path}' [id={new_id}]."}
        ]
    }


# ─── move_bookmark ───────────────────────────────────────────────────────────────
class MoveBookmarkInput(TypedDict):
    folder_path: Annotated[str, "New destination folder path, e.g. 'Bookmarks bar/Archive'"]
    bookmark_id: NotRequired[Annotated[str, "The bookmark's id, if known (preferred over url)"]]
    url: NotRequired[Annotated[str, "The bookmark's current URL, used to find it if bookmark_id is not known"]]


@tool(
    "move_bookmark",
    "Move an existing bookmark into a different folder in the staged bookmarks file, and "
    "re-index it in Chroma under the new path. Identify the bookmark with 'bookmark_id' or "
    "'url'. This mutates the user's bookmarks -- confirm the target bookmark and destination "
    "folder with the user before calling it.",
    MoveBookmarkInput,
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True),
)
async def move_bookmark(args: Dict[str, Any]) -> Dict[str, Any]:
    bookmark_id = (args.get("bookmark_id") or "").strip() or None
    url = (args.get("url") or "").strip() or None
    folder_path = (args.get("folder_path") or "").strip()

    if not bookmark_id and not url:
        return _error("provide 'bookmark_id' or 'url' to identify the bookmark.")
    if not folder_path:
        return _error("'folder_path' is required.")

    async with _WRITE_LOCK:
        try:
            data = bookmark_store.load()
        except bookmark_store.BookmarkStoreError as e:
            return _error(str(e))

        found = bookmark_store.find_url_node(data, bookmark_id=bookmark_id, url=url)
        if not found:
            return _error(f"no bookmark found for {'id=' + bookmark_id if bookmark_id else 'url=' + url}.")
        node, old_children, old_path = found

        try:
            new_children, canonical_path = bookmark_store.resolve_folder(data, folder_path)
        except bookmark_store.BookmarkStoreError as e:
            return _error(str(e))

        if canonical_path == old_path:
            return {
                "content": [{"type": "text", "text": f"'{node.get('name')}' is already in '{canonical_path}'."}]
            }

        title = node.get("name", "")
        node_url = node.get("url", "")
        node_id = str(node.get("id"))

        try:
            collection = _get_collection()
            existing_meta = _fetch_metadata(collection, node_id)
            meta, document = _build_metadata(existing_meta, title, node_url, canonical_path)
            [embedding] = generate_embeddings(_get_model(), [document])
            add_documents_to_collection(
                collection,
                documents=[document],
                embeddings=[embedding],
                ids=[node_id],
                metadatas=[meta],
            )
        except Exception as e:
            logger.exception("move_bookmark: Chroma re-index failed for id=%s", node_id)
            return _error(f"failed to re-index bookmark in Chroma: {e}")

        old_children.remove(node)
        new_children.append(node)
        try:
            bookmark_store.save(data)
        except Exception as e:
            logger.exception("move_bookmark: failed writing staged file after Chroma re-index")
            return _error(f"re-indexed in Chroma but failed to save staged bookmarks file: {e}")

    return {
        "content": [
            {"type": "text", "text": f"Moved '{title}' from '{old_path}' to '{canonical_path}'."}
        ]
    }


# ─── tag_bookmark ────────────────────────────────────────────────────────────────
class TagBookmarkInput(TypedDict):
    tags: Annotated[List[str], "Tags to apply, e.g. ['work', 'reference']"]
    mode: NotRequired[Annotated[str, "'add' (default) to merge with existing tags, or 'replace' to overwrite them"]]
    bookmark_id: NotRequired[Annotated[str, "The bookmark's id, if known (preferred over url)"]]
    url: NotRequired[Annotated[str, "The bookmark's URL, used to find it if bookmark_id is not known"]]


@tool(
    "tag_bookmark",
    "Add or replace tags on an existing bookmark, stored in both the staged bookmarks file "
    "and as searchable metadata in Chroma. Identify the bookmark with 'bookmark_id' or "
    "'url'. This mutates the user's bookmarks -- confirm the target bookmark and tags with "
    "the user before calling it.",
    TagBookmarkInput,
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True),
)
async def tag_bookmark(args: Dict[str, Any]) -> Dict[str, Any]:
    bookmark_id = (args.get("bookmark_id") or "").strip() or None
    url = (args.get("url") or "").strip() or None
    tags = [str(t).strip() for t in (args.get("tags") or []) if str(t).strip()]
    mode = (args.get("mode") or "add").strip().lower()

    if not bookmark_id and not url:
        return _error("provide 'bookmark_id' or 'url' to identify the bookmark.")
    if not tags:
        return _error("'tags' must contain at least one non-empty tag.")
    if mode not in ("add", "replace"):
        return _error("'mode' must be 'add' or 'replace'.")

    async with _WRITE_LOCK:
        try:
            data = bookmark_store.load()
        except bookmark_store.BookmarkStoreError as e:
            return _error(str(e))

        found = bookmark_store.find_url_node(data, bookmark_id=bookmark_id, url=url)
        if not found:
            return _error(f"no bookmark found for {'id=' + bookmark_id if bookmark_id else 'url=' + url}.")
        node, _parent_children, _path = found
        node_id = str(node.get("id"))

        try:
            collection = _get_collection()
            existing_meta = _fetch_metadata(collection, node_id)
            existing_tags = [t.strip() for t in (existing_meta.get("tags") or "").split(",") if t.strip()]
            new_tags = sorted(set(tags)) if mode == "replace" else sorted(set(existing_tags) | set(tags))

            meta = dict(existing_meta)
            meta["tags"] = ", ".join(new_tags)
            meta["tags_norm"] = ", ".join(sorted({normalize_text(t) for t in new_tags}))
            collection.update(ids=[node_id], metadatas=[meta])
        except Exception as e:
            logger.exception("tag_bookmark: Chroma metadata update failed for id=%s", node_id)
            return _error(f"failed to update tags in Chroma: {e}")

        node["tags"] = new_tags
        try:
            bookmark_store.save(data)
        except Exception as e:
            logger.exception("tag_bookmark: failed writing staged file after Chroma update")
            return _error(f"tags updated in Chroma but failed to save staged bookmarks file: {e}")

    return {
        "content": [
            {"type": "text", "text": f"Tags for '{node.get('name')}': {', '.join(new_tags)}"}
        ]
    }
