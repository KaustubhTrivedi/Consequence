"""The contract a Scenario implements. The engine knows nothing beyond it."""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Protocol

from pydantic import BaseModel

if TYPE_CHECKING:
    from consequence.results import EventReference, History


@dataclass(frozen=True)
class EntitySpec:
    """One world entity. `uid` is stable across Timelines; `label` names its kind."""

    uid: str
    label: str
    props: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RelationshipSpec:
    type: str
    source: str
    target: str


@dataclass(frozen=True)
class World:
    entities: list[EntitySpec]
    relationships: list[RelationshipSpec]


@dataclass(frozen=True)
class SetProperty:
    """Change: set one property of an entity."""

    entity: str
    property: str
    value: Any


@dataclass(frozen=True)
class Link:
    """Change: create a relationship between two entities."""

    type: str
    source: str
    target: str


@dataclass(frozen=True)
class Unlink:
    """Change: remove the relationship of this type between two entities."""

    type: str
    source: str
    target: str


@dataclass(frozen=True)
class CreateEntity:
    """Change: add a new entity to the Timeline's world, such as a promise made or a post published mid-Run.

    Its uid must not exist in the Timeline yet. A Branch forked before the creating Turn doesn't have it.
    """

    uid: str
    label: str
    props: dict[str, Any] = field(default_factory=dict)


Change = SetProperty | Link | Unlink | CreateEntity


@dataclass(frozen=True)
class EventSpec:
    """An Event an effect or Rule proposes. The engine applies its changes and records it.

    `summary` is the human-readable explanation. `data` carries details for
    Rules that react to this Event; it is not stored in the graph.
    """

    type: str
    summary: str
    changes: list[Change] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)
    # An earlier Event the current Cascade depends on, alongside its immediate cause.
    origin: "EventReference | None" = None


# The Event the engine emits at the end of every accepted Turn's Cascade. Rules react to it
# like any other Event; its data carries `sim_time` (the new time) and `step`.
CLOCK_ADVANCED = "clock_advanced"

# The Event the engine records on every accepted Turn for each caller still waiting in the call queue (a call
# ringing behind the current one, or on hold), when the Scenario's callers grow impatient. It follows the clock Event
# (its cause), raises the Character entity's IMPATIENCE property by one, links to the waiting Conversation with
# KEPT_WAITING, and Rules react to it like any other Event. Its data carries `character`, `conversation`, `status`
# ("ringing" or "held") and `impatience` (the new value).
CALLER_WAITING = "caller_waiting"
# The Character entity property the engine counts a caller's impatience in: the Turns it has spent waiting or on hold.
IMPATIENCE = "impatience"

# The Event the engine records when an effect or Rule drew a chance but returned no Event, so a
# draw that didn't come off is still visible. It carries the Chance Outcomes and changes nothing.
CHANCE_RESOLVED = "chance_resolved"


