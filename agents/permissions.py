# agents/permissions.py

"""
Least-privilege tool-permission policy for the bookmark agent.

Two SDK mechanisms are used here, deliberately, for two different jobs:

- A PreToolUse *hook* (auto_allow_read_tools_hook) is a deterministic,
  non-interactive fast path. HookMatcher scopes it to only the read tools
  (search_bookmarks, check_link_alive, fetch_page_summary); within that scope
  it unconditionally returns permissionDecision="allow". These tools only
  ever read (a Chroma query, an HTTP GET/HEAD) so there's nothing to confirm,
  and a hook decision short-circuits the permission system entirely -- no
  prompt, no can_use_tool call, no round trip.

- The can_use_tool *permission* callback (confirm_write_tool) is consulted for
  anything the hook above didn't already resolve. Since agents/bookmark_agent.py sets
  tools=[] (no built-in tools) and registers only these six MCP tools, in
  practice that means exactly the three write tools: add_bookmark,
  move_bookmark, tag_bookmark. It prompts on stdin and only proceeds on an
  explicit "y".

Read freely, write only with approval -- see agents/bookmark_agent.py for how both are
wired into ClaudeAgentOptions.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from claude_agent_sdk import (
    HookContext,
    PermissionResult,
    PermissionResultAllow,
    PermissionResultDeny,
    PreToolUseHookInput,
    ToolPermissionContext,
)

from .tool_names import READ_TOOL_NAMES


async def auto_allow_read_tools_hook(
    input_data: PreToolUseHookInput,
    tool_use_id: str | None,
    context: HookContext,
) -> dict[str, Any]:
    """PreToolUse hook body for the read tools (see the HookMatcher in
    agents/bookmark_agent.py that scopes this to only those tool names)."""
    tool_name = input_data["tool_name"]
    if tool_name not in READ_TOOL_NAMES:
        # The HookMatcher should already have scoped this out. Rather than
        # silently allow something unexpected, leave the decision to
        # can_use_tool by returning no permissionDecision.
        return {}

    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow",
            "permissionDecisionReason": "Read-only bookmark tool: auto-approved.",
        }
    }


def _format_tool_input(tool_input: dict[str, Any]) -> str:
    try:
        return json.dumps(tool_input, indent=2, ensure_ascii=False)
    except TypeError:
        return str(tool_input)


def _prompt_yes_no(question: str) -> bool:
    return input(question).strip().lower() in ("y", "yes")


async def confirm_write_tool(
    tool_name: str,
    tool_input: dict[str, Any],
    context: ToolPermissionContext,
) -> PermissionResult:
    """can_use_tool callback: require explicit, per-call user approval for any
    tool that reaches here -- in this agent, the three write tools. Blocks on
    stdin via a worker thread so it doesn't stall the event loop the SDK's
    message stream runs on."""
    if tool_name in READ_TOOL_NAMES:
        # Shouldn't normally happen -- the hook above already resolves these --
        # but fail open to "allow" rather than blocking a read tool on stdin.
        return PermissionResultAllow()

    title = context.title or f"run '{tool_name}'"
    # Plain ASCII only: the default Windows console code page (cp1252) can't
    # encode most emoji/box-drawing characters, and that raises inside
    # input() -- which surfaces to the model as a failed tool call, not a
    # denied one. Not worth the risk for a decorative character.
    prompt = f"\n[approval required] Claude wants to {title}\n{_format_tool_input(tool_input)}\nApprove? [y/N]: "

    approved = await asyncio.to_thread(_prompt_yes_no, prompt)
    if approved:
        return PermissionResultAllow()

    return PermissionResultDeny(message=f"User declined to run '{tool_name}'.")
