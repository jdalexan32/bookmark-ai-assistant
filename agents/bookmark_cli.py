# agents/bookmark_cli.py

"""
Interactive command-line entry point for the Bookmark Management Agent.

Unlike the sandboxed smoke test used to verify agents/permissions.py, this
runs against your REAL staged bookmarks file and Chroma collection -- it
talks to core.path_settings.DATA_DIR / "Bookmarks" and CHROMA_DIR directly,
the same paths desktop/app.py uses. Same least-privilege permission policy
either way: read tools run without a prompt, write tools ask you to approve
them here on the terminal (see agents/permissions.py).

See agents/research_cli.py for the read-only AI Security Research Agent.

Usage:
    python -m agents.bookmark_cli                    interactive REPL
    python -m agents.bookmark_cli find my react...   one-shot: run a single prompt, print the reply, exit

Requires a staged bookmarks file (run preprocessing/bookmark_loader.py once
first) and Chroma credentials in your environment/.env, same as the desktop
app -- see core/vector_db.py: CHROMADB_USER + CHROMADB_PASS_FILE (or
CHROMADB_PASS), or CHROMADB_BYPASS_AUTH=1 for local dev only.
"""

from __future__ import annotations

import asyncio
import sys

from core.bootstrap import ensure_repo_root_on_path

ensure_repo_root_on_path(levels_up=1, marker=".git")  # repo root is one level above agents/

from claude_agent_sdk import ClaudeSDKClient

from . import bookmark_store
from .bookmark_agent import build_bookmark_agent_options
from .chat_runtime import run_turn

# Windows consoles often default to cp1252, which can't encode everything a
# live model response might contain (emoji, smart quotes, ...). Fall back to
# '?' instead of crashing mid-conversation.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BANNER = (
    "Bookmark Assistant (Claude Agent SDK)\n"
    "Read tools run automatically. Write tools (add/move/tag) will ask you to\n"
    "approve them here before they run. Type 'exit' or Ctrl-D to quit.\n"
)


def _check_staged_file() -> bool:
    if bookmark_store.BOOKMARKS_FILE.exists():
        return True
    print(
        f"No staged bookmarks file found at {bookmark_store.BOOKMARKS_FILE}.\n"
        "Run preprocessing/bookmark_loader.py first to stage your browser's "
        "Bookmarks file, then try again."
    )
    return False


async def run_once(prompt: str) -> None:
    options = build_bookmark_agent_options()
    async with ClaudeSDKClient(options=options) as client:
        await run_turn(client, prompt)


async def run_repl() -> None:
    options = build_bookmark_agent_options()
    print(BANNER)
    async with ClaudeSDKClient(options=options) as client:
        while True:
            try:
                user_input = (await asyncio.to_thread(input, "\nyou> ")).strip()
            except EOFError:
                break
            if not user_input:
                continue
            if user_input.lower() in ("exit", "quit"):
                break
            await run_turn(client, user_input)


def main() -> None:
    if not _check_staged_file():
        raise SystemExit(2)

    args = sys.argv[1:]
    try:
        if args:
            asyncio.run(run_once(" ".join(args)))
        else:
            asyncio.run(run_repl())
    except KeyboardInterrupt:
        print("\nbye.")


if __name__ == "__main__":
    main()
