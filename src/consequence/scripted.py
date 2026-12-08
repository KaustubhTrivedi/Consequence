"""Scripted mode: plays a Character's committed script into a Conversation's Transcript, with no LLM or voice.

Each call plays the next exchange (the Participant's line and the Character's reply) and returns the
agreement the script reaches there, if any. A fresh call can skip marked exchanges whose guards fail.
The Transcript records where that call started so it can continue after a restart. Like a live reply, an agreement is only a Proposal: the caller offers it, and
confirming it submits an ordinary Action that is fully validated.
"""

from dataclasses import dataclass

from consequence import conversations
from consequence.engine import (
    ConversationChanged,
    ConversationClosed,
    ConversationView,
    Engine,
    ExchangeRefused,
    TranscriptLine,
)
from consequence.conversations import SYSTEM
from consequence.scenario import PARTICIPANT, Scenario, ScriptedExchange, ScriptedProposal, WorldReader


class NoScript(LookupError):
    """The Conversation's Character has no scripted call."""


class ScriptExhausted(Exception):
    """Every exchange of the script has been played."""


class ScriptDiverged(Exception):
    """The Transcript holds lines the script didn't write, so its position can't be read from it any more."""


class ScriptOutdated(Exception):
    """The next exchange's lines state facts the world no longer holds, so they can't be said."""


class _SkipOpeningExchange(Exception):
    """The opening exchange is stale and the Scenario allows starting later."""


@dataclass(frozen=True)
class ScriptedStep:
    participant: str
    reply: str
    proposal: ScriptedProposal | None
    # Who performs the agreement: the call's Character for its own Action type, the Participant for a
    # concession (a Participant Action type). None when the exchange reaches no agreement.
    actor: str | None
    # How many exchanges of the script are left after this one.
    remaining: int
    # The Transcript's length once this exchange joined it: orders the offers of concurrent exchanges.
    generation: int


def play_next(
    engine: Engine, conversation_id: str, track_agreement: bool = False, snapshot: ConversationView | None = None,
) -> ScriptedStep:
    """Play the Conversation's next scripted exchange into its Transcript.

    With `track_agreement`, a reply that reaches an agreement is saved as "offered", and the engine saves on it
    whether a confirmed submit of that offer was carried out (aa8.18), so the affirmative line is never shown as
    accepted when it wasn't. The demo store's build plays without it and submits directly.

    Once a call starts its script, an outdated exchange stops playback. A fresh call may skip marked exchanges.
    `snapshot` is the call as the caller already read it, to decide from: the exchange is saved only if the Transcript
    is still exactly that long. With `track_agreement`, it refuses (ConversationChanged) while the snapshot's last
    agreement is unsettled (`pending_offer`): that agreement is offered again, never skipped.

    Raises UnknownConversation, ConversationClosed, NoScript, ScriptExhausted, ScriptDiverged, ScriptOutdated, or
    ConversationChanged if another line got in first.
    """
    conversation = snapshot if snapshot is not None else engine.conversation(conversation_id)
    if conversation.status != "open":
        raise ConversationClosed(f"conversation {conversation_id} is {conversation.status}")
    spec = conversations.character(engine.scenario, conversation.character)
    script = spec.script
    if not script:
        raise NoScript(f"{conversation.character} has no scripted call")
    if track_agreement and pending_offer(engine.scenario, conversation) is not None:
        raise ConversationChanged(f"an agreement offered in conversation {conversation_id} is still unsettled")
    spoken = [line for line in conversation.transcript if line.speaker != SYSTEM]
    next_index = _position(conversation, script)
    if next_index >= len(script):
        raise ScriptExhausted(f"the script of conversation {conversation_id} has been played in full")
    # Only skip marked opening exchanges, and check each guard in the same writer job as its append.
    for index in range(next_index, len(script)):
        step = script[index]
        skip = step.skip_if_outdated_at_start if not spoken and index < len(script) - 1 else None

        def guard(world: WorldReader) -> str | None:
            reason = step.outdated(world) if step.outdated else None
            if reason and skip and skip(world):
                raise _SkipOpeningExchange
            return reason

        try:
            engine.append_exchange(
                conversation_id,
                [
                    TranscriptLine(PARTICIPANT, step.participant, script_index=index if not spoken and index else None),
                    TranscriptLine(
                        conversation.character, step.character,
                        "offered" if track_agreement and step.proposal is not None else None,
                    ),
                ],
                after=len(conversation.transcript),
                guard=guard if step.outdated else None,
                activation=conversation.activation,
            )
        except _SkipOpeningExchange:
            continue
        except ExchangeRefused as why:
            raise ScriptOutdated(f"the scripted call can't go on: {why}") from why
        else:
            break
    actor = None
    if step.proposal is not None:
        # Registration checked that a type the Character may not perform is an in-scope concession.
        actor = conversation.character if step.proposal.type in spec.action_types else PARTICIPANT
    return ScriptedStep(
        step.participant, step.character, step.proposal, actor, len(script) - index - 1,
        len(conversation.transcript) + 2,
    )


def _position(conversation: ConversationView, script: tuple[ScriptedExchange, ...]) -> int:
    """The index of the script's next exchange, read from the Transcript. Raises ScriptDiverged if the Transcript
    holds lines the script didn't write."""
    spoken = [line for line in conversation.transcript if line.speaker != SYSTEM]
    played = conversations.exchanges(conversation)
    start = (spoken[0].script_index or 0) if spoken else 0
    wrote = [
        (speaker, text)
        for step in script[start:start + played]
        for speaker, text in ((PARTICIPANT, step.participant), (conversation.character, step.character))
    ]
    if [(line.speaker, line.text) for line in spoken] != wrote:
        raise ScriptDiverged(
            f"conversation {conversation.id} has lines the script didn't write, so scripted mode can't continue it"
        )
    return start + played


def pending_offer(scenario: Scenario, conversation: ConversationView) -> ScriptedStep | None:
    """The scripted agreement the call offered last and nobody carried out, to offer again rather than skip: the
    Transcript's last line is the Character's scripted offering line, still "offered" (no confirmed submit settled it,
    accepted or refused). That happens when the call was put on hold between the exchange and its confirmation, or a
    confirmation was lost. None otherwise, or if the call isn't open or has left its script.

    The step's `generation` is the Transcript's length now: nothing is said, so an offer made at it stays current."""
    if conversation.status != "open" or not conversation.transcript:
        return None
    last = conversation.transcript[-1]
    if last.speaker != conversation.character or last.agreement != "offered":
        return None
    spec = conversations.character(scenario, conversation.character)
    try:
        index = _position(conversation, spec.script) - 1
    except ScriptDiverged:
        return None
    if index < 0 or index >= len(spec.script) or spec.script[index].proposal is None:
        return None
    step = spec.script[index]
    assert step.proposal is not None
    actor = conversation.character if step.proposal.type in spec.action_types else PARTICIPANT
    return ScriptedStep(
        step.participant, step.character, step.proposal, actor, len(spec.script) - index - 1,
        len(conversation.transcript),
    )
