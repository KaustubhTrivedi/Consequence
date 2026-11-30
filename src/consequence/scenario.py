"""The contract a Scenario implements. The engine knows nothing beyond it."""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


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
class Scenario:
    name: str
    build_world: Callable[[], World]
