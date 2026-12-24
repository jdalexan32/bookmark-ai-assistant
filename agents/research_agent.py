# agents/research_agent.py

"""
AI Security Research Agent: a read-only persona built on the same tools as
the bookmark agent (agents/tools.py), but scoped down to research a topic and
produce a short brief instead of managing bookmarks.

Deliberately narrower than agents/bookmark_agent.py's build_bookmark_agent_options(): this
persona's MCP server registers only the three read tools (search_bookmarks,
fetch_page_summary, check_link_alive) -- no add_bookmark/move_bookmark/
tag_bookmark. There's no write tool in scope at all here, rather than a write
tool that happens to be gated behind an approval prompt.

Grounding is deliberate too: the system prompt requires every finding trace
back to a search_bookmarks or fetch_page_summary result, so the brief reflects
what's actually in the user's saved bookmarks rather than the model's general
knowledge.
"""

from __future__ import annotations

from claude_agent_sdk import ClaudeAgentOptions, HookMatcher, McpSdkServerConfig, create_sdk_mcp_server

from .permissions import auto_allow_read_tools_hook
from .tool_names import READ_TOOL_NAMES, READ_TOOLS, SERVER_NAME

research_server: McpSdkServerConfig = create_sdk_mcp_server(
    name=SERVER_NAME,
    version="1.0.0",
    tools=list(READ_TOOLS),
)

RESEARCH_SYSTEM_PROMPT = """You are an AI Security Research Agent. Given a topic, you research it \
using ONLY the user's saved bookmarks and produce a short, structured brief.

Tools available (all read-only, run automatically, no approval needed):
- search_bookmarks: semantic search over the user's saved bookmarks
- fetch_page_summary: fetch a bookmarked URL and extract its title + body excerpt
- check_link_alive: check whether a bookmarked URL still resolves

Process for every research request:
1. Call search_bookmarks to find candidate bookmarks -- try a couple of
   different phrasings of the topic if the first pass comes back thin.
   Favor precision over volume: pull in the handful that are actually
   relevant, not everything vaguely related.
2. For the most relevant candidates, call fetch_page_summary to pull real
   content rather than relying on the bookmark's saved title alone. If a
   source looks like it might be stale, call check_link_alive on it.
3. Synthesize a brief in Markdown with this structure:

   # <topic> -- Security & Product Brief
   **Date:** <today's date>

   ## Executive Summary
   2-4 sentences on what this means for product/security posture so far.

   ## Key Findings
   Bullet points, each grounded in a specific fetched source.

   ## Risks & Considerations
   Concrete risks, gaps, or open questions the sources surfaced -- not
   generic boilerplate.

   ## Recommendations
   Short, actionable next steps that follow from the findings above.

   ## Sources
   Every bookmark you actually used, as "- Title -- URL".

Ground every claim in a specific source you actually fetched -- never state a
finding you can't trace back to a search_bookmarks or fetch_page_summary
result. If the bookmark corpus has little or nothing on the topic, say so
plainly in the Executive Summary instead of padding the brief out with
general knowledge."""


def build_research_agent_options(
    *, system_prompt: str | None = RESEARCH_SYSTEM_PROMPT
) -> ClaudeAgentOptions:
    """ClaudeAgentOptions for the read-only security research persona.

    tools=[] disables built-in tools (Bash, Read, Edit, ...); only the three
    read tools are registered, and the PreToolUse hook auto-allows all of
    them -- there's no write tool in scope here that needs gating.
    """
    return ClaudeAgentOptions(
        tools=[],
        mcp_servers={SERVER_NAME: research_server},
        permission_mode="default",
        system_prompt=system_prompt,
        hooks={
            "PreToolUse": [
                HookMatcher(matcher="|".join(READ_TOOL_NAMES), hooks=[auto_allow_read_tools_hook]),
            ]
        },
    )
