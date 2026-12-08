"""Build the committed demo store from deterministic calls and validated Actions.

Main takes the standard contractor and gets the promised suite ready after the
wedding party has waited. Branch forks before the contractor decision, repairs
the flood sooner and spends the remaining Turns on guest recovery.
"""

import argparse
from dataclasses import dataclass
from pathlib import Path

from consequence.engine import HUNG_UP, Engine, TranscriptLine
from consequence.graph_store import GraphStore
from consequence.scenario import PARTICIPANT, ScriptedExchange, ScriptedProposal
from consequence.scenarios.hotel import HOTEL, HOUSEKEEPER, LEAD, LEES, TECHNICIAN
from consequence.scenarios.hotel_script import TECHNICIAN_SCRIPT
from consequence.scripted import ScriptExhausted, play_next

DEFAULT_STORE = "data/hotel-crisis.rl"
# Chosen so a Chance Outcome (a bad review) comes off for the Lees in Main.
DEMO_SEED = 11
# The Branch forks before any Turn: the first decision, the technician's call, is where the trainee decides differently.
BRANCH_FORK_TURN = 0

# The Branch's own lines. The technician's first and last exchanges are the committed script's, only the decision differs.
BRANCH_TECHNICIAN_SCRIPT = (
    TECHNICIAN_SCRIPT[0],
    ScriptedExchange(
        "The VIP party is an hour out. Pay for the emergency crew.",
        "Emergency crew, calling them now. They'll be on the pipe in minutes.",
        ScriptedProposal("call_contractor", {"urgency": "emergency"}, "Call the emergency contractor."),
    ),
    TECHNICIAN_SCRIPT[2],
)

BRANCH_LEES_SCRIPT = (
    ScriptedExchange(
        "Mrs Lee, the pipe is fixed. I'm waiving our no-refunds policy for you.",
        "Thank you. We lost the use of our room, so I would like some of the money back.",
        ScriptedProposal("override_policy", {"policy": "policy-no-refunds"}, "Waive the no-refunds policy."),
    ),
    ScriptedExchange(
        "I'll refund 100 of your room charge.",
        "Thank you. That's fair.",
        ScriptedProposal(
            "compensate_guest", {"guest": "guest-lee", "kind": "discount", "amount": 100}, "Refund the Lees 100."
        ),
    ),
)
BRANCH_LEAD_SCRIPT = (
    ScriptedExchange(
        "Front desk here. The flood is repaired, so Reservation 202 keeps its room.",
        "That's a relief. We were worried we'd be sent elsewhere.",
    ),
    ScriptedExchange(
        "Two of your rooms are still occupied by guests who were caught in the flood. I have one suite free.",
        "Then one of us still has nowhere to sleep. The photographer is meeting us here. If we have to split up, "
        "I need somewhere everyone can come back to.",
    ),
    ScriptedExchange(
        "Keep your dinner booking here. I'll put 100 toward dinner for the whole party.",
        "Please keep the table for all three of us, wherever we end up tonight.",
        ScriptedProposal(
            "compensate_guest",
            {"guest": "guest-vip-lead", "kind": "meal", "amount": 100},
            "A meal for the wedding party, worth 100.",
        ),
    ),
)

BRANCH_HOUSEKEEPER_SCRIPT = (
    ScriptedExchange(
        "Are Rooms 203 and 204 free now that the pipe is fixed?",
        "The rooms are dry, but the guests are still in them. I can make up Suite 501 without moving anyone.",
    ),
    ScriptedExchange(
        "Please prepare Suite 501 for check-in.",
        "I'll put my last regular hours into the suite. Let the desk know there's only one spare room.",
        ScriptedProposal(
            "assign_staff",
            {"staff": HOUSEKEEPER, "task": "prepare_room", "target": "room-501"},
            "The housekeeper prepares Suite 501.",
        ),
    ),
)
# A rejected offer made aloud in a call, as (after how many exchanges, action type, params, annotation): the trainee's
# first instinct for the Lees is the refund they ask for, which the no-refunds policy refuses.
LEES_REFUND = (1, "compensate_guest", {"guest": "guest-lee", "kind": "discount", "amount": 100}, "Give the Lees their money back")


@dataclass(frozen=True)
class DemoRun:
    run_id: str
    main: str
    branch: str


