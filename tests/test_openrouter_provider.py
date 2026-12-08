"""OpenRouter route for the LLM provider: chat completions over a mocked transport, never the network."""

import json

import httpx2
import pytest

from consequence.llm import (
    CLAUDE_MODEL,
    ChatMessage,
    ChatReply,
    ClaudeProvider,
    OpenRouterProvider,
    ProviderUnavailable,
    TextReply,
    ToolCall,
    ToolSpec,
    default_provider,
    judge_provider,
)

KEY = "sk-or-test-secret"
TOOL = ToolSpec("accept_room_change", "Accept a room.", {"type": "object", "properties": {"room": {"type": "string"}}})


def provider(handler, key=KEY, model="anthropic/claude-sonnet-5.5"):
    seen = []

    def record(request):
        seen.append(request)
        return handler(request)

    transport = httpx2.MockTransport(record)
    return OpenRouterProvider(model=model, api_key=key, client=httpx2.Client(transport=transport)), seen


def completion(message, finish_reason="stop"):
    return httpx2.Response(200, json={"choices": [{"message": message, "finish_reason": finish_reason}]})


def test_a_conversation_is_sent_as_chat_completions_with_tools_and_returns_text_and_one_tool_call():
    reply = {
        "role": "assistant",
        "content": "Suite 501 works for us.",
        "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "accept_room_change", "arguments": '{"room": "room-501"}'}}
        ],
    }
    llm, seen = provider(lambda _: completion(reply, "tool_calls"))

    result = llm.converse("You are the lead.", [ChatMessage("user", "Can you take the suite?")], [TOOL])

    assert result == ChatReply("Suite 501 works for us.", ToolCall("accept_room_change", {"room": "room-501"}))
    [request] = seen
    assert str(request.url) == "https://openrouter.ai/api/v1/chat/completions"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    body = json.loads(request.content)
    assert body["model"] == "anthropic/claude-sonnet-5.5"
    assert body["messages"] == [
        {"role": "system", "content": "You are the lead."},
        {"role": "user", "content": "Can you take the suite?"},
    ]
    assert body["tools"] == [
        {"type": "function", "function": {"name": TOOL.name, "description": TOOL.description, "parameters": TOOL.input_schema}}
    ]
    assert body["tool_choice"] == "auto"
    assert body["parallel_tool_calls"] is False
    assert body["max_tokens"] > 0


def test_no_tools_means_no_tool_fields():
    llm, seen = provider(lambda _: completion({"role": "assistant", "content": "Hello."}))

    assert llm.converse("s", [ChatMessage("user", "Hi")], []) == ChatReply("Hello.")
    body = json.loads(seen[0].content)
    assert "tools" not in body and "tool_choice" not in body


def test_the_translator_gets_a_tool_call_or_text():
    call = {"role": "assistant", "content": None, "tool_calls": [
        {"id": "c", "type": "function", "function": {"name": "accept_room_change", "arguments": "{}"}}
    ]}
    llm, _ = provider(lambda _: completion(call, "tool_calls"))
    assert llm.complete("s", "move them", [TOOL]) == ToolCall("accept_room_change", {})

    llm, _ = provider(lambda _: completion({"role": "assistant", "content": "Please rephrase."}))
    assert llm.complete("s", "??", [TOOL]) == TextReply("Please rephrase.")


def test_a_reply_cut_off_at_the_length_limit_drops_its_tool_call():
    reply = {"role": "assistant", "content": "We would like the su", "tool_calls": [
        {"id": "c", "type": "function", "function": {"name": "accept_room_change", "arguments": '{"room": "ro'}}
    ]}
    llm, _ = provider(lambda _: completion(reply, "length"))

    assert llm.converse("s", [ChatMessage("user", "Hi")], [TOOL]) == ChatReply("We would like the su", None, cut_off=True)


def test_unparseable_tool_arguments_give_no_tool_call():
    reply = {"role": "assistant", "content": "Fine.", "tool_calls": [
        {"id": "c", "type": "function", "function": {"name": "accept_room_change", "arguments": "not json"}}
    ]}
    llm, _ = provider(lambda _: completion(reply, "tool_calls"))

    assert llm.converse("s", [ChatMessage("user", "Hi")], [TOOL]) == ChatReply("Fine.")


