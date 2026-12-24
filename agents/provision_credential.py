# agents/provision_credential.py

"""
Provisions (or rotates) the bookmark agent's own Chroma credential: a second
row in the SAME shared htpasswd AUTH_FILE the human user already
authenticates against (core.path_settings.AUTH_FILE), under its own username
(agents.credentials.AGENT_USERNAME) -- so the agent process never needs to
know or use the human's CHROMADB_USER/CHROMADB_PASS.

This does not add a new auth mechanism: it reuses the project's existing one
(bcrypt hash in an htpasswd-style file, checked by
core.vector_db.authenticate_user()) exactly as-is. It only ever touches the
agent's own line in that file -- every other line, including the human's, is
read back unchanged.

Safe to re-run: rotates the agent's password (replaces its one line, writes
a fresh password file) without affecting anyone else's credentials.

Usage:
    python -m agents.provision_credential
"""

from __future__ import annotations

import secrets

import bcrypt

from core.bootstrap import ensure_repo_root_on_path

ensure_repo_root_on_path(levels_up=1, marker=".git")  # repo root is one level above agents/

from core.path_settings import AUTH_FILE

from .credentials import AGENT_USERNAME, resolve_agent_pass_file


def _upsert_auth_line(username: str, bcrypt_hash: str) -> None:
    """Replace `username`'s line in AUTH_FILE if present, else append it.
    Every other line (including the human's own) is preserved untouched."""
    AUTH_FILE.parent.mkdir(parents=True, exist_ok=True)
    existing_lines = AUTH_FILE.read_text(encoding="utf-8").splitlines() if AUTH_FILE.exists() else []

    new_line = f"{username}:{bcrypt_hash}"
    replaced = False
    out_lines: list[str] = []
    for line in existing_lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and ":" in stripped:
            existing_user = stripped.split(":", 1)[0]
            if existing_user == username:
                out_lines.append(new_line)
                replaced = True
                continue
        out_lines.append(line)
    if not replaced:
        out_lines.append(new_line)

    AUTH_FILE.write_text("\n".join(out_lines) + "\n", encoding="utf-8")


def main() -> None:
    password = secrets.token_urlsafe(24)
    bcrypt_hash = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")

    _upsert_auth_line(AGENT_USERNAME, bcrypt_hash)

    pass_file = resolve_agent_pass_file()
    pass_file.parent.mkdir(parents=True, exist_ok=True)
    pass_file.write_text(password, encoding="utf-8")
    try:
        pass_file.chmod(0o600)
    except (NotImplementedError, OSError):
        pass  # best-effort; not all platforms (e.g. Windows) honor POSIX perms

    print(f"Provisioned Chroma credential for '{AGENT_USERNAME}'.")
    print(f"  auth file entry : {AUTH_FILE}")
    print(f"  password file   : {pass_file}")
    print("The plaintext password is written only to that file, never printed here.")


if __name__ == "__main__":
    main()
