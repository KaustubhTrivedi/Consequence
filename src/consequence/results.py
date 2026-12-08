"""The engine's public results and errors: frozen views of world state and history, and what can go wrong."""

from dataclasses import dataclass, field
from typing import Annotated, Any, Literal

from pydantic import Field


class UnknownTimeline(LookupError):
    """No Timeline has the given id."""


class UnknownRun(LookupError):
    """No Run has the given id."""


class InvalidForkPoint(ValueError):
    """The Turn to fork from does not exist in the Timeline's history."""


class UnknownEvent(LookupError):
    """No Event has the given id."""


class TimelineEnded(RuntimeError):
    """The Timeline's End Condition or turn cap was reached, so it accepts no more Actions."""


class IncomparableTimelines(ValueError):
    """The two Timelines belong to different Runs, so they share no history to compare against."""


class CascadeLimitExceeded(RuntimeError):
    """A Cascade ran past the limit. An engine fault, not a Rejected Action: nothing is persisted."""


class UnknownCharacter(LookupError):
    """No Character of the Scenario speaks for the given entity uid."""


class UnknownConversation(LookupError):
    """No Conversation has the given id."""


class ConversationOpen(RuntimeError):
    """The Participant can't place this call: the Timeline already has a call open (one at a time), or the Character
    already has a live call (ringing, open or on hold)."""

    def __init__(self, timeline_id: str, conversation_id: str) -> None:
        super().__init__(f"timeline {timeline_id} already has conversation {conversation_id} going")
        self.conversation_id = conversation_id


class ConversationClosed(RuntimeError):
    """The Conversation isn't open: it has closed, it is still ringing, or it is on hold. It takes no lines, and
    nothing agreed in it can be confirmed until it is open again."""


class ConversationNotRinging(RuntimeError):
    """Only a ringing Conversation can be answered or declined."""


class ConversationNotHeld(RuntimeError):
    """Only a Conversation on hold can be resumed."""


class ConversationChanged(RuntimeError):
    """The Transcript changed after it was read, so an exchange built on the old one is refused."""


class AgreementSettled(RuntimeError):
    """The scripted agreement a confirmation names was settled already (carried out or refused): never twice."""


class ConversationMismatch(ValueError):
    """An Action submitted through a Conversation it doesn't belong to: another Timeline's, or another Character's."""


@dataclass(frozen=True)
class RunStarted:
    run_id: str
    timeline_id: str


@dataclass(frozen=True)
class EntityView:
    id: str
    label: str
    props: dict[str, Any]


@dataclass(frozen=True)
class RelationshipView:
    id: str
    type: str
    source: str
    target: str


@dataclass(frozen=True)
class WorldView:
    timeline_id: str
    entities: list[EntityView]
    relationships: list[RelationshipView]
    # Turn reflected by these entities and relationships (0 for the initial world).
    turn: int


@dataclass(frozen=True)
class AppliedChange:
    """One recorded change. `set`: a property of `entity`. `link`/`unlink`: a relationship of
    type `property` from `entity` to the uid in `after`/`before`. `create`: a new entity `entity` with the label
    `property` and its initial properties as JSON in `after`."""

    kind: str
    entity: str
    property: str
    before: Any
    after: Any
    relationship_id: str | None = None


@dataclass(frozen=True)
class ChanceOutcome:
    """One seeded chance an Event depended on: its probability, the roll, and whether it came off."""

    label: str
    probability: float
    roll: float
    happened: bool


@dataclass(frozen=True)
class EventReference:
    id: str
    summary: str


@dataclass(frozen=True)
class CascadeEvent:
    id: str
    type: str
    summary: str
    cause: str
    changes: list[AppliedChange]
    # The chance outcomes that decided this Event, in draw order; empty for a deterministic Event.
    chance: list[ChanceOutcome] = field(default_factory=list)
    origin: Annotated[EventReference | None, Field(exclude_if=lambda v: v is None)] = None


@dataclass(frozen=True)
class Accepted:
    turn: int
    action_id: str
    cascade: list[CascadeEvent]
    # Entity uids and relationship ids touched by the Cascade, in causal order.
    highlight: list[str]
    # Simulated time after this Turn, and whether it ended the Timeline (and why).
    sim_time: int
    ended: bool
    end_reason: str | None
    # Who performed the Action: "participant" or a Character's entity uid.
    actor: str
    status: Literal["accepted"] = "accepted"


@dataclass(frozen=True)
class Rejected:
    """An Action the world refused. It is recorded with its reasons and changes nothing else."""

    action_id: str
    reasons: list[str]
    actor: str
    status: Literal["rejected"] = "rejected"


@dataclass(frozen=True)
class ActionRecord:
    """An accepted Action as recorded: its validated type and parameters, who performed it (`actor`:
    "participant" or a Character's entity uid), plus the input it came from."""

    id: str
    type: str
    params: dict[str, Any]
    input_text: str | None
    actor: str
    # The Conversation it was agreed in (AGREED_IN), or None.
    conversation_id: str | None = None


