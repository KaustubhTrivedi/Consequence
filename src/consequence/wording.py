"""Actions in plain words: the Scenario's description, or the engine's mechanical rendering.

A description is a phrase without its subject ("move the guest to Room 3"). Whoever says it puts the subject in
front ("you'll", "I'll", a Character's name), so one description serves the Character's lines and the light view.
"""

import logging
from typing import Any

from consequence.scenario import Scenario, WorldReader

log = logging.getLogger(__name__)


def describe(
    scenario: Scenario, world: WorldReader, action_type: str, params: dict[str, Any], actor: str,
    speaker: str | None = None,
) -> str:
    """`action_type` with `params`, performed by `actor`, in plain words, as `speaker` (a Character's entity uid, or
    None for the light view) says it. A Scenario description that fails, or says nothing, gives way to the
    mechanical one: a wording bug must never stop a line being said."""
    if scenario.describe_action is not None:
        try:
            said = scenario.describe_action(world, action_type, params, actor, speaker)
        except Exception:
            log.exception("describing %s failed", action_type)
            said = None
        if isinstance(said, str) and said.strip():
            return " ".join(said.split())
    return mechanical(world, action_type, params)


def mechanical(world: WorldReader, action_type: str, params: dict[str, Any]) -> str:
    """The Action type, then every param by name, an entity id given as the entity's name: "bump, counter Counter A"."""
    terms = ", ".join(f"{name.replace('_', ' ')} {_spoken(world, value)}" for name, value in params.items())
    return action_type.replace("_", " ") + (f", {terms}" if terms else "")


def _spoken(world: WorldReader, value: Any) -> str:
    if isinstance(value, str):
        entity = world.entity(value)
        if entity is not None and isinstance(entity.get("name"), str):
            return entity["name"]
        return value.replace("_", " ")
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int | float):
        return f"{value:g}"
    if isinstance(value, list):
        return ", ".join(_spoken(world, v) for v in value)
    return str(value)
