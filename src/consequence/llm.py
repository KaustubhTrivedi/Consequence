"""Thin LLM provider interface, and the Claude implementation.

The provider only turns text into a tool call or a text reply. Whatever it returns is an
untrusted proposal: nothing here touches the world.
"""

import os
from dataclasses import dataclass
from typing import Any, Protocol

import anthropic

CLAUDE_MODEL = "claude-sonnet-5-5"


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class TextReply:
    text: str


class ProviderUnavailable(Exception):
    """The provider can't be used right now (no API key, bad key, network or service failure)."""


class LLMProvider(Protocol):
    def complete(self, system: str, user_text: str, tools: list[ToolSpec]) -> ToolCall | TextReply:
        """Ask for at most one tool call. A reply without one comes back as text."""
        ...


class ClaudeProvider:
    """Claude via the official Anthropic SDK. The key comes from ANTHROPIC_API_KEY and is never logged."""

    def __init__(self, model: str = CLAUDE_MODEL, max_tokens: int = 1024) -> None:
        self._model = model
        self._max_tokens = max_tokens
        self._client: anthropic.Anthropic | None = None

    def _get_client(self) -> anthropic.Anthropic:
        if self._client is None:
            if not os.environ.get("ANTHROPIC_API_KEY"):
                raise ProviderUnavailable("ANTHROPIC_API_KEY is not set")
            self._client = anthropic.Anthropic()
        return self._client

    def complete(self, system: str, user_text: str, tools: list[ToolSpec]) -> ToolCall | TextReply:
        client = self._get_client()
        try:
            response = client.messages.create(
                model=self._model,
                max_tokens=self._max_tokens,
                system=system,
                messages=[{"role": "user", "content": user_text}],
                tools=[
                    {"name": t.name, "description": t.description, "input_schema": t.input_schema}
                    for t in tools
                ],
                # Forced tool choice is rejected on this model: "auto" plus the system prompt steers it.
                tool_choice={"type": "auto", "disable_parallel_tool_use": True},
            )
        except anthropic.APIError as err:
            # Report the failure kind only, never request details.
            raise ProviderUnavailable(f"Claude request failed ({type(err).__name__})") from err
        for block in response.content:
            if block.type == "tool_use":
                arguments = block.input if isinstance(block.input, dict) else {}
                return ToolCall(block.name, arguments)
        return TextReply("".join(b.text for b in response.content if b.type == "text"))
