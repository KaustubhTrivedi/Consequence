"""Forking a Branch: a new Timeline with a copy of its parent's world as it stood after a Turn (ADR-0003)."""

from typing import Any

from consequence.graph_store import Transaction
from consequence.history import read_history
from consequence.results import BranchCreated, InvalidForkPoint, UnknownTimeline
from consequence.scenario import EntitySpec, RelationshipSpec
from consequence.schema import public_props
from consequence.timelines import turn_count, turn_id
from consequence.world import create_world, entity_label


def fork(tx: Transaction, timeline_id: str, at_turn: int) -> BranchCreated:
    """Branch `timeline_id` as it stood after Turn `at_turn` (0 is the initial world).

    The Branch gets a copy of the world at that point and shares the history up to it.
    The parent is untouched. The past world is rebuilt by undoing, from the parent's current
    state, every recorded change of the Turns after `at_turn`, newest first.
    """
    rows = tx.execute(
        "MATCH (r:Run)-[:HAS_TIMELINE]->(t:Timeline {id: $t}) "
        "RETURN r.id AS run, t.status AS status, t.end_reason AS reason, t.turn_cap AS cap",
        {"t": timeline_id},
    )
    if not rows:
        raise UnknownTimeline(timeline_id)
    run_id, parent = rows[0]["run"], rows[0]
    total = turn_count(tx, timeline_id)
    if not 0 <= at_turn <= total:
        raise InvalidForkPoint(f"timeline {timeline_id} has no Turn {at_turn} (it has {total})")

    entities, rels = _world_after(tx, timeline_id, at_turn)

    [count] = tx.execute(
        "MATCH (:Run {id: $r})-[:HAS_TIMELINE]->(t:Timeline) RETURN count(t) AS n", {"r": run_id}
    )
    seq = count["n"] + 1
    branch = f"{run_id}-t{seq}"
    ended = parent["status"] == "ended" and at_turn == total
    tx.execute(
        "MATCH (r:Run {id: $run}) CREATE (r)-[:HAS_TIMELINE]->(:Timeline "
        "{id: $id, name: $name, status: $status, turn_cap: $cap, seq: $seq, parent: $parent, fork_turn: $at})",
        {
            "run": run_id, "id": branch, "name": f"Branch {seq - 1}", "seq": seq,
            "status": "ended" if ended else "active", "cap": parent["cap"],
            "parent": timeline_id, "at": at_turn,
        },
    )
    if ended:
        tx.execute(
            "MATCH (t:Timeline {id: $t}) SET t.end_reason = $reason", {"t": branch, "reason": parent["reason"]}
        )
    # Turn 0 has no Turn node to point at, so the fork points at the parent Timeline itself.
    if at_turn == 0:
        match, target_id = "MATCH (x:Timeline {id: $x})", timeline_id
    else:
        match, target_id = "MATCH (x:Turn {id: $x})", turn_id(tx, timeline_id, at_turn)
    tx.execute(
        f"MATCH (t:Timeline {{id: $t}}) {match} CREATE (t)-[:FORKED_FROM {{at_turn: $at}}]->(x)",
        {"t": branch, "x": target_id, "at": at_turn},
    )
    create_world(
        tx,
        branch,
        [EntitySpec(uid, label, props) for uid, (label, props) in sorted(entities.items())],
        [RelationshipSpec(rel_type, source, target) for rel_type, source, target in rels],
    )
    return BranchCreated(run_id, branch, timeline_id, at_turn)


def _world_after(
    tx: Transaction, timeline_id: str, at_turn: int
) -> tuple[dict[str, tuple[str, dict[str, Any]]], list[tuple[str, str, str]]]:
    """The Timeline's world as it stood after `at_turn`: entities by uid as (label, props), and
    relationships as (type, source, target)."""
    entities: dict[str, tuple[str, dict[str, Any]]] = {}
    for row in tx.execute(
        "MATCH (n:Entity {timeline_id: $t}) RETURN n.uid AS uid, labels(n) AS labels, properties(n) AS props",
        {"t": timeline_id},
    ):
        entities[row["uid"]] = (entity_label(row["labels"]), public_props(row["props"]))
    rels = [
        (r["type"], r["s"], r["d"])
        for r in tx.execute(
            "MATCH (s:Entity {timeline_id: $t})-[r]->(d:Entity {timeline_id: $t}) "
            "RETURN type(r) AS type, s.uid AS s, d.uid AS d ORDER BY s, type, d",
            {"t": timeline_id},
        )
    ]
    for turn in reversed([t for t in read_history(tx, timeline_id).turns if t.number > at_turn]):
        for event in reversed(turn.cascade):
            for c in reversed(event.changes):
                if c.kind == "set":
                    props = entities[c.entity][1]
                    if c.before is None:
                        props.pop(c.property, None)
                    else:
                        props[c.property] = c.before
                elif c.kind == "create":
                    # Created after the fork point: the Branch never had it. Its links were undone before this.
                    entities.pop(c.entity, None)
                elif c.kind == "link":
                    rels.remove((c.property, c.entity, c.after))
                else:
                    rels.append((c.property, c.entity, c.before))
    return entities, rels
