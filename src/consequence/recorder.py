"""Recording an accepted Turn in the graph: its Action, its Events' changes and their causal links (ADR-0001)."""

import json
from dataclasses import asdict
from typing import Any

from consequence.graph_store import Transaction
from consequence.history import highlight
from consequence.results import Accepted, AppliedChange, CascadeEvent, CascadeLimitExceeded, ChanceOutcome
from consequence.scenario import EventSpec, Link, SetProperty, Unlink
from consequence.schema import ENGINE_PROPS, check_relationship_type
from consequence.timelines import turn_count, turn_id
from consequence.world import TimelineReader


class TurnRecorder:
    """Applies Events' changes and records the Turn's history in the graph (ADR-0001)."""

    def __init__(self, tx: Transaction, timeline_id: str, limit: int) -> None:
        self._tx = tx
        self._t = timeline_id
        self._limit = limit
        self._events: list[CascadeEvent] = []
        self._reader = TimelineReader(tx, timeline_id)
        # Simulated time stamped on the Events recorded from now on.
        self.sim_time = 0

    def start(
        self, action_type: str, params: dict[str, Any], input_text: str | None, sim_time: int, turn_end: int
    ) -> None:
        """Create the Turn and the accepted Action that starts it, linked into the Timeline."""
        self.sim_time = sim_time
        tx, t = self._tx, self._t
        # Numbering continues from the fork point, so a Branch's first Turn follows its parent's.
        self.number = turn_count(tx, t) + 1
        [row] = tx.execute(
            "MATCH (e:Event)-[:IN_TURN]->(:Turn)-[:IN_TIMELINE]->(:Timeline {id: $t}) RETURN count(e) AS n",
            {"t": t},
        )
        self._event_base = row["n"]
        self.turn_id = f"{t}-turn-{self.number}"
        self.action_id = f"{t}-act-{self.number}"
        action = {
            "id": self.action_id,
            "type": action_type,
            "params_json": json.dumps(params, sort_keys=True),
            "status": "accepted",
        }
        if input_text is not None:
            action["input_text"] = input_text
        tx.execute(
            "MATCH (tl:Timeline {id: $t}) "
            "CREATE (turn:Turn {id: $turn, number: $n, sim_time: $end})-[:IN_TIMELINE]->(tl), "
            "(turn)-[:STARTED_BY]->(a:Action $action)",
            {"t": t, "turn": self.turn_id, "n": self.number, "end": turn_end, "action": action},
        )
        if self.number > 1:
            tx.execute(
                "MATCH (prev:Turn {id: $prev}), (turn:Turn {id: $turn}) CREATE (prev)-[:NEXT]->(turn)",
                {"prev": turn_id(tx, t, self.number - 1), "turn": self.turn_id},
            )

    def record(self, spec: EventSpec, cause_id: str, chance: list[ChanceOutcome] | None = None) -> str:
        """Apply `spec`'s changes, store it with its cause and AFFECTED links, and return its id."""
        if len(self._events) >= self._limit:
            raise CascadeLimitExceeded(f"cascade exceeded {self._limit} events")
        seq = len(self._events) + 1
        event_id = f"{self._t}-ev-{self._event_base + seq}"
        applied = [self._apply(change) for change in spec.changes]
        cause_label = "Action" if cause_id == self.action_id else "Event"
        event_props: dict[str, Any] = {
            "id": event_id, "type": spec.type, "summary": spec.summary, "seq": seq, "sim_time": self.sim_time,
        }
        if chance:
            event_props["chance_json"] = json.dumps([asdict(c) for c in chance])
        self._tx.execute(
            f"MATCH (turn:Turn {{id: $turn}}), (cause:{cause_label} {{id: $cause}}) "
            "CREATE (e:Event $props), (e)-[:IN_TURN]->(turn), (e)-[:CAUSED_BY]->(cause)",
            {
                "props": event_props,
                "turn": self.turn_id,
                "cause": cause_id,
            },
        )
        for n, a in enumerate(applied):
            # `kind`, `n` and `relationship_id` let history() rebuild the change; `mirror` marks the far end.
            link_props: dict[str, Any] = {"property": a.property, "kind": a.kind, "n": n}
            if a.before is not None:
                link_props["before"] = a.before
            if a.after is not None:
                link_props["after"] = a.after
            if a.relationship_id is not None:
                link_props["relationship_id"] = a.relationship_id
            self._affect(event_id, a.entity, link_props)
            if a.kind != "set":
                # A relationship change affects both ends; each end records the other one.
                other = a.after if a.kind == "link" else a.before
                swapped = {
                    "property": a.property,
                    "kind": a.kind,
                    "n": n,
                    "mirror": True,
                    "before" if a.kind == "unlink" else "after": a.entity,
                }
                if other != a.entity:
                    self._affect(event_id, other, swapped)
        self._events.append(CascadeEvent(event_id, spec.type, spec.summary, cause_id, applied, chance or []))
        return event_id

    def _affect(self, event_id: str, uid: str, props: dict[str, Any]) -> None:
        self._tx.execute(
            "MATCH (e:Event {id: $id}), (n:Entity {uid: $uid, timeline_id: $t}) "
            "CREATE (e)-[:AFFECTED $props]->(n)",
            {"id": event_id, "uid": uid, "t": self._t, "props": props},
        )

    def _apply(self, change: SetProperty | Link | Unlink) -> AppliedChange:
        tx, t = self._tx, self._t
        match change:
            case SetProperty(entity, prop, value):
                if prop in ENGINE_PROPS:
                    raise ValueError(f"property {prop!r} is reserved by the engine")
                current = self._reader.entity(entity)
                if current is None:
                    raise ValueError(f"cannot set a property of unknown entity {entity!r}")
                tx.execute(
                    "MATCH (n:Entity {uid: $u, timeline_id: $t}) SET n += $props",
                    {"u": entity, "t": t, "props": {prop: value}},
                )
                return AppliedChange("set", entity, prop, current.get(prop), value)
            case Link(rel_type, source, target):
                check_relationship_type(rel_type)
                rows = tx.execute(
                    "MATCH (s:Entity {uid: $s, timeline_id: $t}), (d:Entity {uid: $d, timeline_id: $t}) "
                    f"CREATE (s)-[r:{rel_type}]->(d) RETURN elementId(r) AS id",
                    {"s": source, "d": target, "t": t},
                )
                if not rows:
                    raise ValueError(f"cannot link unknown entity {source!r} or {target!r}")
                return AppliedChange("link", source, rel_type, None, target, rows[0]["id"])
            case Unlink(rel_type, source, target):
                check_relationship_type(rel_type)
                rows = tx.execute(
                    "MATCH (s:Entity {uid: $s, timeline_id: $t})"
                    f"-[r:{rel_type}]->(d:Entity {{uid: $d, timeline_id: $t}}) "
                    "DELETE r RETURN 1 AS ok",
                    {"s": source, "d": target, "t": t},
                )
                if not rows:
                    raise ValueError(f"no {rel_type} relationship from {source!r} to {target!r} to remove")
                return AppliedChange("unlink", source, rel_type, target, None)

    def result(self, sim_time: int, end_reason: str | None) -> Accepted:
        return Accepted(
            self.number, self.action_id, self._events, highlight(self._events),
            sim_time, end_reason is not None, end_reason,
        )

