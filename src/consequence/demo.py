"""Builds the committed demo store, `data/hotel-crisis.rl`, from scratch.

    uv run python -m consequence.demo [--store PATH]

One Run of the Hotel Crisis Scenario with a fixed seed. Every Action is scripted and goes through
the Engine like any other, so it is validated and cascaded as usual. The LLM is never called.
The same script always builds the same store (relationship elementIds aside, which Relate assigns).

The story: the duty manager calls the cheap contractor, the repair cannot finish before the VIP
wedding party arrives, and the party is bumped. A Branch from Turn 1 calls the emergency contractor
instead: it costs 1000 more, but the flood is repaired in time and the party is honoured.
"""

import argparse
from dataclasses import dataclass
from pathlib import Path

from consequence.engine import HUNG_UP, Engine
from consequence.graph_store import GraphStore
from consequence.scenarios.hotel import HOTEL, LEAD, LEES, TECHNICIAN
from consequence.scripted import ScriptExhausted, play_next

DEFAULT_STORE = "data/hotel-crisis.rl"
# Chosen so Main shows both a bad review that happens and one that does not (Chance Outcomes).
DEMO_SEED = 11

# (action type, params, optional natural-language annotation). Every entry is submitted. The ones
# marked "Rejected" are recorded with their reasons and take no Turn.
MAIN_ACTIONS: list[tuple[str, dict, str | None]] = [
    # Rejected: Room 201 is flooded and out of service.
    ("relocate_guest", {"guest": "guest-lee", "room": "room-201"}, "Put the Lees in 201"),
    # Turn 1, shared with the Branch.
    ("relocate_guest", {"guest": "guest-lee", "room": "room-303"}, "Move the Lee family to a dry room"),
    # Turn 2 is the lead's agreement, accepted in the scripted call that rings after Turn 1 (see _scripted_call).
    # Turn 3: the cheap contractor needs 120 minutes, far too long.
    ("call_contractor", {"urgency": "standard"}, "Call a plumber, whoever is cheapest"),
    # Rejected: a discount is a refund and the no-refunds policy is active.
    ("compensate_guest", {"guest": "guest-lee", "kind": "discount", "amount": 100}, None),
    # Turns 4 to 6. The agreement takes a Turn of the six, so the duty manager's room preparation is not scripted.
    ("compensate_guest", {"guest": "guest-ana", "kind": "meal", "amount": 100}, None),
    ("assign_staff", {"staff": "staff-desk", "task": "prepare_room", "target": "room-303"}, None),
    ("assign_staff", {"staff": "staff-housekeeper", "task": "prepare_room", "target": "room-303"}, None),
]

# The Branch forks after Turn 1 (the Lees are already moved) and decides differently.
BRANCH_FORK_TURN = 1
BRANCH_ACTIONS: list[tuple[str, dict, str | None]] = [
    ("call_contractor", {"urgency": "emergency"}, "Pay for the emergency plumber"),
    ("assign_staff", {"staff": "staff-maintenance", "task": "assist_repair", "target": "hotel"}, None),
    ("relocate_guest", {"guest": "guest-ana", "room": "room-501"}, None),
    ("compensate_guest", {"guest": "guest-ana", "kind": "meal", "amount": 100}, None),
    ("assign_staff", {"staff": "staff-desk", "task": "prepare_room", "target": "room-303"}, None),
]


@dataclass(frozen=True)
class DemoRun:
    run_id: str
    main: str
    branch: str


def _play(engine: Engine, timeline: str, actions: list[tuple[str, dict, str | None]]) -> None:
    for action_type, params, note in actions:
        engine.submit(timeline, action_type, params, note)


def _decline_opening_calls(engine: Engine, timeline: str) -> None:
    """Decline the calls that ring at Turn 0: the technician about the burst pipe, then the Lees, who ring as soon
    as his call ends. The demo's story predates the cast, so neither is played; the declined calls stay recorded.
    (Consequence-aa8.9 rebuilds the store around the whole cast.)"""
    for expected in (TECHNICIAN, LEES):
        call = engine.current_conversation(timeline)
        if call is None or call.status != "ringing" or call.character != expected:
            raise RuntimeError(f"expected {expected} to be ringing in {timeline}")
        engine.decline_conversation(call.id)


def _scripted_call(engine: Engine, timeline: str) -> None:
    """Main's lead rings after Turn 1: answer, play the committed script, submit its agreement as the lead
    (through the Engine, so it is fully validated like any other Action), and hang up. No LLM or voice."""
    call = engine.current_conversation(timeline)
    if call is None or call.status != "ringing" or call.character != LEAD:
        raise RuntimeError(f"expected the lead to be ringing in {timeline}")
    engine.answer_conversation(call.id)
    while True:
        try:
            step = play_next(engine, call.id)
        except ScriptExhausted:
            break
        if step.proposal is not None:
            accepted = engine.submit(
                timeline, step.proposal.type, step.proposal.params, None, LEAD, call.id
            )
            if accepted.status != "accepted":
                raise RuntimeError(f"the scripted agreement was refused: {accepted}")
    engine.close_conversation(call.id, HUNG_UP)


def build_demo(path: str | Path = DEFAULT_STORE) -> DemoRun:
    """Delete any store at `path` and build the demo Run there: Main and a Branch, both ended and scored."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    store = GraphStore(path)
    try:
        engine = Engine(store, HOTEL)
        started = engine.start_run(DEMO_SEED)
        _decline_opening_calls(engine, started.timeline_id)
        # The Branch is forked once Main has taken its first Turn, then both are played to their end. The lead
        # rings in Main after Turn 1; the Branch forks first, so its own run of the trigger rings its own call,
        # which the script leaves missed. The Branch inherits the two declined Turn-0 calls, so they don't ring again.
        _play(engine, started.timeline_id, MAIN_ACTIONS[:2])
        branch = engine.fork(started.timeline_id, BRANCH_FORK_TURN).timeline_id
        _scripted_call(engine, started.timeline_id)
        _play(engine, started.timeline_id, MAIN_ACTIONS[2:])
        _play(engine, branch, BRANCH_ACTIONS)
        for timeline in (started.timeline_id, branch):
            if engine.timeline_status(timeline).status != "ended":
                raise RuntimeError(f"demo script left {timeline} running")
    finally:
        store.close()
    return DemoRun(started.run_id, started.timeline_id, branch)


def main() -> None:
    parser = argparse.ArgumentParser(description="Rebuild the Hotel Crisis demo store from scratch.")
    parser.add_argument("--store", default=DEFAULT_STORE, help=f"where to write the store (default {DEFAULT_STORE})")
    args = parser.parse_args()
    demo = build_demo(args.store)
    store = GraphStore(args.store)
    try:
        engine = Engine(store, HOTEL)
        comparison = engine.compare(demo.main, demo.branch)
    finally:
        store.close()
    score = comparison.score
    print(f"Wrote {args.store}: {demo.run_id}, Main {demo.main} and Branch {demo.branch} (forked after Turn {BRANCH_FORK_TURN}).")
    print(f"Main scored {score.total_a}, the Branch {score.total_b} (of {score.max}): {score.delta:+d}.")


if __name__ == "__main__":
    main()
