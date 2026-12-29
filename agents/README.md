**Status:** work in progress. Interfaces and security controls are still changing.

# Agent Layer

The `agents/` folder is an agentic layer built on top of the existing RAG app (see the [repository README](../README.md)) using the [Claude Agent SDK](https://github.com/anthropics/claude-agent-sdk-python). It does not replace `desktop/`, `preprocessing/`, or `core/` — it wraps their existing functions as tools Claude can call, with its own permission policy and its own Chroma identity, and adds a CLI on top.

It's home to two personas, built on the same underlying tools (agents/tools.py):

- **Bookmark Management Agent** ([bookmark_agent.py](bookmark_agent.py) / [bookmark_cli.py](bookmark_cli.py)) — conversational bookmark management. Where the desktop app is a search UI you drive by typing a query, this agent is conversational: you can ask it to find things, check whether a link still works, summarize a page, or add/move/tag a bookmark, and it decides which tools to call.
- **AI Security Research Agent** ([research_agent.py](research_agent.py) / [research_cli.py](research_cli.py)) — give it a topic and it searches your bookmarks, fetches the most relevant pages, and writes a short Markdown security/product brief, grounded only in what it actually finds in your bookmark corpus. It reuses the same read tools as the Bookmark Management Agent but is read-only by construction: no write tools are registered at all, so there's nothing to approve and nothing it can mutate.

## Contents

| File | Purpose |
|---|---|
| [tools.py](tools.py) | The six tools Claude can call: `search_bookmarks`, `check_link_alive`, `fetch_page_summary` (read), `add_bookmark`, `move_bookmark`, `tag_bookmark` (write) |
| [bookmark_store.py](bookmark_store.py) | Read/write helpers for the staged Chrome `Bookmarks` JSON (`data/Bookmarks`) used by the write tools |
| [tool_names.py](tool_names.py) | Canonical `mcp__bookmarks__<tool>` names, shared between `bookmark_agent.py` and `permissions.py` |
| [permissions.py](permissions.py) | The permission/hook policy: auto-allow reads, require approval for writes |
| [bookmark_agent.py](bookmark_agent.py) | Registers the tools with an in-process MCP server and assembles `ClaudeAgentOptions` for the Bookmark Management Agent |
| [credentials.py](credentials.py) | Loads the agent's own Chroma identity (`bookmark_agent`), separate from your login |
| [provision_credential.py](provision_credential.py) | One-time (or rotate-anytime) script that creates that identity |
| [bookmark_cli.py](bookmark_cli.py) | Interactive REPL / one-shot entry point for the Bookmark Management Agent |
| [research_agent.py](research_agent.py) | Read-only persona + system prompt for the AI Security Research Agent |
| [research_cli.py](research_cli.py) | Interactive REPL / one-shot entry point for the research agent |
| [chat_runtime.py](chat_runtime.py) | Shared turn-running/printing loop used by both `bookmark_cli.py` and `research_cli.py` |

## How it fits together

```
tools.py  ---reuses--->  core/vector_db.py, core/embedding_generator.py, core/text_normalization.py
   |                     (same functions desktop/app.py calls)
   |
   +--writes to------->  data/Bookmarks (via bookmark_store.py)
   |                     the same staged file preprocessing/precompute_embeddings.py indexes
   |
tool_names.py + permissions.py  --->  bookmark_agent.py  --->  bookmark_cli.py
(who's a read tool / who's a write tool)   (assembles ClaudeAgentOptions)   (runs a session)
```

Search and write both go through the exact same `core.vector_db`/`core.embedding_generator` functions the desktop app uses, so the agent and the desktop UI stay consistent with each other — a bookmark the agent adds is immediately searchable from `desktop/app.py` too, and vice versa.

## Setup

The agent shares the project's one root-level `.venv` and `requirements.txt` (see the [repository README's Quick Start](../README.md#quick-start)) — nothing agent-specific to install beyond that.

Before using it, provision the agent's own Chroma credential once:

```bash
python -m agents.provision_credential
```

This adds a `bookmark_agent` row to the same htpasswd `AUTH_FILE` your own `CHROMADB_USER` login already lives in (see [credentials.py](credentials.py)) and writes the generated password to `agents/agent_chroma.pass` (gitignored). Safe to re-run any time to rotate it — it only ever touches its own row.

You'll also need a staged bookmarks file, same as the desktop app:

```bash
python -m preprocessing.bookmark_loader
python -m preprocessing.precompute_embeddings
```

## Running it

```bash
python -m agents.bookmark_cli                              # interactive REPL
python -m agents.bookmark_cli find my react bookmarks       # one-shot: run a prompt, print the reply, exit
```

`bookmark_cli.py` checks that `data/Bookmarks` exists up front and fails with a clear message pointing at `preprocessing/bookmark_loader.py` if it doesn't, rather than letting the first tool call fail opaquely.

### AI Security Research Agent

```bash
python -m agents.research_cli                                    # interactive REPL
python -m agents.research_cli prompt injection defenses           # one-shot: research a topic, print the brief, exit
```

Same staged-bookmarks-file precondition as above. Each turn searches your bookmarks for the topic, fetches the most relevant pages, and prints a Markdown brief (Executive Summary / Key Findings / Risks & Considerations / Recommendations / Sources) to the terminal. It doesn't save the brief to a file — copy it from the terminal or redirect stdout if you want to keep it, e.g.:

```bash
python -m agents.research_cli prompt injection defenses > briefs/prompt-injection.md
```

## Permission model

Read tools (`search_bookmarks`, `check_link_alive`, `fetch_page_summary`) run automatically, with no prompt. Write tools (`add_bookmark`, `move_bookmark`, `tag_bookmark`) pause and ask you to approve the exact tool call before it executes:

```
[approval required] Claude wants to run 'mcp__bookmarks__add_bookmark'
{
  "title": "Real Python Tutorials",
  "url": "https://realpython.com",
  "folder_path": "Bookmarks bar/Programming"
}
Approve? [y/N]:
```

This is built from two distinct Claude Agent SDK mechanisms, used for two distinct jobs (see [permissions.py](permissions.py)):

- A **`PreToolUse` hook** deterministically auto-allows the read tools — no round trip, no prompt, since there's nothing to confirm about a search or an HTTP GET.
- The **`can_use_tool` permission callback** is consulted for anything the hook didn't already resolve — in practice, the three write tools, since [bookmark_agent.py](bookmark_agent.py) disables all built-in tools (`tools=[]`) and registers only these six. It blocks on stdin and only proceeds on an explicit `y`.

The research agent ([research_agent.py](research_agent.py)) sidesteps this distinction rather than relying on it: its MCP server only ever registers the three read tools, so there's no write tool in scope to gate in the first place, and no `can_use_tool` callback is even wired up.

## The agent's own identity

The agent authenticates to Chroma as `bookmark_agent`, not as you. This reuses the project's existing auth mechanism exactly as-is (a bcrypt hash in the same htpasswd file, checked by the same `core.vector_db.authenticate_user()`) — it's a second row in that file, not a new auth system.

Worth being precise about what this does and doesn't buy: Chroma's embedded `PersistentClient` has no native per-user ACL system, so this isn't a database-enforced "write-only to one collection" grant. What it gives you is real, just narrower than that:

- **Identity separation and an audit trail.** Every agent-initiated Chroma operation authenticates as `bookmark_agent`. Revoking or rotating that credential never touches your own login.
- **Scope by construction.** [tools.py](tools.py) only ever touches the `"bookmarks"` collection — that name is hardcoded, never something the model can supply.
- **The actual behavioral boundary is the permission system above**, not the credential. The credential says *whose name is on the action*; `permissions.py` says *what the action is allowed to do*.

## Environment variables

- `AGENT_CHROMADB_PASS_FILE` — override where the agent's password is read from (default: `agents/agent_chroma.pass`). Useful for pointing at a secret-manager-mounted path in a non-local deployment.

Everything else (`CHROMADB_PATH`, `CHROMADB_AUTH_FILE`, `APP_PLATFORM`, `EMBEDDING_MODEL`, ...) is inherited from [core/path_settings.py](../core/path_settings.py) — see the [repository README's Configuration section](../README.md#configuration).

## Troubleshooting

### `No staged bookmarks file found at ...`

Run `python -m preprocessing.bookmark_loader` first.

### `Agent Chroma credential not found at ...`

Run `python -m agents.provision_credential` once.

### The approval prompt for a write tool never shows up / hangs

`can_use_tool` blocks on real stdin — make sure you're running `agents/bookmark_cli.py` in an interactive terminal, not through something that redirects or closes stdin.

### `search_bookmarks` returns nothing that's obviously wrong

The same troubleshooting as the desktop app applies: confirm `data/Bookmarks` exists, preprocessing completed, and embeddings were written to the `bookmarks` collection — see the [root README's Troubleshooting section](../README.md#troubleshooting).
