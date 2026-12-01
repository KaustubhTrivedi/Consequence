"""Running one Turn: validation, effect and Cascade in one transaction, and recording a Rejected Action."""

import hashlib
import json
import random
from collections import deque
from typing import Any

from pydantic import ValidationError

from consequence.graph_store import Transaction
from consequence.history import read_history
from consequence.recorder import TurnRecorder
from consequence.results import Accepted, ChanceOutcome, Rejected, TimelineEnded, UnknownTimeline
from consequence.scenario import CHANCE_RESOLVED, CLOCK_ADVANCED, EventSpec, Scenario
from consequence.scoring import evaluate, store_score
from consequence.timelines import require_timeline, turn_count
from consequence.world import TimelineReader


class Refused(Exception):
    """Raised inside a Turn's transaction to roll it back; carries the reasons."""

    def __init__(self, reasons: list[str], params: dict[str, Any] | None = None) -> None:
        super().__init__("; ".join(reasons))
        self.reasons = reasons
        # The parameters to record the Rejected Action with, when they differ from the validated ones.
        self.params = params


def run_turn(
    tx: Transaction,
    scenario: Scenario,
    cascade_limit: int,
    timeline_id: str,
    action_type: str,
    params: dict[str, Any],
    input_text: str | None,
) -> Accepted:
    """One Turn inside its transaction. Raises Refused for a schema or precondition failure."""
    # Everything is decided inside the Turn's transaction, so an ended Timeline is
    # refused before anything else, and the turn cap is the one stored on the Timeline.
    rows = tx.execute(
        "MATCH (r:Run)-[:HAS_TIMELINE]->(t:Timeline {id: $t}) "
        "RETURN t.status AS status, t.end_reason AS reason, t.turn_cap AS cap, r.seed AS seed",
        {"t": timeline_id},
    )
    if not rows:
        raise UnknownTimeline(timeline_id)
    if rows[0]["status"] == "ended":
        raise TimelineEnded(f"timeline {timeline_id} has ended: {rows[0]['reason']}")
    turn_cap = rows[0]["cap"]
    kind = next((a for a in scenario.action_types if a.name == action_type), None)
    if kind is None:
        raise Refused([f"unknown action type {action_type!r}"], params)
    try:
        validated = kind.params.model_validate(params)
    except ValidationError as err:
        raise Refused(
            [".".join(str(p) for p in e["loc"]) + f": {e['msg']}" for e in err.errors()], params
        ) from err
    step = scenario.clock_step
    taken = turn_count(tx, timeline_id)
    start = taken * step
    reader = TimelineReader(tx, timeline_id, start, turn_rng(rows[0]["seed"], taken + 1))
    if reasons := kind.preconditions(reader, validated):
        raise Refused(reasons, validated.model_dump(mode="json"))
    recorder = TurnRecorder(tx, timeline_id, cascade_limit)
    recorder.start(action_type, validated.model_dump(mode="json"), input_text, start, start + step)

    queue: deque[tuple[EventSpec, str]] = deque()

    def enqueue(produced: list[EventSpec], chance: list[ChanceOutcome], cause_id: str) -> None:
        for n, event in enumerate(produced):
            queue.append((event, recorder.record(event, cause_id, chance if n == 0 else [])))
        if chance and not produced:
            # Nothing happened, but the draw is part of the story: record it on its own Event.
            labels = "; ".join(c.label for c in chance)
            recorder.record(EventSpec(CHANCE_RESOLVED, f"{labels}: did not happen"), cause_id, chance)

    def cascade() -> None:
        while queue:
            spec, event_id = queue.popleft()
            for rule in scenario.rules:
                if rule.on != spec.type:
                    continue
                produced = reader.drawing(rule.react, reader, spec)
                enqueue(produced, reader.take_chances(), event_id)

    enqueue(reader.drawing(kind.effect, reader, validated), reader.take_chances(), recorder.action_id)
    cascade()
    # The Action's Cascade is done; now the clock moves and time-based Rules get their turn.
    now = start + step
    reader.sim_time = recorder.sim_time = now
    tick = EventSpec(
        CLOCK_ADVANCED,
        f"The clock advanced {step} minutes to T+{now} min",
        data={"sim_time": now, "step": step},
    )
    queue.append((tick, recorder.record(tick, recorder.action_id)))
    cascade()

    reason = scenario.end_condition(reader)
    if reason is None and recorder.number >= turn_cap:
        reason = f"Turn cap of {turn_cap} reached"
    if reason is not None:
        tx.execute(
            "MATCH (t:Timeline {id: $t}) SET t.status = 'ended', t.end_reason = $reason",
            {"t": timeline_id, "reason": reason},
        )
        # The Score is stored in the ending Turn's transaction, so an ended Timeline always has one.
        history = read_history(tx, timeline_id)
        events = {e.id: e for t in history.turns for e in t.cascade}
        store_score(tx, timeline_id, evaluate(tx, scenario, timeline_id, history, events))
    return recorder.result(now, reason)


def record_rejection(
    tx: Transaction,
    timeline_id: str,
    action_type: str,
    params: dict[str, Any],
    input_text: str | None,
    reasons: list[str],
) -> Rejected:
    """Record a Rejected Action with its reasons, after the Turn it was attempted in has rolled back."""
    require_timeline(tx, timeline_id)
    [row] = tx.execute(
        "MATCH (a:Action {status: 'rejected'})-[:ATTEMPTED_IN]->(:Timeline {id: $t}) RETURN count(a) AS n",
        {"t": timeline_id},
    )
    turns = {"n": turn_count(tx, timeline_id)}
    action_id = f"{timeline_id}-rej-{row['n'] + 1}"
    action = {
        "id": action_id,
        "type": action_type,
        "params_json": json.dumps(params, sort_keys=True, default=str),
        "status": "rejected",
        "seq": row["n"] + 1,
        "reason": "; ".join(reasons),
        "reasons_json": json.dumps(reasons),
    }
    if input_text is not None:
        action["input_text"] = input_text
    tx.execute(
        "MATCH (tl:Timeline {id: $t}) "
        "CREATE (a:Action $action)-[:ATTEMPTED_IN {after_turn: $after}]->(tl)",
        {"t": timeline_id, "action": action, "after": turns["n"]},
    )
    return Rejected(action_id, reasons)


def turn_rng(seed: int, turn_number: int) -> random.Random:
    """The Turn's RNG: from the Run seed and Turn number only, so a Branch rolls its parent's draws.

    A stable hash, not Python's salted `hash()`, keeps it identical across processes.
    """
    digest = hashlib.sha256(f"{seed}:{turn_number}".encode()).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))
