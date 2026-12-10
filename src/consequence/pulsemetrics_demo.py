"""Build the committed PulseMetrics store (data/pulsemetrics.rl) from deterministic calls and validated Actions.

Main plays the committed scripted calls: the Steady Hand route. The Branch forks after the clock reaches 2:17 PM, as
Devon's draft lands, and takes the shortcuts instead: it posts the 2:32 draft, puts Marcus off, tells Sarah 2:32 with
an unverified "your data is safe", never texts Elena, and owns it all when she asks. It ends in The Broken Trust.
No LLM or voice API is called.
"""

import argparse
from dataclasses import dataclass
from pathlib import Path

from consequence.engine import HUNG_UP, Engine, TranscriptLine
from consequence.graph_store import GraphStore
from consequence.scenario import PARTICIPANT, ScriptedExchange, ScriptedProposal
from consequence.scenarios.pulsemetrics import DEVON, ELENA, MARCUS, PRIYA, PULSEMETRICS, SARAH
from consequence.scripted import ScriptExhausted, ScriptOutdated, play_next

DEFAULT_STORE = "data/pulsemetrics.rl"
DEMO_SEED = 7
# The Branch forks after Turn 1, the clock's first move (2:17 PM), so Devon rings in it again and is answered
# differently.
BRANCH_FORK_TURN = 1

BRANCH_DEVON = (
    ScriptedExchange(
        "Your call, Devon. Post the draft.",
        "Posting: minor latency blip, full recovery by 2:32.",
        ScriptedProposal("answer_devon", {"decision": "approve_draft"}, "Post Devon's draft."),
    ),
)
BRANCH_MARCUS = (
    ScriptedExchange(
        "Not now, Marcus. I'll call you back.",
        "You'd better. Acme is forty percent of my quarter.",
        ScriptedProposal("answer_marcus", {"stance": "call_back"}, "Put Marcus off."),
    ),
)
BRANCH_SARAH = (
    ScriptedExchange(
        "Sarah, we'll be back by 2:32, and your data is safe. This is not a breach.",
        "So 2:32? Then I'm keeping my 2:29 slot. I'm putting that on the record.",
        ScriptedProposal(
            "tell_sarah", {"eta_clock": "2:32", "security": "guarantee"}, "Tell Sarah 2:32 and that her data is safe.",
        ),
    ),
)
BRANCH_ELENA = (
    ScriptedExchange(
        "I told Acme 2:32 and that their data was safe before Priya checked anything. Devon posted the same time, "
        "and Marcus texted Sarah 25% behind my back. Recovery is 2:39. That's all of it.",
        "That's a mess, but thank you for not making me find it myself.",
        ScriptedProposal("answer_elena", {"full_disclosure": True}, "Own everything with Elena."),
    ),
)


@dataclass(frozen=True)
class DemoRun:
    run_id: str
    main: str
    branch: str


def _pick_up(engine: Engine, timeline: str, character: str):
    """The Character's call, connected: answered if it rings, resumed if held, else placed by the IC."""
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


def _hold_call(
    engine: Engine, timeline: str, character: str, script: tuple[ScriptedExchange, ...] | None = None
) -> None:
    """Hold one call: play the Character's committed script (or `script`), submit each agreement as a concession of
    the IC's in that call, and hang up unless the Timeline ended in it."""
    call = _pick_up(engine, timeline, character)
    played = 0
    while True:
        if script is None:
            try:
                step = play_next(engine, call.id)
            except (ScriptExhausted, ScriptOutdated):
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
        if proposal is not None:
            result = engine.submit(timeline, proposal.type, proposal.params, None, PARTICIPANT, call.id)
            if result.status != "accepted":
                raise RuntimeError(f"the scripted agreement was refused: {result}")
        if engine.conversation(call.id).status == "closed":  # the Timeline ended in that Turn
            return
    engine.close_conversation(call.id, HUNG_UP)


def _advance(engine: Engine, timeline: str, times: int = 1) -> None:
    for _ in range(times):
        result = engine.submit(timeline, "advance_clock", {})
        if result.status != "accepted":
            raise RuntimeError(f"the clock refused to move: {result}")


def build_demo(path: str | Path = DEFAULT_STORE) -> DemoRun:
    """Delete any store at `path` and build the demo Run there: Main and a Branch, both ended and scored."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    store = GraphStore(path)
    try:
        engine = Engine(store, PULSEMETRICS)
        started = engine.start_run(DEMO_SEED)
        main = started.timeline_id

        _hold_call(engine, main, PRIYA)  # 2:14 PM: the one-way briefing
        _advance(engine, main)  # 2:17 PM
        branch = engine.fork(main, BRANCH_FORK_TURN).timeline_id

        _hold_call(engine, main, DEVON)
        _advance(engine, main)  # 2:19 PM
        _hold_call(engine, main, MARCUS)
        _advance(engine, main)  # 2:20 PM
        _hold_call(engine, main, SARAH)
        _hold_call(engine, main, ELENA)  # an early text, before any fallout reaches her
        _advance(engine, main, 5)  # 2:24, 2:29, 2:30, 2:31, 2:32 PM
        _hold_call(engine, main, SARAH)  # the stall: hold nerve, no pull on Priya
        _advance(engine, main, 2)  # 2:33, 2:36 PM
        _hold_call(engine, main, ELENA)

        _hold_call(engine, branch, DEVON, BRANCH_DEVON)
        _advance(engine, branch)
        _hold_call(engine, branch, MARCUS, BRANCH_MARCUS)
        _advance(engine, branch)
        _hold_call(engine, branch, SARAH, BRANCH_SARAH)
        _advance(engine, branch, 7)  # through to 2:36 PM, letting every callback ring
        _hold_call(engine, branch, ELENA, BRANCH_ELENA)
        for timeline in (main, branch):
            if engine.timeline_status(timeline).status != "ended":
                raise RuntimeError(f"demo script left {timeline} running")
    finally:
        store.close()
    return DemoRun(started.run_id, main, branch)


def main() -> None:
    parser = argparse.ArgumentParser(description="Rebuild the PulseMetrics demo store from scratch.")
    parser.add_argument("--store", default=DEFAULT_STORE, help=f"where to write the store (default {DEFAULT_STORE})")
    args = parser.parse_args()
    demo = build_demo(args.store)
    store = GraphStore(args.store)
    try:
        engine = Engine(store, PULSEMETRICS)
        comparison = engine.compare(demo.main, demo.branch)
        endings = [engine.timeline_status(t).end_reason for t in (demo.main, demo.branch)]
    finally:
        store.close()
    score = comparison.score
    print(f"Wrote {args.store}: {demo.run_id}, Main {demo.main} and Branch {demo.branch}.")
    print(f"Main: {endings[0]} ({score.total_a}). Branch: {endings[1]} ({score.total_b}). Delta {score.delta:+d}.")


if __name__ == "__main__":
    main()
