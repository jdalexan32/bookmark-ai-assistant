# app.py

"""
Bookmark AI Assistant
- Loads Chroma collection
- Normalizes user queries consistently with indexing pipeline
- Retrieves top-K matches and summarizes strictly from those bookmarks
- Optional client-side folder/path filtering (using normalized metadata)
- Persists last-5 path filters for quick re-use
"""

# ────────────────────────────────────────────────────────────────────────────────
# Ensure repo root is on sys.path so `core` imports work when running from desktop/
# ────────────────────────────────────────────────────────────────────────────────
import sys
from pathlib import Path

repo_root = Path(__file__).resolve().parents[1]
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

# ────────────────────────────────────────────────────────────────────────────────
# Standard library imports
# ────────────────────────────────────────────────────────────────────────────────
import os
import re
import json
import html
from typing import List, Dict, Any, Optional

import logging
from datetime import datetime

import streamlit as st

# ────────────────────────────────────────────────────────────────────────────────
# Load .env FIRST, then normalize sensitive file paths to absolute
# ────────────────────────────────────────────────────────────────────────────────
from dotenv import load_dotenv

dotenv_path = repo_root / ".env"
load_dotenv(dotenv_path=dotenv_path, override=True)

def _resolve_env_path(var_name: str) -> str:
    """Resolve an env var path relative to repo_root if it's not absolute; write back to os.environ."""
    p = (os.getenv(var_name) or "").strip()
    if not p:
        return ""
    P = Path(p)
    if not P.is_absolute():
        P = (repo_root / P).resolve()
    os.environ[var_name] = str(P)
    return str(P)

# Ensure these are absolute so auth never fails due to CWD differences
PASS_FILE_RESOLVED = _resolve_env_path("CHROMADB_PASS_FILE")
AUTH_FILE_RESOLVED = _resolve_env_path("CHROMADB_AUTH_FILE")

# ────────────────────────────────────────────────────────────────────────────────
# Third-party imports
# ────────────────────────────────────────────────────────────────────────────────

# OpenAI
from openai import OpenAI
from openai import OpenAIError, RateLimitError

# Retry handling
from tenacity import retry, wait_fixed, stop_after_attempt, retry_if_exception_type

# Local modules (import AFTER load_dotenv so env-dependent paths are correct)
from core.embedding_generator import load_model, generate_embeddings, DEFAULT_MODEL
from core.vector_db import (
    initialize_chroma_client,
    get_or_create_collection,
    load_credentials_from_env,
    search_collection,
    Credentials,
    AuthError,
)
from core.logging_setup import setup_logging
from core.path_settings import DATA_DIR    # ← centralized paths
from core.text_normalization import normalize_text

# ────────────────────────────────────────────────────────────────────────────────
# Must be the first Streamlit command
# ────────────────────────────────────────────────────────────────────────────────
st.set_page_config(page_title="Bookmark AI Assistant", page_icon="🔖")

# ────────────────────────────────────────────────────────────────
# Logging (banner-enabled, file-only)
# ────────────────────────────────────────────────────────────────
os.environ["LOG_BANNER"] = "1"       # ensure context banner is logged
os.environ["LOG_TO_CONSOLE"] = "0"   # only file, not Streamlit console
os.environ["LOG_BASENAME"] = "app"   # optional: consistent log name
ts = os.getenv("LOG_TIMESTAMP") or datetime.now().strftime("%Y%m%d_%H%M%S")

logger = setup_logging("app", timestamp=ts)
logger.info("Streamlit app logging initialized.")

# ────────────────────────────────────────────────────────────────────────────────
# Authentication (Azure Personal Accounts; claims: email, family_name, given_name)
# ────────────────────────────────────────────────────────────────────────────────
import hashlib

def _normalize_email(e: str) -> str:
    """Normalize email for stable ID generation."""
    return (e or "").strip().lower()

def _email_user_id(email: str, *, hashed: bool = True) -> str:
    """Use email as the stable id. Hash it by default to avoid leaking PII in paths."""
    email_n = _normalize_email(email)
    if not hashed:
        return email_n
    return hashlib.sha256(email_n.encode("utf-8")).hexdigest()

