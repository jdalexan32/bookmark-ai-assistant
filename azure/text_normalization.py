# text_normalization.py

import re
import unicodedata
from urllib.parse import urlparse, parse_qsl, urlunparse, urlencode

_ZW_CHARS = "".join([
    "\u200B",  # zero width space
    "\u200C",  # zero width non-joiner
    "\u200D",  # zero width joiner
    "\u2060",  # word joiner
])

_CTRL_RE = re.compile(r"[\u0000-\u001F\u007F]")
_WS_RE = re.compile(r"\s+")
_MULTIDASH_RE = re.compile(r"[‐-‒–—―]+")  # normalize various dashes to "-"
_QUOTES_RE = re.compile(r"[“”«»„‟‹›]+")   # normalize fancy quotes to plain

def _strip_tracking_params(url: str) -> str:
    """
    Drop common tracking params (utm_*, fbclid, gclid, etc.) so that equivalent URLs
    normalize to the same string.
    """
    try:
        parsed = urlparse(url)
        if not parsed.scheme or not parsed.netloc:
            return url  # not a URL
        q = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
             if not (k.startswith("utm_") or k in {"gclid", "fbclid", "mc_cid", "mc_eid"})]
        new_query = urlencode(q)
        return urlunparse(parsed._replace(query=new_query))
    except Exception:
        return url

def normalize_text(text: str) -> str:
    """
    Deterministic normalization used for BOTH documents and queries.
    Keep it minimal + stable to avoid overfitting:
      - Unicode NFKC
      - Remove zero-width + control chars
      - Lowercase
      - Normalize dashes/quotes
      - Collapse whitespace
      - Trim
    """
    if text is None:
        return ""
    # Unicode canonicalization
    t = unicodedata.normalize("NFKC", text)
    # Remove zero-width and control chars
    for ch in _ZW_CHARS:
        t = t.replace(ch, "")
    t = _CTRL_RE.sub(" ", t)
    # Unify punctuation variants
    t = _MULTIDASH_RE.sub("-", t)
    t = _QUOTES_RE.sub('"', t)
    # Lowercase
    t = t.lower()
    # Collapse whitespace
    t = _WS_RE.sub(" ", t).strip()
    return t

def normalize_doc_fields(title: str, url: str, path: str) -> tuple[str, str, str, str]:
    """
    Produce a single normalized document string PLUS normalized individual fields
    (useful for consistent metadata filters, A/B testing of fields, etc.).
    The document is what gets embedded.
    """
    norm_title = normalize_text(title)
    norm_path  = normalize_text(path)
    clean_url  = _strip_tracking_params(url)  # sanitize before text norm
    norm_url   = normalize_text(clean_url)

    # Keep a consistent document template. Changing this later will change embeddings.
    # Include path (context), then title, then URL.
    document = f"{norm_path}: {norm_title} {norm_url}".strip(": ").strip()
    return document, norm_title, norm_url, norm_path