@dataclass(frozen=True)
class RejectedRecord:
    id: str
    type: str
    params: dict[str, Any]
    input_text: str | None
    actor: str
    reasons: list[str]
    # The Conversation it was agreed in (AGREED_IN), or None.
    conversation_id: str | None = None


@dataclass(frozen=True)
class TimelineStatus:
    timeline_id: str
    status: Literal["active", "ended"]
    # Minutes of simulated time elapsed, and the Turns taken so far.
    sim_time: int
    turn: int
    turn_cap: int
    turns_remaining: int
    end_reason: str | None
    run_id: str
    # The Scenario the Timeline plays, by its title.
    scenario: str
    scenario_name: str
    clock_step: int


@dataclass(frozen=True)
class BranchCreated:
    """A new Branch. `timeline_id` is the Branch, `parent_id` the Timeline it was taken from after `at_turn`."""

    run_id: str
    timeline_id: str
    parent_id: str
    at_turn: int


@dataclass(frozen=True)
class TimelineNode:
    """One Timeline in a Run's tree. `parent_id` and `fork_turn` are None for the Run's first Timeline."""

    id: str
    name: str
    parent_id: str | None
    fork_turn: int | None
    status: Literal["active", "ended"]
    turn: int
    end_reason: str | None


@dataclass(frozen=True)
class RunView:
    run_id: str
    scenario: str
    seed: int
    # In creation order: the first Timeline, then each Branch.
    timelines: list[TimelineNode]


@dataclass(frozen=True)
class TurnRecord:
    number: int
    # Simulated time at the end of the Turn.
    sim_time: int
    action: ActionRecord
    cascade: list[CascadeEvent]
    # Rejected Actions attempted after the previous Turn and before this one.
    rejected_before: list[RejectedRecord]
    # Entity uids and relationship ids to light for this Turn's Cascade, in causal order. Relationship ids are
    # this Timeline's own (a Branch's copies for inherited Turns); a link since removed is left out.
    highlight: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class History:
    timeline_id: str
    turns: list[TurnRecord]
    # Rejected Actions attempted after the last Turn.
    rejected_after: list[RejectedRecord]


@dataclass(frozen=True)
class ScoreLine:
    """One Objective's result. `evidence` are Event ids; `highlight` the entity and relationship ids they touched."""

    objective: str
    points: int
    max: int
    explanation: str
    evidence: list[str]
    highlight: list[str]


@dataclass(frozen=True)
class Score:
    """The Timeline's Score by Objective. Provisional while the Timeline is active: not stored, may still change."""

    timeline_id: str
    lines: list[ScoreLine]
    total: int
    max: int
    provisional: bool


@dataclass(frozen=True)
class ScoreDelta:
    """One Objective in both Timelines. `delta` is B minus A."""

    objective: str
    a: int
    b: int
    delta: int
    max: int


@dataclass(frozen=True)
class ScoreDifference:
    """The two Scores side by side. Provisional if either Timeline is still running."""

    total_a: int
    total_b: int
    delta: int
    max: int
    provisional: bool
    lines: list[ScoreDelta]


@dataclass(frozen=True)
class PropertyDifference:
    """An entity property's final value in each Timeline (None where the property is absent)."""

    property: str
    a: Any
    b: Any


@dataclass(frozen=True)
class RelationshipDifference:
    """A relationship one Timeline has more of than the other. `id` is its relationship id in that Timeline."""

    type: str
    source: str
    target: str
    only_in: Literal["a", "b"]
    id: str


@dataclass(frozen=True)
class EntityDifference:
    """An entity whose final properties or relationships differ, with the diverging Events that touched it."""

    id: str
    label: str
    properties: list[PropertyDifference]
    relationships: list[RelationshipDifference]
    events_a: list[str]
    events_b: list[str]


@dataclass(frozen=True)
class DivergingEvent:
    """An Event after the shared Turn that touched an entity ending up different. `entities` are those entities;
    `actor` performed the Action that started its Turn."""

    id: str
    turn: int
    type: str
    summary: str
    entities: list[str]
    highlight: list[str]
    actor: str


@dataclass(frozen=True)
class Comparison:
    """Timeline B against Timeline A: the Score difference first, then the graph difference that explains it."""

    a: str
    b: str
    run_id: str
    # The last Turn the two Timelines share; 0 if they share none (they diverge from the initial world).
    shared_turn: int
    score: ScoreDifference
    entities: list[EntityDifference]
    # Diverging Events in each Timeline, in Turn order.
    events_a: list[DivergingEvent]
    events_b: list[DivergingEvent]
    # Entity ids and (per Timeline) relationship ids to highlight in that Timeline's graph.
    highlight_a: list[str]
    highlight_b: list[str]


@dataclass(frozen=True)
class Explanation:
    event_id: str
    action: ActionRecord
    # Events from the one the Action started down to `event_id`.
    chain: list[CascadeEvent]
    highlight: list[str]



