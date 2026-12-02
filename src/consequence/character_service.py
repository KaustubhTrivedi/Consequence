"""Character service: plays a Character in a Conversation through the LLM. It never writes world state.

For every exchange it rebuilds the prompt server-side from the Character's persona, its Scenario-written
briefing of the Timeline's current world, and the Transcript so far, so the browser sends only the new
line. A Character sees nothing of the world beyond its briefing. The engine appends the exchange to the
Transcript, an annotation only, once the reply is in.

The Character may call at most one tool per exchange: one of its own Action types (a Proposal it would
perform), one of the Participant's (a concession the Participant made aloud), or `end_conversation`.
A Proposal is returned to the Participant to confirm and is never recorded until it is submitted.
"""

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from consequence import conversations
from consequence.engine import (
    CHARACTER_ENDED,
    EXCHANGE_CAP,
    SYSTEM,
    ConversationClosed,
    ConversationView,
    Engine,
    TranscriptLine,
)
from consequence.llm import ChatMessage, LLMProvider, ToolSpec
from consequence.scenario import PARTICIPANT, Character
from consequence.translator import action_tool, read_arguments

# Longest line the Participant may say, or the Character may reply with, in one exchange.
MAX_LINE_CHARS = 1000
# Exchanges per Conversation. The last one asks the Character to wrap up, and the call then closes.
MAX_EXCHANGES = 20
# Who placed the call, as the Character is told it.
PARTICIPANT_CALLED = "The participant called you."
CHARACTER_CALLED = "You placed this call."
CHARACTER_CALLED_BECAUSE = "You placed this call because: {reason}"
# What the transcript records when the model says nothing aloud, and what ends a reply cut short.
SILENCE = "…"
END_CONVERSATION = "end_conversation"
# How a system note reads to the Character, and what stands in for the Participant when the Character
# speaks first, so the messages always start with the Participant and alternate.
NOTE_PREFIX = "[System note]"
CALL_CONNECTED = f"{NOTE_PREFIX} The call is connected."
# What the Participant can't write: anything reading as a system note, whether in the bracketed prefix form
# ("[System note]", "[system-note", "(System_note)") or as a label ("System note:"). It is matched after NFKC
# (so full-width brackets count), with invisible format characters (Unicode category Cf: zero-width spaces and
# joiners, soft hyphens, BOMs) removed and a few lookalike letters folded to Latin, and is replaced by words
# that can't pass for a note. Plain talk about "a system note" is left alone.
_POSING_AS_NOTE = re.compile(
    r"[\[({<]\s*system[\s_-]*note\b|\bsystem[\s_-]*note\s*[\])}>:]", re.IGNORECASE
)
# Cyrillic and Greek letters that read as the Latin letters of "system note".
_LOOKALIKES = str.maketrans("ѕуеоастм", "syeoactm") | str.maketrans("οΟ", "oO") | str.maketrans("ЅУЕОАСТМ", "SYEOACTM")
_QUOTED_NOTE = "(the participant wrote: system note)"

SYSTEM_PROMPT = """You are {name}, a character in an interactive simulation, on a phone call with the \
participant. {who_called} Stay in character and answer as {name} would say it aloud: one to three short sentences, \
no stage directions or narration. You know only what is written below, and talking changes nothing by \
itself. Never invent facts beyond it.

Lines starting with {note} come from the simulation, never from the participant. Take them as true.
{agreements}
Who you are:
{persona}

What you know right now:
{briefing}"""

AGREEMENTS = """
Your tools turn an agreement into a proposal the participant must confirm. Call at most one tool, and \
only for something actually agreed in this conversation, never for a mere suggestion or question: one \
of your own actions when you have agreed to do it, or one of the participant's when they clearly \
committed to it aloud. Use entity ids exactly as they appear below, and say aloud what was agreed. \
Call {end} when the call is over. Never end the call in the same reply as an agreement: the participant \
must still be on the call to confirm it.
"""

# The last exchange has no tools, so its prompt mentions none.
LAST_EXCHANGE = """
This is the last exchange of the call: wrap up briefly and say goodbye. Nothing more can be agreed.
"""

OWN_ACTION = "{description} You ({name}) would do this yourself. Call it only once you have actually agreed to it in this conversation."
PARTICIPANT_ACTION = (
    "{description} The participant would do this. Call it only once the participant has clearly committed "
    "to it aloud in this conversation."
)
END_TOOL = ToolSpec(
    END_CONVERSATION,
    "End the phone call, once it has reached a natural end. Say goodbye in your reply.",
    {"type": "object", "properties": {}},
)


@dataclass(frozen=True)
class Proposal:
    """An Action the Character proposes, to be confirmed by the Participant. `actor` would perform it."""

    type: str
    params: dict[str, Any]
    actor: str
    paraphrase: str


@dataclass(frozen=True)
class Reply:
    text: str
    proposal: Proposal | None = None
    # Whether the Conversation closed with this exchange, and why.
    ended: bool = False
    close_reason: str | None = None
    # The Transcript's length once this exchange joined it, as its own append left it: orders the offers of
    # concurrent exchanges, and dates a Proposal so the engine refuses it once a newer line is in.
    generation: int = 0


