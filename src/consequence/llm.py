"""Thin LLM provider interface, and the Claude implementation.

The provider only turns text into a tool call or a text reply: single-shot for the Translator,
multi-turn for a Character in a Conversation. Whatever it returns is an
untrusted proposal: nothing here touches the world.
"""

import json
import os
from dataclasses import dataclass
from typing import Any, Literal, Protocol

import anthropic
import httpx2

CLAUDE_MODEL = "claude-sonnet-5-5"
# A Character speaks one to three short sentences, plus at most one tool call. The cap leaves room for the
# model's thinking: at 400 a live reply was cut off mid-sentence and its agreement dropped (2026-12-02).
# The spoken line is still held to MAX_LINE_CHARS afterwards.
CONVERSE_MAX_TOKENS = 2000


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
    """A multi-turn reply: text, and at most one tool call. `cut_off`: the reply hit the length limit mid-way,
    so its text may end mid-word and it carries no tool call."""

    text: str
    tool_call: ToolCall | None = None
    cut_off: bool = False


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

    def __init__(
        self, model: str = CLAUDE_MODEL, max_tokens: int = 1024, converse_max_tokens: int = CONVERSE_MAX_TOKENS
    ) -> None:
        self._model = model
        self._max_tokens = max_tokens
        self._converse_max_tokens = converse_max_tokens
        self._client: anthropic.Anthropic | None = None

    @property
    def available(self) -> bool:
        return self._client is not None or bool(os.environ.get("ANTHROPIC_API_KEY"))

    def _get_client(self) -> anthropic.Anthropic:
        if self._client is None:
            if not self.available:
                raise ProviderUnavailable("ANTHROPIC_API_KEY is not set")
            # No SDK retries: usage limits count one call per request, and a retry would spend uncounted.
            self._client = anthropic.Anthropic(max_retries=0)
        return self._client

    def complete(self, system: str, user_text: str, tools: list[ToolSpec]) -> ToolCall | TextReply:
        reply = self._create(system, [{"role": "user", "content": user_text}], tools, self._max_tokens)
        return reply.tool_call or TextReply(reply.text)

    def converse(self, system: str, messages: list[ChatMessage], tools: list[ToolSpec]) -> ChatReply:
        return self._create(
            system, [{"role": m.role, "content": m.text} for m in messages], tools, self._converse_max_tokens
        )

    def _create(
        self, system: str, messages: list[dict[str, Any]], tools: list[ToolSpec], max_tokens: int
    ) -> ChatReply:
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
                model=self._model, max_tokens=max_tokens, system=system, messages=messages, **options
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
        text = "".join(b.text for b in response.content if b.type == "text")
        if getattr(response, "stop_reason", None) == "max_tokens":
            # Cut off mid-reply: the text may end mid-word, and a tool call's arguments may be incomplete.
            return ChatReply(text, None, cut_off=True)
        return ChatReply(text, call)


OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
# Claude stays the brain on this route; CONSEQUENCE_LLM_MODEL picks another OpenRouter model id.
OPENROUTER_MODEL = "anthropic/claude-sonnet-5.5"


