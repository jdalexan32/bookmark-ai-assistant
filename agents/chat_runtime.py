# agents/chat_runtime.py

"""
Shared turn-running/printing helpers for the CLI entry points
(agents/bookmark_cli.py, agents/research_cli.py). Both drive a ClaudeSDKClient
the same way -- send one prompt, stream and print the response blocks -- so
that loop lives here once.
"""

from __future__ import annotations

import json

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeSDKClient,
    ResultMessage,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)


def print_block(block: object) -> None:
    if isinstance(block, TextBlock):
        print(f"\nclaude> {block.text}")
    elif isinstance(block, ToolUseBlock):
        print(f"  [tool call] {block.name}({json.dumps(block.input, ensure_ascii=False)})")
    elif isinstance(block, ToolResultBlock):
        text = block.content if isinstance(block.content, str) else json.dumps(block.content, ensure_ascii=False)
        tag = "error" if block.is_error else "result"
        print(f"  [tool {tag}] {text}")
    elif isinstance(block, ThinkingBlock):
        pass


async def run_turn(client: ClaudeSDKClient, prompt: str) -> None:
    await client.query(prompt)
    async for message in client.receive_response():
        if isinstance(message, AssistantMessage):
            for block in message.content:
                print_block(block)
        elif isinstance(message, UserMessage) and isinstance(message.content, list):
            for block in message.content:
                print_block(block)
        elif isinstance(message, ResultMessage) and message.is_error:
            print(f"\n[error] {message.result or message.stop_reason}")
