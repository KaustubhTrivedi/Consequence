"""The contract a Scenario implements. The engine knows nothing beyond it."""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import BaseModel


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


Change = SetProperty | Link | Unlink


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


class WorldReader(Protocol):
    """Read-only view of one Timeline's world. Scenarios change the world only by returning Events."""

    def entity(self, uid: str) -> dict[str, Any] | None: ...

    def entities(self, label: str) -> dict[str, dict[str, Any]]:
        """All entities with this label, by uid, in uid order."""
        ...

    def related(self, uid: str, rel_type: str, *, incoming: bool = False) -> list[str]:
        """Uids at the other end of `rel_type` relationships, in uid order."""
        ...


def _no_preconditions(world: WorldReader, params: Any) -> list[str]:
    return []


@dataclass(frozen=True)
class ActionType:
    """A kind of Action. `params` doubles as the schema the LLM sees as a tool."""

    name: str
    description: str
    params: type[BaseModel]
    effect: Callable[[WorldReader, Any], list[EventSpec]]
    # Returns the reasons the world forbids this Action; empty means it may proceed.
    preconditions: Callable[[WorldReader, Any], list[str]] = _no_preconditions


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


def _no_suggestions(world: WorldReader) -> list[SuggestedAction]:
    return []


@dataclass(frozen=True)
class Scenario:
    name: str
    build_world: Callable[[], World]
    action_types: tuple[ActionType, ...] = ()
    rules: tuple[Rule, ...] = ()
    suggested_actions: Callable[[WorldReader], list[SuggestedAction]] = _no_suggestions