class OpenRouterProvider:
    """Any OpenRouter model (Claude by default) through its chat-completions API.

    The key comes from OPENROUTER_API_KEY and stays in this process: errors carry only the failure kind.
    """

    def __init__(
        self,
        model: str = OPENROUTER_MODEL,
        api_key: str | None = None,
        client: httpx2.Client | None = None,
        max_tokens: int = 1024,
        converse_max_tokens: int = CONVERSE_MAX_TOKENS,
    ) -> None:
        self.model = model
        self._api_key = api_key
        self._client = client
        self._max_tokens = max_tokens
        self._converse_max_tokens = converse_max_tokens

    def _key(self) -> str | None:
        return self._api_key or os.environ.get("OPENROUTER_API_KEY") or None

    @property
    def available(self) -> bool:
        return self._key() is not None

    def complete(self, system: str, user_text: str, tools: list[ToolSpec]) -> ToolCall | TextReply:
        reply = self._create(system, [{"role": "user", "content": user_text}], tools, self._max_tokens)
        return reply.tool_call or TextReply(reply.text)

    def converse(self, system: str, messages: list[ChatMessage], tools: list[ToolSpec]) -> ChatReply:
        return self._create(
            system, [{"role": m.role, "content": m.text} for m in messages], tools, self._converse_max_tokens
        )

    def _create(
        self, system: str, messages: list[dict[str, Any]], tools: list[ToolSpec], max_tokens: int
    ) -> ChatReply:
        key = self._key()
        if key is None:
            raise ProviderUnavailable("OPENROUTER_API_KEY is not set")
        body: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, *messages],
        }
        if tools:
            body["tools"] = [
                {"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.input_schema}}
                for t in tools
            ]
            body["tool_choice"] = "auto"
            body["parallel_tool_calls"] = False
        client = self._client or httpx2.Client(timeout=60.0)
        try:
            response = client.post(OPENROUTER_URL, json=body, headers={"Authorization": f"Bearer {key}"})
            response.raise_for_status()
            payload = response.json()
        except httpx2.HTTPStatusError as err:
            # Report the status only: the body may echo request details.
            raise ProviderUnavailable(f"OpenRouter request failed (HTTP {err.response.status_code})") from None
        except httpx2.RequestError:
            raise ProviderUnavailable("Could not reach OpenRouter") from None
        except ValueError:
            raise ProviderUnavailable("OpenRouter returned an unreadable response") from None
        finally:
            if self._client is None:
                client.close()
        if not isinstance(payload, dict) or payload.get("error") or not payload.get("choices"):
            raise ProviderUnavailable("OpenRouter returned an error")
        choice = payload["choices"][0]
        if choice.get("error") or choice.get("finish_reason") == "error":
            raise ProviderUnavailable("OpenRouter returned an error")
        message = choice.get("message") or {}
        text = message.get("content") or ""
        if not isinstance(text, str):
            text = ""
        if choice.get("finish_reason") == "length":
            # Cut off mid-reply: the text may end mid-word, and a tool call's arguments may be incomplete.
            return ChatReply(text, None, cut_off=True)
        return ChatReply(text, _first_tool_call(message.get("tool_calls")))


def _first_tool_call(calls: Any) -> ToolCall | None:
    for call in calls or []:
        function = call.get("function") if isinstance(call, dict) else None
        if not isinstance(function, dict) or not isinstance(function.get("name"), str):
            continue
        try:
            arguments = json.loads(function.get("arguments") or "{}")
        except (TypeError, ValueError):
            return None
        return ToolCall(function["name"], arguments if isinstance(arguments, dict) else {})
    return None


def _provider(model: str | None = None) -> LLMProvider:
    """Claude direct when ANTHROPIC_API_KEY is set; otherwise OpenRouter when OPENROUTER_API_KEY is set. `model`, when
    given, overrides the route's own model (OpenRouter's is CONSEQUENCE_LLM_MODEL or OPENROUTER_MODEL)."""
    if not os.environ.get("ANTHROPIC_API_KEY") and os.environ.get("OPENROUTER_API_KEY"):
        return OpenRouterProvider(model=model or os.environ.get("CONSEQUENCE_LLM_MODEL") or OPENROUTER_MODEL)
    return ClaudeProvider(model=model or CLAUDE_MODEL)


def default_provider() -> LLMProvider:
    """Claude direct when ANTHROPIC_API_KEY is set; otherwise OpenRouter when OPENROUTER_API_KEY is set."""
    return _provider()


def judge_provider() -> LLMProvider:
    """The commitment judge's provider: the same route as the Characters, on CONSEQUENCE_JUDGE_MODEL when set.

    The id follows the route: OpenRouter ids (`anthropic/claude-haiku-5.5`) with only OPENROUTER_API_KEY,
    Anthropic's own (`claude-haiku-5-5`) with ANTHROPIC_API_KEY. Unset, the judge uses the Characters' model.
    """
    return _provider(os.environ.get("CONSEQUENCE_JUDGE_MODEL") or None)