def _require_login() -> tuple[str, str, str]:
    """Returns (USER_ID, DISPLAY_NAME, EMAIL). USER_ID is derived from email."""
    if not getattr(st.user, "is_logged_in", False):
        st.header("🔐 Please log in to continue")
        st.button("Log in with Microsoft", type="primary", key="ms-login", on_click=st.login)
        st.stop()

    # Extract claims
    claims = st.user.to_dict()                          # robust across providers
    email  = _normalize_email(claims.get("email", ""))  # REQUIRED in your setup
    given  = (claims.get("given_name") or "").strip()
    family = (claims.get("family_name") or "").strip()

    if not email:
        st.error(
            "Login succeeded, but no email claim was returned. "
            "In Azure → App registration → Token configuration, add the 'email' optional claim, "
            "and ensure scopes include 'email'."
        )
        st.logout()
        st.stop()

    # Only listed addresses may use the app. A missing or empty list blocks everyone.
    allowed = {
        _normalize_email(e)
        for e in os.getenv("ALLOWED_EMAILS", "").split(",")
        if e.strip()
    }
    if email not in allowed:
        logger.warning("Blocked sign-in from an account not on the allowed list")
        st.error("This account is not authorized to use this app.")
        st.button("Log out", on_click=st.logout)
        st.stop()

    display_name = f"{given} {family}".strip() or email
    user_id = _email_user_id(email, hashed=True)  # set hashed=False if you prefer plain email
    
    # cache for later use (non-sensitive only)
    st.session_state["_user_id"] = user_id
    st.session_state["_display_name"] = display_name
    st.session_state["_email"] = email
    logger.info("User authenticated: id=%s, name='%s'", user_id, display_name)
    return user_id, display_name, email


# 1) If not logged in, show the login screen and stop execution here.
USER_ID, DISPLAY_NAME, EMAIL = _require_login()
# 2) Once we get here, the user is authenticated.
st.subheader(f"Welcome, {DISPLAY_NAME}!")
st.caption(f"Signed in with: {EMAIL}")

# Custom logout that also clears session state keys we use
def _logout():
    for k in list(st.session_state.keys()):
        if k.startswith(("usercache:", "_user_", "_auth_", "path_history")):
            del st.session_state[k]
    st.logout()

# 3) Continue with the rest of your app
st.button("Log out", key="logout-btn", on_click=_logout)


# Previous simple auth version (commented out for now)
# def login_screen():
#     st.header("🔐 Please log in to continue")
#     st.button("Log in with Microsoft", on_click=st.login)

# # 1) If not logged in, show the login screen and stop execution here.
# if not st.user.is_logged_in:
#     login_screen()
#     st.stop()  # ← everything below this line is skipped until the user logs in

# # 2) Once we get here, the user is authenticated.
# st.subheader(f"Welcome, {st.user.name}!")
# st.button("Log out", on_click=st.logout)

# # 3) Continue with the rest of your app

# ────────────────────────────────────────────────────────────────────────────────
# Paths & Persistence for Path History (helpers)
# ────────────────────────────────────────────────────────────────────────────────
HISTORY_FILE = DATA_DIR / "path_history.json"

def _ensure_data_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)

def load_path_history() -> List[str]:
    _ensure_data_dir()
    if HISTORY_FILE.exists():
        try:
            obj = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
            logger.debug("Loaded path history from %s", HISTORY_FILE)
            if isinstance(obj, list):
                # keep at most 5
                return [str(x) for x in obj][:5]
        except Exception:
            pass
    return []

