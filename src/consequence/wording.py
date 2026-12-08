"""Actions in plain words: the Scenario's description, or the engine's mechanical rendering.

A description is a phrase without its subject ("move the guest to Room 3"). Whoever says it puts the subject in
front ("you'll", "I'll", a Character's name), so one description serves the Character's lines and the light view.
"""

import logging
import re
from collections.abc import Iterable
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


def spoken_names(scenario: Scenario, world: WorldReader, uids: Iterable[str]) -> dict[str, str]:
    """For each entity uid, how it is said aloud: the Scenario's `spoken_name`, else the entity's `name` property.
    A uid with no better name is left out, and so is left as it is. A Scenario hook that fails or says nothing
    gives way to the `name` property: a wording bug must never stop a line being said."""
    names: dict[str, str] = {}
    for uid in uids:
        said = None
        if scenario.spoken_name is not None:
            try:
                said = scenario.spoken_name(world, uid)
            except Exception:
                log.exception("naming %s failed", uid)
        if not isinstance(said, str) or not said.strip():
            entity = world.entity(uid)
            said = entity.get("name") if entity is not None else None
        if isinstance(said, str) and said.strip() and said != uid:
            names[uid] = " ".join(said.split())
    return names


def say_names(names: dict[str, str], text: str) -> str:
    """`text` with every entity uid in `names` replaced by its spoken name, so no raw id is read aloud or shown.

    A uid is matched whole (never inside a longer id such as "room-2031", never as part of a word), longest first,
    and a name that opens a sentence gets a capital. Only an id that reads as an identifier is swapped, one with a
    "-", "_" or a digit in it: an id that is a plain word ("hotel") can't be told from the word, so it is left."""
    ids = sorted((u for u in names if re.search(r"[-_\d]", u)), key=len, reverse=True)
    if not ids:
        return text
    found = re.compile(r"(?<![\w-])(" + "|".join(re.escape(u) for u in ids) + r")(?![\w-])")

    def replace(match: re.Match[str]) -> str:
        name = names[match.group(1)]
        before = text[: match.start()].rstrip()
        if (not before or before[-1] in ".!?\n") and name[:1].islower():
            return name[0].upper() + name[1:]
        return name

    return found.sub(replace, text)
