# agents/tool_names.py

"""
Canonical tool identity shared between agents/bookmark_agent.py (which registers the
tools from agents/tools.py with an SDK MCP server) and agents/permissions.py
(which decides how each one is allowed to run). Kept as its own module so
those two can import from here without importing each other.

Claude Code exposes SDK MCP server tools to the model under the name
'mcp__<server_name>__<tool_name>' -- that's the string that shows up in
PreToolUse hook input, can_use_tool's first argument, and allowed_tools /
HookMatcher entries. mcp_tool_name() is the one place that mapping lives.
"""

from __future__ import annotations

from .tools import (
    add_bookmark,
    check_link_alive,
    fetch_page_summary,
    move_bookmark,
    search_bookmarks,
    tag_bookmark,
)

SERVER_NAME = "bookmarks"

# Read-only: query Chroma or make a GET/HEAD request. Nothing to confirm.
READ_TOOLS = (search_bookmarks, check_link_alive, fetch_page_summary)

# Mutate the staged bookmarks file + Chroma collection. Gated behind approval.
WRITE_TOOLS = (add_bookmark, move_bookmark, tag_bookmark)

ALL_TOOLS = READ_TOOLS + WRITE_TOOLS


def mcp_tool_name(tool_name: str) -> str:
    """The name Claude actually sees for a tool from this server, e.g.
    'search_bookmarks' -> 'mcp__bookmarks__search_bookmarks'."""
    return f"mcp__{SERVER_NAME}__{tool_name}"


READ_TOOL_NAMES = tuple(mcp_tool_name(t.name) for t in READ_TOOLS)
WRITE_TOOL_NAMES = tuple(mcp_tool_name(t.name) for t in WRITE_TOOLS)