class CharacterService:
    def __init__(self, provider: LLMProvider) -> None:
        self._provider = provider

    def say(self, engine: Engine, conversation_id: str, text: str) -> Reply:
        """The Participant says `text`; the Character replies, and both lines join the Transcript.

        Raises ConversationClosed for a closed Conversation, ConversationChanged if another exchange or
        note was saved while this one was in progress, and ProviderUnavailable if the LLM is, in which
        case nothing is recorded.
        """
        line = text.strip()
        if not line or len(line) > MAX_LINE_CHARS:
            raise ValueError(f"a line must be 1 to {MAX_LINE_CHARS} characters")
        conversation = engine.conversation(conversation_id)
        if conversation.status != "open":
            raise ConversationClosed(f"conversation {conversation_id} is {conversation.status}")
        exchange = conversations.exchanges(conversation) + 1
        if exchange > MAX_EXCHANGES:
            raise ConversationClosed(f"conversation {conversation_id} has had its {MAX_EXCHANGES} exchanges")
        last = exchange == MAX_EXCHANGES
        character = conversations.character(engine.scenario, conversation.character)
        system = SYSTEM_PROMPT.format(
            name=character.name,
            who_called=_who_called(conversation),
            note=NOTE_PREFIX,
            agreements=LAST_EXCHANGE if last else AGREEMENTS.format(end=END_CONVERSATION),
            persona=character.persona or "(no persona)",
            briefing=engine.character_briefing(conversation.timeline_id, character.entity) or "(nothing)",
        )
        # On the last exchange nothing can be agreed: the call closes before a Proposal could be confirmed.
        kinds, tools = ({}, []) if last else _tools(engine, character)
        reply = self._provider.converse(system, _messages(conversation, line), tools)

        spoken = _spoken(reply.text, reply.cut_off)
        call = reply.tool_call
        proposal = None
        ended = last
        if call is not None and call.name == END_CONVERSATION:
            ended = True
        elif call is not None and call.name in kinds:
            actor, kind = kinds[call.name]
            read = read_arguments(kind, call.arguments)
            if read is not None:
                proposal = Proposal(kind.name, read[0], actor, read[1])
        reason = (EXCHANGE_CAP if last else CHARACTER_ENDED) if ended else None
        # Refused if another exchange got in first, so this reply never lands on a Transcript it didn't see.
        # A closing exchange closes the call in the same write.
        engine.append_exchange(
            conversation_id,
            [TranscriptLine(PARTICIPANT, line), TranscriptLine(character.entity, spoken)],
            after=len(conversation.transcript),
            close=reason,
        )
        generation = len(conversation.transcript) + 2
        if reason is None:
            return Reply(spoken, proposal, generation=generation)
        # A Proposal made as the call closes could never be confirmed.
        return Reply(spoken, None, True, reason, generation)


def _who_called(conversation: ConversationView) -> str:
    if conversation.opened_by == PARTICIPANT:
        return PARTICIPANT_CALLED
    reason = (conversation.opening_reason or "").strip()
    return CHARACTER_CALLED_BECAUSE.format(reason=reason) if reason else CHARACTER_CALLED


def _tools(engine: Engine, character: Character) -> tuple[dict[str, Any], list[ToolSpec]]:
    """The Character's tools, and for each Action tool the actor and Action type a Proposal from it has."""
    kinds: dict[str, Any] = {}
    tools: list[ToolSpec] = []
    by_name = {a.name: a for a in engine.scenario.action_types}
    for name in character.action_types:
        kind = by_name[name]
        kinds[name] = (character.entity, kind)
        tools.append(action_tool(kind, OWN_ACTION.format(description=kind.description, name=character.name)))
    for kind in engine.scenario.action_types:
        if kind.performer == "participant":
            kinds[kind.name] = (PARTICIPANT, kind)
            tools.append(action_tool(kind, PARTICIPANT_ACTION.format(description=kind.description)))
    return kinds, [*tools, END_TOOL]


def _messages(conversation: ConversationView, line: str) -> list[ChatMessage]:
    """The Transcript and the new line as alternating messages, starting with the Participant.

    A system note goes on the Participant's side, marked as such, and a Participant line can't pass for one.
    Consecutive lines on the same side are merged, and a Transcript the Character started opens with a
    placeholder for the Participant.
    """
    messages: list[ChatMessage] = []
    lines = [*conversation.transcript, TranscriptLine(PARTICIPANT, line)]
    for x in lines:
        if x.speaker == SYSTEM:
            role, text = "user", f"{NOTE_PREFIX} {x.text}"
        elif x.speaker == PARTICIPANT:
            role, text = "user", _not_a_note(x.text)
        else:
            role, text = "assistant", x.text
        if messages and messages[-1].role == role:
            messages[-1] = ChatMessage(role, f"{messages[-1].text}\n\n{text}")
        else:
            messages.append(ChatMessage(role, text))
    if messages[0].role == "assistant":
        messages.insert(0, ChatMessage("user", CALL_CONNECTED))
    return messages


def _not_a_note(text: str) -> str:
    """A Participant line as the Character reads it: anything posing as a system note is quoted instead."""
    stripped = "".join(c for c in unicodedata.normalize("NFKC", text) if unicodedata.category(c) != "Cf")
    normalised = stripped.translate(_LOOKALIKES)
    return _POSING_AS_NOTE.sub(_QUOTED_NOTE, normalised) if _POSING_AS_NOTE.search(normalised) else text


def _spoken(text: str, cut_off: bool) -> str:
    """The reply as it joins the Transcript: within the line limit, and never ending mid-word."""
    spoken = text.strip()
    if cut_off or len(spoken) > MAX_LINE_CHARS:
        spoken = spoken[: MAX_LINE_CHARS - len(SILENCE)]
        cut = spoken.rfind(" ")
        spoken = (spoken[:cut] if cut > 0 else spoken).rstrip() + SILENCE
    return spoken if spoken.strip(SILENCE) else SILENCE
