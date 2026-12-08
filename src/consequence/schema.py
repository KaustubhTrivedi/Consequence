"""What the engine owns in the graph: its constraints, labels, relationship types and entity properties."""

import re
from typing import Any

from consequence.graph_store import Transaction

# Properties every entity node carries for the engine, never shown as world state.
ENGINE_PROPS = ("uid", "timeline_id")
# Labels and relationship types the engine owns; a Scenario may not use them.
ENGINE_LABELS = {"Entity", "Run", "Timeline", "Turn", "Action", "Event", "ScoreLine", "Conversation"}
ENGINE_RELATIONSHIPS = {
    "HAS_TIMELINE", "FORKED_FROM", "IN_TIMELINE", "NEXT", "STARTED_BY", "ATTEMPTED_IN",
    "IN_TURN", "CAUSED_BY", "ORIGINATED_IN", "AFFECTED", "SCORED", "EVIDENCED_BY", "PERFORMED_BY",
    "HELD_IN", "WITH", "AGREED_IN", "KEPT_WAITING",
}
# Scenario labels and relationship types are interpolated into Cypher (it cannot
# parameterize them), so they must be plain identifiers.
_IDENTIFIER = re.compile(r"[A-Za-z][A-Za-z0-9_]*")


def check_identifier(name: str, kind: str) -> str:
    if not _IDENTIFIER.fullmatch(name):
        raise ValueError(f"invalid {kind} {name!r}: use letters, digits and underscores")
    return name


def check_entity_label(label: str) -> str:
    """A Scenario entity label: a plain identifier the engine does not own."""
    check_identifier(label, "entity label")
    if label in ENGINE_LABELS:
        raise ValueError(f"entity label {label!r} is reserved by the engine")
    return label


def check_relationship_type(rel_type: str) -> str:
    """A Scenario relationship type: a plain identifier the engine does not own."""
    check_identifier(rel_type, "relationship type")
    if rel_type in ENGINE_RELATIONSHIPS:
        raise ValueError(f"relationship type {rel_type!r} is reserved by the engine")
    return rel_type


def public_props(props: dict[str, Any]) -> dict[str, Any]:
    """An entity's world state: its properties without the engine's own."""
    return {k: v for k, v in props.items() if k not in ENGINE_PROPS}


def ensure_schema(tx: Transaction) -> None:
    tx.execute(
        "CREATE CONSTRAINT entity_identity IF NOT EXISTS "
        "FOR (e:Entity) REQUIRE (e.uid, e.timeline_id) IS UNIQUE"
    )
    tx.execute("CREATE CONSTRAINT run_id IF NOT EXISTS FOR (r:Run) REQUIRE r.id IS UNIQUE")
    tx.execute("CREATE CONSTRAINT timeline_id IF NOT EXISTS FOR (t:Timeline) REQUIRE t.id IS UNIQUE")
    for label in ("Turn", "Action", "Event", "ScoreLine", "Conversation"):
        tx.execute(f"CREATE CONSTRAINT {label.lower()}_id IF NOT EXISTS FOR (n:{label}) REQUIRE n.id IS UNIQUE")
