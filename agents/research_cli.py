# agents/research_cli.py

"""
Command-line entry point for the AI Security Research Agent
(agents/research_agent.py) -- a read-only persona that searches the staged
bookmarks corpus for a topic and prints a short Markdown security/product
brief. See agents/bookmark_cli.py for the Bookmark Management Agent.

Usage:
    python -m agents.research_cli                              interactive REPL
    python -m agents.research_cli prompt injection defenses     one-shot: research a topic, print the brief, exit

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
from .chat_runtime import run_turn
from .research_agent import build_research_agent_options

# Windows consoles often default to cp1252, which can't encode everything a
# live model response might contain (emoji, smart quotes, ...). Fall back to
# '?' instead of crashing mid-conversation.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BANNER = (
    "AI Security Research Agent (Claude Agent SDK)\n"
    "Give it a topic and it will search your bookmarks, pull the most relevant\n"
    "pages, and write a short security/product brief -- grounded only in what\n"
    "it finds there. Read-only: no bookmark is ever added, moved, or tagged.\n"
    "Type 'exit' or Ctrl-D to quit.\n"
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


async def run_once(topic: str) -> None:
    options = build_research_agent_options()
    async with ClaudeSDKClient(options=options) as client:
        await run_turn(client, f"Research this topic and produce the brief: {topic}")


async def run_repl() -> None:
    options = build_research_agent_options()
    print(BANNER)
    async with ClaudeSDKClient(options=options) as client:
        while True:
            try:
                user_input = (await asyncio.to_thread(input, "\ntopic> ")).strip()
            except EOFError:
                break
            if not user_input:
                continue
            if user_input.lower() in ("exit", "quit"):
                break
            await run_turn(client, f"Research this topic and produce the brief: {user_input}")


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