class WorldReader(Protocol):
    """Read-only view of one Timeline's world. Scenarios change the world only by returning Events."""

    # Simulated time, in minutes since the Timeline began: the time before the Turn's clock
    # advances, and the new time once the engine has advanced it.
    sim_time: int
    # Who performs the Turn's Action: PARTICIPANT or a Character's entity uid. Rules see the actor
    # of the Action that started the Turn. Outside a Turn (suggestions, Objectives) it is PARTICIPANT.
    actor: str
    # The Conversation the Turn's Action was agreed in, or None (an Action outside a call, or outside a Turn).
    conversation: str | None

    def entity(self, uid: str) -> dict[str, Any] | None: ...

    def entities(self, label: str) -> dict[str, dict[str, Any]]:
        """All entities with this label, by uid, in uid order."""
        ...

    def related(self, uid: str, rel_type: str, *, incoming: bool = False) -> list[str]:
        """Uids at the other end of `rel_type` relationships, in uid order."""
        ...

    def query(self, cypher: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """Run a read-only Cypher query over the store. `$t` is bound to this Timeline's id, so a Scenario scopes its
        entity matches with `{timeline_id: $t}`. Queries that write are refused: Scenarios change the world only by
        returning Events, so every change stays recorded and traceable."""
        ...

    def latest_event(self, event_type: str, affected: str) -> "EventReference | None":
        """Find the latest matching Event in this Timeline's history, including inherited Turns."""
        ...

    def chance(self, probability: float, label: str) -> bool:
        """True with this probability, rolled from the Turn's seeded RNG (the only source of randomness).

        The probability and roll are recorded on the first Event the same effect or Rule call
        returns, or on a `chance_resolved` Event if it returns none. Only available inside
        effects and Rules: preconditions, the End Condition and suggestions raise an error.
        """
        ...


def _no_preconditions(world: WorldReader, params: Any) -> list[str]:
    return []


def _no_limits(world: WorldReader, action_type: str, params: dict[str, Any]) -> list[str]:
    return []


# The actor of every Action the Participant submits. Characters act under their entity uid.
PARTICIPANT = "participant"

Performer = Literal["participant", "character"]


@dataclass(frozen=True)
class ActionType:
    """A kind of Action. `params` doubles as the schema the LLM sees as a tool."""

    name: str
    description: str
    params: type[BaseModel]
    effect: Callable[[WorldReader, Any], list[EventSpec]]
    # Returns the reasons the world forbids this Action; empty means it may proceed.
    preconditions: Callable[[WorldReader, Any], list[str]] = _no_preconditions
    # Who may submit it: the Participant, or only the Characters that list it in `action_types`.
    performer: Performer = "participant"


@dataclass(frozen=True)
class Rule:
    """How the world reacts to Events of type `on`. Rules run in registration order."""

    on: str
    react: Callable[[WorldReader, EventSpec], list[EventSpec]]


@dataclass(frozen=True)
class SuggestedAction:
    type: str
    params: dict[str, Any]
    label: str


@dataclass(frozen=True)
class ObjectiveResult:
    """What an Objective found: points earned, why, and the Event ids that earned or cost them."""

    points: int
    explanation: str
    evidence: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Objective:
    """Something the Participant is scored on. Evaluated deterministically from the Timeline's
    world as it stands and its full history, so the same decisions always give the same points."""

    name: str
    max_points: int
    evaluate: Callable[[WorldReader, "History"], ObjectiveResult]


@dataclass(frozen=True)
class AgreedAction:
    """An Action agreed in a Conversation, as a Character's `recap` sees it: accepted or refused."""

    type: str
    params: dict[str, Any]
    # "participant" or a Character's entity uid.
    actor: str
    status: Literal["accepted", "rejected"]
    # Why it was refused. Empty when accepted.
    reasons: list[str]
    # What it did: the summary of the first Event it caused. None when refused.
    summary: str | None = None


@dataclass(frozen=True)
class ScriptedProposal:
    """An agreement a scripted call reaches. Still fully validated.

    It has no actor on purpose: the Action type's performer decides it. A Character Action type is the
    Character's own commitment, offered with the call's Character as the actor. A Participant Action type is a
    concession the Participant makes aloud, offered with the Participant as the actor, and must be in the
    Character's `participant_action_types` scope.
    """

    type: str
    params: dict[str, Any]
    paraphrase: str


@dataclass(frozen=True)
class ScriptedExchange:
    """One exchange of a Character's scripted call: the Participant's line, the Character's reply, and
    the agreement offered once it is said, if any. Plain data: playing it never calls an LLM."""

    participant: str
    character: str
    proposal: ScriptedProposal | None = None
    # Why the exchange's lines no longer fit the world as it stands (they state facts that have changed), or None
    # when they still do. Scripted mode won't play an outdated exchange. None: the lines always fit.
    outdated: Callable[[WorldReader], str | None] | None = None
    # When a fresh call may skip this exchange after its guard fails.
    skip_if_outdated_at_start: Callable[[WorldReader], bool] | None = None


@dataclass(frozen=True)
class CallTrigger:
    """A reason for a Character to ring, with a key that can be used once per Timeline."""

    key: str
    reason: str


@dataclass(frozen=True)
class Character:
    """A persona, played by an LLM, who speaks for one world entity (`entity`, its uid).

    A Character may submit only the Action types in `action_types`, each with performer "character",
    and its Actions record its uid as their actor. The remaining fields describe it in Conversations:
    who it is, what it knows, when it rings first, and the recap after a call.
    """

    entity: str
    name: str
    action_types: tuple[str, ...] = ()
    persona: str = ""
    # What the Character knows, written by the Scenario from the world as it stands and the Timeline's history
    # (inherited Turns included). None: it knows nothing beyond its persona.
    briefing: Callable[[WorldReader, "History"], str] | None = None
    # Why the Character rings now, or None. A plain reason uses the Character's default trigger key.
    opening_trigger: Callable[[WorldReader], str | CallTrigger | None] | None = None
    # The plain-text recap shown after a Conversation closes. None: the engine's default.
    # Receives the world as it stands when the call closes and the call's agreed Actions, in order.
    recap: Callable[[WorldReader, list[AgreedAction]], str] | None = None
    # The committed scripted call, played in scripted mode (no LLM) and by store regeneration.
    script: tuple[ScriptedExchange, ...] = ()
    # The Participant Action types that can be agreed aloud in a Conversation with this Character, each with
    # performer "participant". None: every Participant type. () : none.
    participant_action_types: tuple[str, ...] | None = None
    # Why an Action can't be agreed in a Conversation with this Character, from the world, the Action type and its
    # validated params (`world.actor` is who would perform it); empty when it can. The engine checks it on every
    # Action linked to a call with this Character, the Participant's concessions and the Character's own alike,
    # after the schema check and before preconditions, and records a refusal as a Rejected Action. The default
    # allows every agreement the concession scope and `action_types` allow.
    agreement_limits: Callable[[WorldReader, str, dict[str, Any]], list[str]] = _no_limits
    # The voice the Character speaks in: a speech provider's voice id. The engine never reads it; the API passes it to
    # speech synthesis, where an environment override still wins. None: the provider's default voice.
    voice: str | None = None


def _no_suggestions(world: WorldReader) -> list[SuggestedAction]:
    return []


def _never_ends(world: WorldReader) -> str | None:
    return None


@dataclass(frozen=True)
class Scenario:
    name: str
    build_world: Callable[[], World]
    action_types: tuple[ActionType, ...] = ()
    rules: tuple[Rule, ...] = ()
    suggested_actions: Callable[[WorldReader], list[SuggestedAction]] = _no_suggestions
    # Minutes of simulated time each accepted Turn advances the clock by. 0: the Scenario keeps its own clock in the
    # world (a beat clock, say), and the engine records no clock Event and no waiting callers.
    clock_step: int = 1
    # A Timeline ends once this many Turns have been taken.
    turn_cap: int = 100
    # Checked after every Turn. Returns why the Timeline ends now, or None to keep going.
    end_condition: Callable[[WorldReader], str | None] = _never_ends
    # What the Timeline is scored on. The Score's maximum is the sum of the Objectives' maxima.
    objectives: tuple[Objective, ...] = ()
    # The personas the Participant can deal with, each speaking for one world entity.
    characters: tuple[Character, ...] = ()
    # Whether callers kept waiting grow impatient: each accepted Turn records a CALLER_WAITING Event for every call
    # still ringing behind the current one or on hold. False: waiting changes nothing in the world.
    callers_grow_impatient: bool = False
    # An Action in plain words, as a phrase without its subject ("move the guest to Room 3"), from the world, the
    # Action type, its validated params, who would perform it, and who says it: a Character's entity uid (which may
    # speak of itself as "me"), or None for the light view. The engine puts "you'll", "I'll" or a name in front when
    # a Character says it or the light view shows it. None, or a blank answer or a failure: the engine renders the
    # type and params mechanically.
    describe_action: Callable[[WorldReader, str, dict[str, Any], str, str | None], str | None] | None = None
    # How an entity is said aloud, from the world and the entity's uid ("the Lee family", "Room 203"). Spoken and shown
    # text never carries a raw uid: the engine swaps each uid in it for this. None, or a blank answer or a failure:
    # the entity's `name` property, and an entity without one keeps its uid.
    spoken_name: Callable[[WorldReader, str], str | None] | None = None
    # The Scenario's name as people read it ("Hotel Crisis"), for headers such as judge mode's. Blank: `name`.
    title: str = ""
    description: str = ""
    estimated_minutes: float | None = None
    flagship: bool = False

    @property
    def display_title(self) -> str:
        """The title, or the name when the Scenario gives no title."""
        return self.title or self.name