def save_path_history(history: List[str]) -> None:
    _ensure_data_dir()
    HISTORY_FILE.write_text(
        json.dumps(history[:5], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    logger.debug("Saved path history to %s", HISTORY_FILE)

def add_history_entry(history: List[str], value: str) -> List[str]:
    v = (value or "").strip()
    if not v:
        return history
    # de-duplicate (case-insensitive), most-recent first
    new = [v] + [h for h in history if h.lower() != v.lower()]
    return new[:5]

# ────────────────────────────────────────────────────────────────────────────────
# Environment & Clients
# ────────────────────────────────────────────────────────────────────────────────
API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
if not API_KEY:
    st.error("OpenAI API key not set. Please set OPENAI_API_KEY.")
    st.stop()

@st.cache_resource(show_spinner=False)
def get_openai_client() -> OpenAI:
    # You can also just `return OpenAI()` if you prefer relying on env
    return OpenAI(api_key=API_KEY, max_retries=0)

# ────────────────────────────────────────────────────────────────────────────────
# Vector DB & Embeddings (cached)
# ────────────────────────────────────────────────────────────────────────────────
# Authentiction is required; credentials are passed in from session state.
@st.cache_data(show_spinner="Authenticating database access...")
def _authenticate_db_user(user_id: str):
    """
    This function's only job is to authenticate the user for DB access.
    It's cached per user_id. It doesn't return anything, but will raise
    AuthError on failure, stopping execution.
    """
    creds = load_credentials_from_env()
    if not creds:
        raise AuthError("ChromaDB credentials not found in environment variables (e.g., CHROMADB_USER, CHROMADB_PASS_FILE).")
    
    # This will raise AuthError if creds are invalid
    client = initialize_chroma_client(creds=creds)
    
@st.cache_resource(show_spinner="Connecting to database...")
def get_db_collection():
    """Initializes the DB client and gets the collection. Cached globally."""
    client = initialize_chroma_client(creds=load_credentials_from_env())
    collection = get_or_create_collection(client, name="bookmarks")
    return collection

# Previous version without auth:
# @st.cache_resource(show_spinner=False)
# def _init_vector_db():
#     client = initialize_chroma_client()
#     collection = get_or_create_collection(client, name="bookmarks")
#     return client, collection

@st.cache_resource(show_spinner=False)
def _load_embedding_model():
    return load_model()

@st.cache_data(show_spinner=False)
def _embed_queries_cached(_model, texts: List[str]):
    """
    Cache embeddings for repeated queries.
    The leading underscore in `_model` tells Streamlit NOT to hash this argument.
    """
    return generate_embeddings(_model, texts)

# ────────────────────────────────────────────────────────────────────────────────
# Client-side Filter
# ────────────────────────────────────────────────────────────────────────────────
def filter_results_by_path(
    results: Dict[str, Any],
    selected: Optional[str],
    mode: str = "contains",
) -> Dict[str, Any]:
    """
    Client-side filter by normalized folder/path.
    mode: "contains" or "exact"
    """
    if not selected:
        return results

    want = normalize_text(selected)
    new_results: Dict[str, Any] = {k: [] for k, v in results.items() if isinstance(v, list)}

    docs_batches = results.get("documents", [])
    metas_batches = results.get("metadatas", [])
    ids_batches = results.get("ids", [])
    dists_batches = results.get("distances", [[]] * len(docs_batches)) if "distances" in results else [[]] * len(docs_batches)

    for docs_i, metas_i, ids_i, dists_i in zip(docs_batches, metas_batches, ids_batches, dists_batches):
        keep_docs, keep_metas, keep_ids, keep_dists = [], [], [], []
        for d, m, _id, dist in zip(docs_i, metas_i, ids_i, dists_i):
            p = normalize_text(m.get("path") or m.get("folder") or m.get("source_path") or "")
            ok = (want in p) if mode == "contains" else (p == want)
            if ok:
                keep_docs.append(d)
                keep_metas.append(m)
                keep_ids.append(_id)
                keep_dists.append(dist)
        new_results.setdefault("documents", []).append(keep_docs)
        new_results.setdefault("metadatas", []).append(keep_metas)
        new_results.setdefault("ids", []).append(keep_ids)
        if "distances" in results:
            new_results.setdefault("distances", []).append(keep_dists)

    for k, v in results.items():
        if k not in new_results:
            new_results[k] = v

    return new_results

def run_search_and_filter(
    collection,
    query_embeddings,
    k: int,
    selected: Optional[str],
    mode: str = "contains",
) -> Dict[str, Any]:
    """
    Search Chroma, optionally adding a server-side equality filter for exact path,
    then apply client-side path filtering to be safe and version-agnostic.
    """
    where = None
    if mode == "exact" and selected:
        where = {"path_norm": {"$eq": normalize_text(selected)}}

    base = search_collection(
        collection=collection,
        query_embeddings=query_embeddings,
        n_results=k,
        where=where,  # only used for exact
        include=["metadatas", "documents", "distances"],
    )
    return filter_results_by_path(base, selected, mode=mode)

# ────────────────────────────────────────────────────────────────────────────────
# OpenAI Summarization (optional; summarizing top results)
# ────────────────────────────────────────────────────────────────────────────────
DEFAULT_CHAT_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o")

DEFAULT_SYS_PROMPT = (
    "You are a Bookmark Assistant. Your job is to analyze the user's query, "
    "review the retrieved bookmarks, and provide a concise, actionable answer.\n"
    "- Answer strictly from the provided bookmarks.\n"
    "- When useful, cite the bookmark titles and include the URLs.\n"
    "- If results are mixed, compare/cluster them briefly.\n"
    "- If nothing is relevant, say so clearly and suggest a better query."
)

@retry(
    wait=wait_fixed(2),
    stop=stop_after_attempt(3),
    retry=(retry_if_exception_type(RateLimitError) | retry_if_exception_type(OpenAIError)),
    reraise=True,
)
def summarize_with_openai(
    client: OpenAI,
    query: str,
    hits: List[Dict[str, Any]],
    model: str = DEFAULT_CHAT_MODEL,
    temperature: float = 0.2,
    max_tokens: int = 600,
) -> str:
    lines = []
    for i, h in enumerate(hits, 1):
        meta = h.get("metadata") or {}
        title = meta.get("title") or meta.get("name") or ""
        url = meta.get("url") or meta.get("link") or ""
        path = meta.get("path") or meta.get("folder") or ""
        header = f"[{i}] {title or url or path}"
        text = (h.get("text") or "").strip()
        snippet = text[:1500]
        lines.append(f"{header}\nURL: {url}\nPATH: {path}\nCONTENT:\n{snippet}\n")

    context = "\n\n".join(lines) if lines else "No documents."

    messages = [
        {"role": "system", "content": DEFAULT_SYS_PROMPT},
        {
            "role": "user",
            "content": f"Question: {query}\n\nUse only the following bookmark content to answer:\n\n{context}",
        },
    ]

    resp = client.chat.completions.create(
        model=model,
        temperature=temperature,
        max_tokens=max_tokens,
        messages=messages,
    )
    return resp.choices[0].message.content.strip()

# ────────────────────────────────────────────────────────────────────────────────
# UI: Sidebar Controls (Path Filter with Last-5 History)
# ────────────────────────────────────────────────────────────────────────────────
with st.sidebar:
    st.subheader("Filters & Settings")

    top_k = st.slider("Top-K results", min_value=3, max_value=20, value=10, step=1)

    if "path_history" not in st.session_state:
        st.session_state.path_history = load_path_history()
    
    TYPE_NEW = "➕ Type a new path…"
    options = [""] + st.session_state.path_history + [TYPE_NEW]  # keep history + add-new
    
    selected_filter = st.selectbox(
        "Filter by folder/path (server-side):",
        options=options,
        index=0 if options else 0,
        help="Pick a recent path or choose '➕ Type a new path…' to add one."
    )

    # ========== Add-new dialog ==========
    @st.dialog("Add a new folder/path")
    def _add_new_path_dialog():
        new_val = st.text_input("New folder/path", key="__new_path_input", placeholder=f"e.g., Cybersecurity (will be prefixed with Other Bookmarks/)", help="The path will be automatically prefixed with 'Other Bookmarks/'.")
        c1, c2 = st.columns([1,1])
        with c1:
            if st.button("Add"):
                nv = (new_val or "").strip().strip("/")
                if nv:
                    # Always prefix with the root bookmark folder name
                    prefixed_nv = f"Other Bookmarks/{nv}"

                    # Remember the new selection for the next run
                    st.session_state["_force_selected_filter"] = prefixed_nv
                    st.session_state.path_history = add_history_entry(st.session_state.path_history, prefixed_nv)
                    save_path_history(st.session_state.path_history)
                    
                    st.rerun()  # Rerun to apply the new selection and close dialog
                else:
                    st.info("Please enter a non-empty path.")
        with c2:
            if st.button("Cancel"):
                st.rerun()  # Rerun to close the dialog

    # If user chose the sentinel, open the dialog
    if selected_filter == TYPE_NEW:
        _add_new_path_dialog()

    # Force-select the newly added value (set in dialog)
    if st.session_state.get("_force_selected_filter"):
        forced = st.session_state.pop("_force_selected_filter")
        if forced in st.session_state.path_history:
            selected_filter = forced  # becomes active immediately

    # Ensure that an empty selection from the dropdown is treated as no filter
    if not selected_filter:
        selected_filter = None

    # This button is now the single source for clearing history
    if st.button("Clear Path History"):
        # Clear both the session state and the persisted file
        st.session_state.path_history = []
        save_path_history([])
        selected_filter = "" # Clear active selection
        # Clear the active filter selection by forcing a rerun
        st.rerun()


    match_mode = st.radio(
        "Path match mode",
        ["contains", "exact"],
        horizontal=True,
        index=0,
        help="Contains = substring match. Exact = match the whole normalized path.",
    )

    # Define and trigger the "About" dialog from the sidebar
    @st.dialog("About Filtering")
    def _about_filter_dialog():
        st.markdown(
            """
            **Folder/path filtering** runs *after* the semantic vector search.
            - **`contains`**: Returns any bookmark whose normalized folder path **contains** the text you chose.
            - **`exact`**: Returns only bookmarks whose normalized folder path **exactly matches** what you chose.
            When you pick this mode, we also send a server-side equality filter `where={"path_norm": {"$eq": "…"}}`
            and then double-check client-side for safety.
            
            **Tips**
            - Paths are normalized (case/spacing/punctuation) to match what we indexed.
            - “➕ Type a new path…” saves that path into your recent list.
            - We prefix user-entered paths with **Other Bookmarks/** to mirror Chrome layout.
            - If you get no hits with `exact`, try `contains` first.
            """
        )

    if st.button("About folder/path filtering"):
        _about_filter_dialog()

    st.divider()

    do_summarize = st.checkbox("Summarize with AI", value=True, help="If checked, an AI will summarize the search results.")
    
    model_options = ["gpt-4o", "gpt-4o-mini"]
    if DEFAULT_CHAT_MODEL not in model_options:
        model_options.insert(0, DEFAULT_CHAT_MODEL)

    # LLM controls
    chat_model = st.selectbox(
        "OpenAI LLM model",
        options=model_options,
        index=model_options.index(DEFAULT_CHAT_MODEL),
    )

    temperature = st.slider("LLM temperature", min_value=0.0, max_value=1.0, value=0.2, step=0.05)

# ────────────────────────────────────────────────────────────────────────────────
# Main UI
# ────────────────────────────────────────────────────────────────────────────────
st.title("🔖 Bookmark AI Assistant")
st.write("Search your bookmarks. I’ll summarize **only** from what’s retrieved.")

# ------- Debugging --------------------------------------------------------------
# # Non-secret diagnostics to confirm resolved auth paths
# if AUTH_FILE_RESOLVED:
#     st.caption(f"Auth file: {AUTH_FILE_RESOLVED} (exists: {Path(AUTH_FILE_RESOLVED).exists()})")
# if PASS_FILE_RESOLVED:
#     st.caption(f"Password file: {PASS_FILE_RESOLVED} (exists: {Path(PASS_FILE_RESOLVED).exists()})")
# --------------------------------------------------------------------------------

# show the active embedding model
active_model = os.getenv("EMBEDDING_MODEL", DEFAULT_MODEL)
st.caption(f"Embedding model: {active_model}")

if selected_filter:
    st.caption(f"Filtering on: `{selected_filter}`  ·  mode: **{match_mode}**")

query_text = st.text_input(
    "Query your Bookmarks:",
    placeholder="e.g., Find information about how to secure an enterprise Gen AI RAG solution."
)

# ────────────────────────────────────────────────────────────────────────────────
# Input / Validation
# ────────────────────────────────────────────────────────────────────────────────
def validate_query(q: str) -> bool:
    # Allow a reasonable set of characters; keep it simple.
    # The `^` anchors to the start of the string, and `$` anchors to the end.
    # This ensures the *entire* string must consist only of the allowed characters.
    # Without the trailing `$`, it would only check if the string *starts* with a valid character.
    pattern = r"^[a-zA-Z0-9\s.,:;()/?&@#%+\-_'\"!]+$"
    return bool(re.match(pattern, q))

if query_text:
    # Guardrails
    if len(query_text) > 200:
        st.error("Query is too long. Please shorten it.")
        st.stop()

    if not validate_query(query_text):
        st.error("Invalid input! Please remove unsupported characters.")
        st.stop()

    # Normalize raw query for embeddings (consistent with indexing)
    normalized_query = normalize_text(query_text)

    logger.info(
        "Executing search for user '%s': query='%s', k=%d, filter='%s', mode='%s'",
        DISPLAY_NAME,
        normalized_query,
        top_k,
        selected_filter or "None",
        match_mode)
# ────────────────────────────────────────────────────────────────────────────────
# Backend execution
# ────────────────────────────────────────────────────────────────────────────────
def _safe_html(s: str) -> str:
    return html.escape(s or "")

def _extract_hits(results: Dict[str, Any], limit: int) -> List[Dict[str, Any]]:
    hits: List[Dict[str, Any]] = []
    docs_batches = results.get("documents") or []
    metas_batches = results.get("metadatas") or []
    ids_batches = results.get("ids") or []
    dists_batches = results.get("distances") or [[]] * len(docs_batches)

    if not docs_batches:
        return hits

    docs = docs_batches[0]
    metas = metas_batches[0] if metas_batches else [{}] * len(docs)
    ids = ids_batches[0] if ids_batches else [""] * len(docs)
    dists = dists_batches[0] if dists_batches else [None] * len(docs)

    for d, m, _id, dist in zip(docs, metas, ids, dists):
        hits.append({"text": d, "metadata": m or {}, "id": _id, "distance": dist})
        if len(hits) >= limit:
            break
    return hits

if 'normalized_query' in locals() and normalized_query:
    try:
        # Use the authed client/collection
        with st.spinner("Loading model..."):
            _authenticate_db_user(USER_ID)       # Step 1: Auth check, cached per user.
            collection = get_db_collection()     # Step 2: Get resource, cached globally.
            embed_model = _load_embedding_model()
        embeddings = _embed_queries_cached(embed_model, [normalized_query])

        # Previous version without auth:
        # with st.spinner("Loading collection and model…"):
        #     client, collection = _init_vector_db()
        #     embed_model = _load_embedding_model()
        # embeddings = _embed_queries_cached(embed_model, [normalized_query])

        with st.spinner("Searching bookmarks…"):
            # The get_db_collection() call above has already handled authentication.
            # If it failed, it would have raised an exception which is caught below.
            results = run_search_and_filter(
                collection=collection,
                query_embeddings=embeddings,
                k=top_k,
                selected=selected_filter,
                mode=match_mode,
            )

        hits = _extract_hits(results, limit=top_k)
        logger.info("Retrieved %d hits from vector DB search.", len(hits))

        if not hits:
            st.info("No matches in this folder/path. Try clearing the filter or selecting a different path.")
        else:
            # Summarize first, if enabled
            if do_summarize:
                client_ = get_openai_client()
                if not client_:
                    st.warning("OPENAI_API_KEY not set. Skipping summarization.")
                else:
                    with st.spinner("Summarizing with OpenAI…"):
                        try:
                            hits_for_summary = hits[: min(len(hits), 8)]
                            logger.info("Requesting OpenAI summary: model=%s, hits=%d", chat_model, len(hits_for_summary))
                            answer = summarize_with_openai(
                                client=client_,
                                query=normalized_query,
                                hits=hits_for_summary, # Summarize top 8
                                model=chat_model,
                                temperature=temperature,
                            )
                            st.subheader("Answer (from your bookmarks)")
                            st.write(answer)
                        except RateLimitError:
                            st.error("OpenAI rate limit reached. Try again in a moment.")
                        except OpenAIError as e:
                            st.error(f"OpenAI error: {e}")
                        except Exception as e:
                            st.error(f"Unexpected error during summarization: {e}")

            st.subheader("Relevant Bookmarks")
            for i, h in enumerate(hits, 1):
                meta = h["metadata"] or {}
                title = meta.get("title") or meta.get("name") or "No Title"
                url = meta.get("url") or meta.get("link")
                path = meta.get("path") or meta.get("folder")
                dist = h.get("distance")
                text_content = h.get("text", "").strip()
                
                with st.expander(f"**{i}. {title}**", expanded=(i <= 3)):
                    if url:
                        st.markdown(f"**URL:** <a href='{_safe_html(url)}' target='_blank'>{_safe_html(url)}</a>", unsafe_allow_html=True)
                    if path:
                        st.markdown(f"**Path:** `{_safe_html(path)}`")
                    if dist is not None:
                        st.caption(f"Distance: {dist:.4f}")

    except AuthError as e:
        st.error(f"Authentication Error: {e}")
        st.stop()
    except Exception as e:
        st.error(f"An unexpected error occurred: {e}")
        st.stop()