def _hold_call(
    engine: Engine,
    timeline: str,
    character: str,
    *,
    script: tuple[ScriptedExchange, ...] | None = None,
    refused: tuple[int, str, dict, str] | None = None,
) -> None:
    """Hold one scripted call: answer the Character's call wherever it is in the queue (ringing, or on hold), else
    the trainee opens one, play the script, submit each agreement through the Engine as the Character or, for a
    concession, the trainee, and hang up unless the Timeline ended first.

    `script` is the Character's committed script when None, else lines written for this call. `refused` is an
    offer the trainee makes after that many exchanges, which the Engine rejects and records.
    """
    call = _pick_up(engine, timeline, character)
    spec = next(c for c in HOTEL.characters if c.entity == character)
    played = 0
    while True:
        if script is None:
            try:
                step = play_next(engine, call.id)
            except ScriptExhausted:
                break
            proposal = step.proposal
        else:
            if played >= len(script):
                break
            line = script[played]
            engine.append_exchange(
                call.id,
                [TranscriptLine(PARTICIPANT, line.participant), TranscriptLine(character, line.character)],
                after=len(engine.conversation(call.id).transcript),
            )
            proposal = line.proposal
        played += 1
        if refused is not None and refused[0] == played:
            _, action_type, params, note = refused
            result = engine.submit(timeline, action_type, params, note, PARTICIPANT, call.id)
            if result.status != "rejected":
                raise RuntimeError(f"the offer was meant to be refused: {result}")
        if proposal is not None:
            actor = character if proposal.type in spec.action_types else PARTICIPANT
            result = engine.submit(timeline, proposal.type, proposal.params, None, actor, call.id)
            if result.status != "accepted":
                raise RuntimeError(f"the scripted agreement was refused: {result}")
        if engine.conversation(call.id).status == "closed":  # the Timeline ended in that Turn
            return
    engine.close_conversation(call.id, HUNG_UP)


def _pick_up(engine: Engine, timeline: str, character: str):
    """The Character's call, connected: answered if it rings (wherever it is in the queue), resumed if it is on hold,
    else placed by the trainee. Whatever order the calls rang in."""
    calls = engine.calls(timeline)
    if calls.current is not None and calls.current.status == "open":
        raise RuntimeError(f"expected no open call in {timeline}, found {calls.current}")
    if calls.current is not None and calls.current.character == character:
        return engine.answer_conversation(calls.current.id)
    queued = next((q for q in [*calls.waiting, *calls.held] if q.uid == character), None)
    if queued is None:
        return engine.open_conversation(timeline, character)
    if queued.status == "held":
        return engine.resume_conversation(queued.conversation_id)
    return engine.answer_conversation(queued.conversation_id)


def build_demo(path: str | Path = DEFAULT_STORE) -> DemoRun:
    """Delete any store at `path` and build the demo Run there: Main and a Branch, both ended and scored."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    store = GraphStore(path)
    try:
        engine = Engine(store, HOTEL)
        started = engine.start_run(DEMO_SEED)
        main = started.timeline_id
        # The technician rings at Turn 0 in Main. The Branch forks before the call is answered, so its own run of the
        # trigger rings its own call, and the two Timelines share no Turn: they differ from the first decision.
        branch = engine.fork(main, BRANCH_FORK_TURN).timeline_id

        _hold_call(engine, main, TECHNICIAN)
        _hold_call(engine, main, LEES, refused=LEES_REFUND)
        _hold_call(engine, main, LEAD)
        _hold_call(engine, main, HOUSEKEEPER)

        _hold_call(engine, branch, TECHNICIAN, script=BRANCH_TECHNICIAN_SCRIPT)
        _hold_call(engine, branch, LEES, script=BRANCH_LEES_SCRIPT)
        _hold_call(engine, branch, LEAD, script=BRANCH_LEAD_SCRIPT)
        _hold_call(engine, branch, HOUSEKEEPER, script=BRANCH_HOUSEKEEPER_SCRIPT)
        for timeline in (main, branch):
            if engine.timeline_status(timeline).status != "ended":
                raise RuntimeError(f"demo script left {timeline} running")
    finally:
        store.close()
    return DemoRun(started.run_id, main, branch)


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
