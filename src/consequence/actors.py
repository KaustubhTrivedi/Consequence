"""Who may perform which Action: the Participant, or a Scenario's Characters (ADR-0004)."""

from typing import get_args

from pydantic import ValidationError

from consequence.conversations import SYSTEM
from consequence.scenario import PARTICIPANT, Performer, Scenario


def check_registration(scenario: Scenario) -> None:
    """Refuse a Scenario whose Characters or performers don't fit together. Run when the Engine is built."""
    performers = get_args(Performer)
    kinds = {}
    for kind in scenario.action_types:
        if kind.performer not in performers:
            raise ValueError(f"action type {kind.name!r} has unknown performer {kind.performer!r}")
        kinds[kind.name] = kind
    entities = {e.uid for e in scenario.build_world().entities}
    seen: set[str] = set()
    for character in scenario.characters:
        if character.entity == PARTICIPANT:
            raise ValueError(f"Character entity {PARTICIPANT!r} is reserved for the Participant")
        if character.entity == SYSTEM:
            raise ValueError(f"Character entity {SYSTEM!r} is reserved for the engine's notes in a Transcript")
        if character.entity in seen:
            raise ValueError(f"more than one Character speaks for entity {character.entity!r}")
        seen.add(character.entity)
        if character.entity not in entities:
            raise ValueError(f"Character {character.name!r} speaks for entity {character.entity!r}, not in the world")
        for name in character.action_types:
            if name not in kinds:
                raise ValueError(f"Character {character.name!r} is allowed unknown action type {name!r}")
            if kinds[name].performer != "character":
                raise ValueError(f"Character {character.name!r} is allowed {name!r}, but {name!r} is not a character action type")
        for name in character.participant_action_types or ():
            if name not in kinds:
                raise ValueError(f"Character {character.name!r} concession scope has unknown action type {name!r}")
            if kinds[name].performer != "participant":
                raise ValueError(f"Character {character.name!r} concession scope lists {name!r}, but {name!r} is not a participant action type")
        for step in character.script:
            offered = step.proposal
            if offered is None:
                continue
            if offered.type in kinds and kinds[offered.type].performer == "participant":
                # A concession the Participant makes aloud: it must be one this Character's calls allow.
                scope = character.participant_action_types
                if scope is not None and offered.type not in scope:
                    raise ValueError(
                        f"Character {character.name!r} script offers {offered.type!r}, outside {character.name}'s concession scope"
                    )
            elif offered.type not in character.action_types:
                raise ValueError(f"Character {character.name!r} script offers {offered.type!r}, which {character.name} may not perform")
            try:
                kinds[offered.type].params.model_validate(offered.params)
            except ValidationError as err:
                raise ValueError(f"Character {character.name!r} script offers {offered.type!r} with params that don't fit: {err}") from err


def refusal(scenario: Scenario, actor: str, action_type: str) -> str | None:
    """Why `actor` may not submit `action_type`, or None if it may. Checked before any other validation."""
    if actor == PARTICIPANT:
        kind = next((a for a in scenario.action_types if a.name == action_type), None)
        if kind is not None and kind.performer != "participant":
            return f"the Participant may not {action_type}"
        # An unknown type is left to the schema check, which refuses it in the usual words.
        return None
    character = next((c for c in scenario.characters if c.entity == actor), None)
    if character is None:
        return f"unknown actor {actor!r}"
    if action_type not in character.action_types:
        return f"{character.name} may not {action_type}"
    return None


def character_entity(scenario: Scenario, actor: str) -> str | None:
    """The entity an Action by `actor` is PERFORMED_BY: a Character's uid, or None for anyone else."""
    return actor if any(c.entity == actor for c in scenario.characters) else None


def character_types(scenario: Scenario) -> set[str]:
    """Action types only Characters may perform."""
    return {a.name for a in scenario.action_types if a.performer == "character"}