@dataclass(frozen=True)
class TranscriptLine:
    """One line of a Conversation. `speaker` is "participant", the Character's entity uid, or "system" for a
    note from the engine, such as why an agreed Action was refused.

    `agreement` is set only on a scripted Character line that offered an agreement (aa8.18): "offered" until the
    offer is confirmed, then "agreed" or "not_agreed" as the engine decided, saved in the same write that records
    the Action. `refusal` is the refusal's reasons when not agreed. Both are left out of the JSON when unset.
    """

    speaker: str
    text: str
    agreement: Annotated[Literal["offered", "agreed", "not_agreed"] | None, Field(exclude_if=lambda v: v is None)] = None
    refusal: Annotated[str | None, Field(exclude_if=lambda v: v is None)] = None
    script_index: Annotated[int | None, Field(exclude=True)] = None


@dataclass(frozen=True)
class ConversationView:
    """A Conversation between the Participant and one Character, with its Transcript (an annotation only)."""

    id: str
    timeline_id: str
    # The Character's entity uid.
    character: str
    # Who opened it: "participant", or "scenario" through a Character's opening trigger.
    opened_by: str
    # Why the Scenario rang. None for a call the Participant placed.
    opening_reason: str | None
    # A Scenario-opened call rings until it is answered (open), declined or withdrawn (closed). An open call can
    # be put on hold (held) and resumed; several calls can ring or be held at once, but only one is open.
    status: Literal["ringing", "open", "held", "closed"]
    # "answered" once the call connects, "declined" if the Participant refused it, "missed" if the
    # Timeline ended while it rang, "withdrawn" if the caller hung up because its reason passed. None while it rings.
    outcome: str | None
    close_reason: str | None
    # Plain text on what was agreed and what is still open, fixed when the call closed. None while it is going.
    recap: str | None
    # The number of Turns the Timeline had taken when the Conversation opened.
    after_turn: int
    transcript: list[TranscriptLine]
    # How many times the call has been picked up: answered or placed, then each resume from hold. An exchange in
    # flight is saved, or commits, only while the call is still in the activation it began in (server-side only).
    activation: Annotated[int, Field(exclude=True)] = 0


@dataclass(frozen=True)
class CharacterRef:
    """A Character the Participant may call: its entity uid and display name."""

    uid: str
    name: str


@dataclass(frozen=True)
class CharacterAvailability:
    """A Character the Participant may be able to call: `available` is false while a call is open, while this
    Character already has a call ringing or on hold, or once the Timeline has ended, so a client can grey them out."""

    uid: str
    name: str
    available: bool


@dataclass(frozen=True)
class WaitingCharacter:
    """A caller in the queue: a call ringing behind the current one, or a call on hold.

    Each is a stored Conversation, so a caller stays in the queue until the call is answered, declined, withdrawn
    or the Timeline ends, and the Participant can switch to it at any time.
    """

    uid: str
    name: str
    # Why the Scenario rang. None for a call the Participant placed (only a held call can be one).
    opening_reason: str | None
    conversation_id: str = ""
    status: Literal["ringing", "held"] = "ringing"
    # The Turn count since when the caller has waited: when it began to ring, or when it was put on hold.
    since_turn: int = 0
    # How impatient the caller has grown: the Character entity's `impatience` property, the Turns it has spent
    # waiting or on hold so far (0 when the Scenario's callers never grow impatient).
    impatience: int = 0


@dataclass(frozen=True)
class Calls:
    """The Timeline's calls in one read: the current call (the open one, else the first ringing in priority order),
    the other callers ringing behind it, the calls on hold, and every Character with whether they can be called
    now."""

    current: ConversationView | None
    waiting: list[WaitingCharacter]
    reachable: list[CharacterAvailability]
    held: list[WaitingCharacter] = field(default_factory=list)
    # The Turn count the calls were read at, so a client can pair them with a world read at the same Turn.
    turn: int = 0


def highlight(
    events: list[CascadeEvent], current_relationships: dict[tuple[str, str, str], str] | None = None
) -> list[str]:
    """Entity uids and relationship ids touched by `events`, in causal order, without repeats.

    A link's relationship id is the one recorded with the change, unless `current_relationships` (a
    Timeline's relationship ids by (type, source, target)) is given: then it is that Timeline's own
    relationship, and left out when the Timeline no longer has it.
    """
    ids_seen: list[str] = []
    for event in events:
        for c in event.changes:
            if c.kind in ("set", "create"):
                ids = [c.entity]
            elif c.kind == "link":
                rel = (
                    c.relationship_id
                    if current_relationships is None
                    else current_relationships.get((c.property, c.entity, c.after))
                )
                ids = [c.entity, rel, c.after]
            else:
                ids = [c.entity, c.before]
            ids_seen.extend(i for i in ids if i is not None and i not in ids_seen)
    return ids_seen


def touched(event: CascadeEvent) -> list[str]:
    """Entity uids an Event's changes affected, in order of first appearance."""
    uids: list[str] = []
    for c in event.changes:
        ends = [c.entity] if c.kind in ("set", "create") else [c.entity, c.after if c.kind == "link" else c.before]
        uids.extend(u for u in ends if u not in uids)
    return uids