@pytest.mark.parametrize(
    "response",
    [
        httpx2.Response(401, json={"error": {"code": 401, "message": f"bad key {KEY}"}}),
        httpx2.Response(502, text=f"upstream {KEY}"),
        httpx2.Response(200, json={"error": {"code": 429, "message": f"rate limited {KEY}"}}),
        httpx2.Response(200, json={"choices": [{"message": {}, "finish_reason": "error",
                                                "error": {"code": 500, "message": KEY}}]}),
        httpx2.Response(200, text="not json"),
    ],
)
def test_failures_are_provider_unavailable_and_never_echo_the_key(response):
    llm, _ = provider(lambda _: response)

    with pytest.raises(ProviderUnavailable) as err:
        llm.converse("s", [ChatMessage("user", "Hi")], [])
    assert KEY not in str(err.value)


def test_a_network_failure_is_provider_unavailable():
    def fail(request):
        raise httpx2.ConnectError("down", request=request)

    llm, _ = provider(fail)
    with pytest.raises(ProviderUnavailable):
        llm.complete("s", "hi", [])


def test_without_a_key_it_is_unavailable(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    llm = OpenRouterProvider()

    assert not llm.available
    with pytest.raises(ProviderUnavailable):
        llm.complete("s", "hi", [])


def test_the_default_provider_prefers_anthropic_then_openrouter(monkeypatch):
    monkeypatch.delenv("CONSEQUENCE_LLM_MODEL", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a")
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    assert isinstance(default_provider(), ClaudeProvider)

    monkeypatch.delenv("ANTHROPIC_API_KEY")
    chosen = default_provider()
    assert isinstance(chosen, OpenRouterProvider)
    assert chosen.available
    assert chosen.model == "anthropic/claude-sonnet-5.5"

    monkeypatch.setenv("CONSEQUENCE_LLM_MODEL", "anthropic/claude-haiku-5.5")
    assert default_provider().model == "anthropic/claude-haiku-5.5"

    monkeypatch.delenv("OPENROUTER_API_KEY")
    assert isinstance(default_provider(), ClaudeProvider)


def test_the_claude_client_never_retries_so_each_metered_call_is_one_upstream_request(monkeypatch):
    # Usage limits count one call per request; SDK retries would spend more than was counted.
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    attempts = []

    def fail(request):
        attempts.append(request)
        return httpx2.Response(529, json={"type": "error", "error": {"type": "overloaded_error", "message": "x"}})

    llm = ClaudeProvider()
    client = llm._get_client()
    assert client.max_retries == 0
    llm._client = client.with_options(http_client=httpx2.Client(transport=httpx2.MockTransport(fail)))
    with pytest.raises(ProviderUnavailable):
        llm.complete("s", "hi", [])
    assert len(attempts) == 1


def test_the_judge_provider_falls_back_to_the_characters_model_when_unset(monkeypatch):
    monkeypatch.delenv("CONSEQUENCE_JUDGE_MODEL", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    monkeypatch.setenv("CONSEQUENCE_LLM_MODEL", "anthropic/claude-opus-5.5")
    assert judge_provider().model == "anthropic/claude-opus-5.5"

    monkeypatch.setenv("CONSEQUENCE_JUDGE_MODEL", "")
    assert judge_provider().model == "anthropic/claude-opus-5.5"

    monkeypatch.setenv("ANTHROPIC_API_KEY", "a")
    assert isinstance(judge_provider(), ClaudeProvider)
    assert judge_provider()._model == CLAUDE_MODEL


def test_the_judge_model_is_its_own_setting_on_both_routes(monkeypatch):
    monkeypatch.setenv("CONSEQUENCE_LLM_MODEL", "anthropic/claude-sonnet-5.5")
    monkeypatch.setenv("CONSEQUENCE_JUDGE_MODEL", "anthropic/claude-haiku-5.5")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    assert judge_provider().model == "anthropic/claude-haiku-5.5"
    assert default_provider().model == "anthropic/claude-sonnet-5.5"

    # Direct Anthropic keys take Anthropic's own id format, not OpenRouter's.
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a")
    monkeypatch.setenv("CONSEQUENCE_JUDGE_MODEL", "claude-haiku-5-5")
    chosen = judge_provider()
    assert isinstance(chosen, ClaudeProvider)
    assert chosen._model == "claude-haiku-5-5"
    assert default_provider()._model == CLAUDE_MODEL
