# agents/credentials.py

"""
The agent's own Chroma identity -- separate from the human user's
CHROMADB_USER / CHROMADB_PASS(_FILE), which desktop/app.py loads via
core.vector_db.load_credentials_from_env(). agents/tools.py authenticates as
AGENT_USERNAME instead, via load_agent_credentials() below.

This reuses the project's existing auth mechanism exactly as-is: a bcrypt
hash in the same htpasswd-style AUTH_FILE (core.path_settings.AUTH_FILE),
checked by the same core.vector_db.authenticate_user(), passed through the
same Credentials dataclass into the same initialize_chroma_client(creds=...).
It's a second row in that file, provisioned by provision_credential.py --
not a new auth system.

What this buys, honestly: Chroma's embedded PersistentClient has no native
per-user ACL system -- authenticate_user() is this app's own gate, not a
database-enforced permission boundary. So this is identity separation and an
audit trail (every agent-initiated Chroma operation authenticates as, and
would log as, 'bookmark_agent', not the human's username -- and revoking or
rotating the agent's credential never touches the human's login), not a
"write-only to one collection" DB grant. What actually constrains what the
agent's identity can be used to DO is agents/permissions.py (read tools
auto-run, write tools require approval) plus agents/tools.py only ever
touching the "bookmarks" collection by construction -- that name is never
something the model can supply.
"""

from __future__ import annotations

import os
from pathlib import Path

from core.path_settings import REPO_ROOT
from core.vector_db import Credentials

AGENT_USERNAME = "bookmark_agent"

# Local default: a plaintext-password file next to this module, analogous to
# CHROMADB_PASS_FILE for the human user. Override with AGENT_CHROMADB_PASS_FILE
# (e.g. a secret-manager-mounted path) for non-local deployment.
DEFAULT_AGENT_PASS_FILE = Path(__file__).resolve().parent / "agent_chroma.pass"


def resolve_agent_pass_file() -> Path:
    override = os.getenv("AGENT_CHROMADB_PASS_FILE", "").strip()
    if not override:
        return DEFAULT_AGENT_PASS_FILE
    p = Path(override)
    return p if p.is_absolute() else (REPO_ROOT / p).resolve()


def load_agent_credentials() -> Credentials:
    """Load the agent's own Chroma identity.

    Raises FileNotFoundError with a message pointing at
    provision_credential.py if it hasn't been provisioned yet -- this is
    intentionally a hard failure rather than a silent fallback to the human's
    credentials or to CHROMADB_BYPASS_AUTH.
    """
    pass_file = resolve_agent_pass_file()
    if not pass_file.exists():
        raise FileNotFoundError(
            f"Agent Chroma credential not found at {pass_file}. "
            "Run `python -m agents.provision_credential` once to create it."
        )
    password = pass_file.read_text(encoding="utf-8").strip()
    if not password:
        raise ValueError(f"Agent Chroma credential file is empty: {pass_file}")
    return Credentials(username=AGENT_USERNAME, password=password)
