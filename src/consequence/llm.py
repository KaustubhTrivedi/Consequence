"""Thin LLM provider interface, and the Claude implementation.

The provider only turns text into a tool call or a text reply: single-shot for the Translator,
multi-turn for a Character in a Conversation. Whatever it returns is an
untrusted proposal: nothing here touches the world.
"""

import os
from dataclasses import dataclass
from typing import Any, Literal, Protocol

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


@dataclass(frozen=True)
class ChatMessage:
    """One turn of a multi-turn exchange: the user (the Participant) or the assistant (the Character)."""

    role: Literal["user", "assistant"]
    text: str


@dataclass(frozen=True)
class ChatReply:
    """A multi-turn reply: text, and at most one tool call."""

    text: str
    tool_call: ToolCall | None = None


class ProviderUnavailable(Exception):
    """The provider can't be used right now (no API key, bad key, network or service failure)."""


class LLMProvider(Protocol):
    @property
    def available(self) -> bool:
        """Whether the provider is configured."""
        ...

    def complete(self, system: str, user_text: str, tools: list[ToolSpec]) -> ToolCall | TextReply:
        """Ask for at most one tool call. A reply without one comes back as text."""
        ...

    def converse(self, system: str, messages: list[ChatMessage], tools: list[ToolSpec]) -> ChatReply:
        """Continue a conversation ending with the user's latest message: text and at most one tool call."""
        ...


class ClaudeProvider:
    """Claude via the official Anthropic SDK. The key comes from ANTHROPIC_API_KEY and is never logged."""

    def __init__(self, model: str = CLAUDE_MODEL, max_tokens: int = 1024) -> None:
        self._model = model
        self._max_tokens = max_tokens
        self._client: anthropic.Anthropic | None = None

    @property
    def available(self) -> bool:
        return self._client is not None or bool(os.environ.get("ANTHROPIC_API_KEY"))

    def _get_client(self) -> anthropic.Anthropic:
        if self._client is None:
            if not self.available:
                raise ProviderUnavailable("ANTHROPIC_API_KEY is not set")
            self._client = anthropic.Anthropic()
        return self._client

    def complete(self, system: str, user_text: str, tools: list[ToolSpec]) -> ToolCall | TextReply:
        reply = self._create(system, [{"role": "user", "content": user_text}], tools)
        return reply.tool_call or TextReply(reply.text)

    def converse(self, system: str, messages: list[ChatMessage], tools: list[ToolSpec]) -> ChatReply:
        return self._create(system, [{"role": m.role, "content": m.text} for m in messages], tools)

    def _create(self, system: str, messages: list[dict[str, Any]], tools: list[ToolSpec]) -> ChatReply:
        client = self._get_client()
        options: dict[str, Any] = {}
        if tools:
            options["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.input_schema} for t in tools
            ]
            # Forced tool choice is rejected on this model: "auto" plus the system prompt steers it.
            options["tool_choice"] = {"type": "auto", "disable_parallel_tool_use": True}
        try:
            response = client.messages.create(
                model=self._model, max_tokens=self._max_tokens, system=system, messages=messages, **options
            )
        except anthropic.APIError as err:
            # Report the failure kind only, never request details.
            raise ProviderUnavailable(f"Claude request failed ({type(err).__name__})") from err
        call = next(
            (
                ToolCall(b.name, b.input if isinstance(b.input, dict) else {})
                for b in response.content
                if b.type == "tool_use"
            ),
            None,
        )
        return ChatReply("".join(b.text for b in response.content if b.type == "text"), call)
