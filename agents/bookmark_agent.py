# agents/bookmark_agent.py

"""
Assembles the in-process MCP server for the Bookmark Management Agent's
tools (agents/tools.py) and the ClaudeAgentOptions to run it under the
least-privilege permission policy defined in agents/permissions.py.
"""

from __future__ import annotations

from claude_agent_sdk import ClaudeAgentOptions, HookMatcher, McpSdkServerConfig, create_sdk_mcp_server

from .permissions import auto_allow_read_tools_hook, confirm_write_tool
from .tool_names import ALL_TOOLS, READ_TOOL_NAMES, SERVER_NAME

bookmark_server: McpSdkServerConfig = create_sdk_mcp_server(
    name=SERVER_NAME,
    version="1.0.0",
    tools=list(ALL_TOOLS),
)

DEFAULT_SYSTEM_PROMPT = """You are a bookmark assistant with tools over the user's Chrome bookmarks.

Read tools (run automatically, no approval needed):
- search_bookmarks: semantic search over saved bookmarks
- check_link_alive: check whether a bookmarked URL still resolves
- fetch_page_summary: fetch a URL and summarize its title/content

Write tools (the user is asked to approve each call before it runs):
- add_bookmark, move_bookmark, tag_bookmark

Search freely to answer questions. Before calling a write tool, briefly tell
the user what you're about to do and why -- the approval prompt only shows
the raw tool arguments, not your reasoning. Don't call a write tool the user
hasn't asked for, even an implied one ("clean up my bookmarks") without
first proposing a concrete plan and letting them confirm the intent."""


def build_bookmark_agent_options(*, system_prompt: str | None = DEFAULT_SYSTEM_PROMPT) -> ClaudeAgentOptions:
    """ClaudeAgentOptions for the Bookmark Management Agent.

    - tools=[] disables all built-in tools (Bash, Read, Edit, ...) -- this
      agent only needs the six bookmark tools registered below.
    - The PreToolUse hook auto-approves the read tools with no prompt.
    - can_use_tool requires explicit confirmation for everything else, which
      in practice means the three write tools.
    """
    return ClaudeAgentOptions(
        tools=[],
        mcp_servers={SERVER_NAME: bookmark_server},
        permission_mode="default",
        system_prompt=system_prompt,
        hooks={
            "PreToolUse": [
                HookMatcher(matcher="|".join(READ_TOOL_NAMES), hooks=[auto_allow_read_tools_hook]),
            ]
        },
        can_use_tool=confirm_write_tool,
    )
