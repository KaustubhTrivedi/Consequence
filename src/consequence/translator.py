"""Translator: free text in, a proposed Action out. It never submits and never writes.

The proposal still goes through the Engine's full validation when the Participant confirms it.
"""

from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from consequence.engine import Engine
from consequence.llm import LLMProvider, TextReply, ToolSpec
from consequence.scenario import ActionType

PARAPHRASE = "paraphrase"
# Longest free-text decision the Translator will read.
MAX_INPUT_CHARS = 1000
REPHRASE = "I couldn't turn that into one of the available actions. Please rephrase."

SYSTEM_PROMPT = """You translate a participant's plain-language decision into exactly one action \
in a simulation. Each tool is an action the participant may attempt. Call at most one tool, \
using entity ids exactly as they appear in the world summary, and put a one-sentence \
restatement of what you understood in `paraphrase`. You only propose: the simulation decides \
whether the action is allowed. If the text doesn't clearly describe one available action, \
call no tool and reply briefly asking the participant to rephrase.

Current world:
{world}"""


@dataclass(frozen=True)
class Proposal:
    type: str
    params: dict[str, Any]
    paraphrase: str


@dataclass(frozen=True)
class CannotMap:
    message: str


class Translator:
    def __init__(self, provider: LLMProvider) -> None:
        self._provider = provider

    def translate(self, engine: Engine, timeline_id: str, text: str) -> Proposal | CannotMap:
        # The Participant's own Action types: a Character's are only ever proposed in a Conversation.
        offered = [a for a in engine.scenario.action_types if a.performer == "participant"]
        kinds = {a.name: a for a in offered}
        tools = [action_tool(a) for a in offered]
        system = SYSTEM_PROMPT.format(world=_world_summary(engine, timeline_id))

        reply = self._provider.complete(system, text, tools)

        if isinstance(reply, TextReply):
            return CannotMap(reply.text.strip() or REPHRASE)
        kind = kinds.get(reply.name)
        read = read_arguments(kind, reply.arguments) if kind is not None else None
        if read is None:
            return CannotMap(REPHRASE)
        return Proposal(kind.name, *read)


def read_arguments(kind: ActionType, arguments: dict[str, Any]) -> tuple[dict[str, Any], str] | None:
    """A tool call's validated parameters and paraphrase for Action type `kind`, or None if they're invalid."""
    arguments = dict(arguments)
    paraphrase = str(arguments.pop(PARAPHRASE, "") or "").strip() or kind.description
    try:
        return kind.params.model_validate(arguments).model_dump(mode="json"), paraphrase
    except ValidationError:
        return None


def action_tool(kind: ActionType, description: str | None = None) -> ToolSpec:
    """The tool an LLM calls to propose Action type `kind`: its params' schema plus a paraphrase."""
    schema = kind.params.model_json_schema()
    schema["properties"] = {
        **schema.get("properties", {}),
        PARAPHRASE: {"type": "string", "description": "One sentence restating the decision."},
    }
    schema["required"] = [*schema.get("required", []), PARAPHRASE]
    return ToolSpec(kind.name, description or kind.description, schema)


def _world_summary(engine: Engine, timeline_id: str) -> str:
    """Domain-independent: every entity grouped by label, with its properties."""
    world = engine.world_view(timeline_id)
    by_label: dict[str, list[str]] = {}
    for e in world.entities:
        props = ", ".join(f"{k}={v!r}" for k, v in sorted(e.props.items()))
        by_label.setdefault(e.label, []).append(f"- {e.id}: {props}")
    return "\n".join(f"{label}:\n" + "\n".join(lines) for label, lines in sorted(by_label.items()))
