"""Scripted mode: plays a Character's committed script into a Conversation's Transcript, with no LLM or voice.

Each call plays the next exchange (the Participant's line and the Character's reply) and returns the
agreement the script reaches there, if any. Where the script stands is read from the Transcript, so it
needs no state of its own. Like a live reply, an agreement is only a Proposal: the caller offers it, and
confirming it submits an ordinary Action that is fully validated.
"""

from dataclasses import dataclass

from consequence import conversations
from consequence.engine import ConversationClosed, Engine, ExchangeRefused, TranscriptLine
from consequence.conversations import SYSTEM
from consequence.scenario import PARTICIPANT, ScriptedProposal


class NoScript(LookupError):
    """The Conversation's Character has no scripted call."""


class ScriptExhausted(Exception):
    """Every exchange of the script has been played."""


class ScriptDiverged(Exception):
    """The Transcript holds lines the script didn't write, so its position can't be read from it any more."""


class ScriptOutdated(Exception):
    """The next exchange's lines state facts the world no longer holds, so they can't be said."""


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


def play_next(engine: Engine, conversation_id: str, track_agreement: bool = False) -> ScriptedStep:
    """Play the Conversation's next scripted exchange into its Transcript.

    With `track_agreement`, a reply that reaches an agreement is saved as "offered", and the engine saves on it
    whether a confirmed submit of that offer was carried out (aa8.18), so the affirmative line is never shown as
    accepted when it wasn't. The demo store's build plays without it and submits directly.

    Raises UnknownConversation, ConversationClosed (not open), NoScript, ScriptExhausted, ScriptDiverged,
    ScriptOutdated if the exchange's lines no longer fit the world (nothing is played), and ConversationChanged if
    another line got in first.
    """
    conversation = engine.conversation(conversation_id)
    if conversation.status != "open":
        raise ConversationClosed(f"conversation {conversation_id} is {conversation.status}")
    spec = conversations.character(engine.scenario, conversation.character)
    script = spec.script
    if not script:
        raise NoScript(f"{conversation.character} has no scripted call")
    played = conversations.exchanges(conversation)
    # The position is read from the Transcript, so it must be exactly the script's own lines (the engine's
    # system notes aside). A live exchange would shift it and replay or skip lines.
    spoken = [(x.speaker, x.text) for x in conversation.transcript if x.speaker != SYSTEM]
    wrote = [
        (speaker, text)
        for step in script[:played]
        for speaker, text in ((PARTICIPANT, step.participant), (conversation.character, step.character))
    ]
    if spoken != wrote:
        raise ScriptDiverged(
            f"conversation {conversation_id} has lines the script didn't write, so scripted mode can't continue it"
        )
    if played >= len(script):
        raise ScriptExhausted(f"the script of conversation {conversation_id} has been played in full")
    step = script[played]
    # The guard is checked by the same writer job that saves the exchange, so no Turn can land in between.
    try:
        engine.append_exchange(
            conversation_id,
            [
                TranscriptLine(PARTICIPANT, step.participant),
                TranscriptLine(
                    conversation.character, step.character,
                    "offered" if track_agreement and step.proposal is not None else None,
                ),
            ],
            after=len(conversation.transcript),
            guard=step.outdated,
        )
    except ExchangeRefused as why:
        raise ScriptOutdated(f"the scripted call can't go on: {why}") from why
    actor = None
    if step.proposal is not None:
        # Registration checked that a type the Character may not perform is an in-scope concession.
        actor = conversation.character if step.proposal.type in spec.action_types else PARTICIPANT
    return ScriptedStep(
        step.participant, step.character, step.proposal, actor, len(script) - played - 1,
        len(conversation.transcript) + 2,
    )
