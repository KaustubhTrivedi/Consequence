"""Builds the committed demo store, `data/hotel-crisis.rl`, from scratch.

    uv run python -m consequence.demo [--store PATH]

One Run of the Hotel Crisis Scenario with a fixed seed: the voice-first story, played as scripted calls. Every
call is answered (or reached) and its committed lines go into the Transcript; every agreement is submitted
through the Engine, so it is validated and cascaded as usual, and linked to its Conversation. No LLM or voice
API is ever called, and audio is never stored. The same script always builds the same store (relationship
elementIds aside, which Relate assigns).

Proposal (the owner hasn't settled the demo's story): both Timelines fork at the very first decision, the
technician's call at Turn 0, and play the whole cast in six Turns.

Main: the trainee goes cheap. The standard contractor cannot finish before the VIP party arrives, so the
Lees complain (dinner, then Room 303), the lead rings (Suite 501), and the housekeeper lifts her overtime cap and
prepares Suite 501 as the party arrives. The trainee hangs up on the technician before asking him to assist.

Branch 1: the trainee pays for the emergency contractor and has the technician assist. The flood is repaired by
Turn 2, nobody has to be moved, and the trainee spends the rest of the day on goodwill: dinner for the Lees and the
wedding party, then the housekeeper. The Branch's three own calls (the technician's, the Lees', the lead's) use
the lines written in this file; the rest are the Characters' committed scripts.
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
        "Mrs Lee, it's the duty manager. The pipe is repaired and Room 203 is dry again.",
        "Thank you. After the night we've had, we'd still like something.",
    ),
    ScriptedExchange(
        "Dinner tonight is on us, worth 100.",
        "Dinner, fine. Thank you.",
        ScriptedProposal(
            "compensate_guest", {"guest": "guest-lee", "kind": "meal", "amount": 100}, "A meal for the Lees, worth 100."
        ),
    ),
)

BRANCH_LEAD_SCRIPT = (
    ScriptedExchange(
        "Front desk here. The flood is repaired, so Reservation 202 keeps its room.",
        "That's a relief. We were worried we'd be sent elsewhere.",
    ),
    ScriptedExchange(
        "Dinner for your party tonight is on the house, worth 100.",
        "That's generous. We'll be there.",
        ScriptedProposal(
            "compensate_guest",
            {"guest": "guest-vip-lead", "kind": "meal", "amount": 100},
            "A meal for the wedding party, worth 100.",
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
    exchanges: int | None = None,
    refused: tuple[int, str, dict, str] | None = None,
) -> None:
    """Hold one scripted call: answer it if it is ringing (else the trainee opens it), play `exchanges` of the script
    (all of it by default), submit each agreement through the Engine as the Character or, for a concession, the
    trainee, and hang up unless the Timeline ended first.

    `script` is the Character's committed script when None, else lines written for this call. `refused` is an
    offer the trainee makes after that many exchanges, which the Engine rejects and records.
    """
    call = engine.current_conversation(timeline)
    if call is None:
        call = engine.open_conversation(timeline, character)
    elif call.status == "ringing" and call.character == character:
        call = engine.answer_conversation(call.id)
    else:
        raise RuntimeError(f"expected {character} to be ringing (or nobody) in {timeline}, found {call}")
    spec = next(c for c in HOTEL.characters if c.entity == character)
    played = 0
    while exchanges is None or played < exchanges:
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

        # Main: standard contractor (the trainee hangs up before asking the technician to help), then the Lees ring
        # once he is off the line (a dinner, then Room 303) and the lead after them (Suite 501). The trainee then
        # reaches the housekeeper: lift the overtime cap, prepare Suite 501. Six Turns.
        _hold_call(engine, main, TECHNICIAN, exchanges=2)
        _hold_call(engine, main, LEES, refused=LEES_REFUND)
        _hold_call(engine, main, LEAD)
        _hold_call(engine, main, HOUSEKEEPER)

        # Branch: emergency contractor and the technician's help (repaired in Turn 2, so nobody rings), then the
        # trainee calls the Lees and the lead with goodwill, and the housekeeper. Six Turns.
        _hold_call(engine, branch, TECHNICIAN, script=BRANCH_TECHNICIAN_SCRIPT)
        _hold_call(engine, branch, LEES, script=BRANCH_LEES_SCRIPT)
        _hold_call(engine, branch, LEAD, script=BRANCH_LEAD_SCRIPT)
        _hold_call(engine, branch, HOUSEKEEPER)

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
