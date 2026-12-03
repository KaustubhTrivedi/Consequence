"""The demo script, through the Engine seam: it rebuilds the same Run every time, with the story it promises."""

import dataclasses
import subprocess
import sys
from pathlib import Path

from consequence.demo import build_demo
from consequence.engine import Engine
from consequence.graph_store import GraphStore
from consequence.scenarios.hotel import HOTEL, LEAD, LEES, TECHNICIAN
from consequence.scenarios.hotel_script import LEAD_SCRIPT

ROOT = Path(__file__).parent.parent


def plain(value, entity_ids):
    """The value as plain data, with Relate's relationship elementIds taken out (they are not assumed to repeat)."""
    if dataclasses.is_dataclass(value):
        return plain(dataclasses.asdict(value), entity_ids)
    if isinstance(value, dict):
        if {"source", "target", "type", "id"} <= value.keys() or {"only_in", "target", "type", "id"} <= value.keys():
            value = {k: v for k, v in value.items() if k != "id"}
        return {
            k: plain([i for i in v if i in entity_ids], entity_ids) if k.startswith("highlight") else plain(v, entity_ids)
            for k, v in value.items()
            if k != "relationship_id"
        }
    if isinstance(value, list):
        return [plain(v, entity_ids) for v in value]
    return value


def read_everything(path):
    store = GraphStore(path)
    try:
        engine = Engine(store, HOTEL)
        run = engine.run_view("run-1")
        main, branch = "run-1-t1", "run-1-t2"
        entity_ids = {e.id for e in engine.world_view(main).entities}
        return {
            "run": run,
            "histories": [engine.history(t) for t in (main, branch)],
            "worlds": [engine.world_view(t) for t in (main, branch)],
            "scores": [engine.score(t) for t in (main, branch)],
            "comparison": engine.compare(main, branch),
            "conversations": [engine.conversations(t) for t in (main, branch)],
        }, entity_ids
    finally:
        store.close()


def test_building_the_demo_twice_gives_identical_results_through_the_engine(tmp_path):
    first, second = tmp_path / "first.rl", tmp_path / "second.rl"
    build_demo(first)
    build_demo(second)

    (a, ids_a), (b, ids_b) = read_everything(first), read_everything(second)

    assert ids_a == ids_b
    assert plain(a, ids_a) == plain(b, ids_b)


def test_rebuilding_over_an_existing_store_starts_from_scratch(tmp_path):
    path = tmp_path / "demo.rl"
    build_demo(path)
    build_demo(path)

    data, _ = read_everything(path)

    assert [t.id for t in data["run"].timelines] == ["run-1-t1", "run-1-t2"]


def test_the_demo_tells_a_comparable_story_with_a_rejection_and_a_chance_outcome(tmp_path):
    path = tmp_path / "demo.rl"
    demo = build_demo(path)
    data, _ = read_everything(path)
    main_history, branch_history = data["histories"]
    main_score, branch_score = data["scores"]
    comparison = data["comparison"]

    assert (demo.run_id, demo.main, demo.branch) == ("run-1", "run-1-t1", "run-1-t2")
    assert (main_score.provisional, branch_score.provisional) == (False, False)
    assert (main_score.total, branch_score.total, comparison.score.delta, comparison.shared_turn) == (63, 79, 16, 1)
    assert [t.action.type for t in main_history.turns] == [
        "relocate_guest", "accept_room_change", "call_contractor", "compensate_guest", "assign_staff", "assign_staff",
    ]
    assert [t.action.type for t in branch_history.turns] == [
        "relocate_guest", "call_contractor", "assign_staff", "relocate_guest", "compensate_guest", "assign_staff",
    ]
    assert [r.reasons for t in main_history.turns for r in t.rejected_before] == [
        ["Room 201 is out of service"],
        ["a discount is a refund and the No refunds policy is active"],
    ]
    chances = [(e.type, c.happened) for t in main_history.turns for e in t.cascade for c in e.chance]
    assert chances == [("chance_resolved", False), ("bad_review_posted", True)]
    assert branch_history.turns[1].action.params == {"urgency": "emergency"}


def test_main_has_the_scripted_call_answered_with_the_leads_agreement_and_the_branch_its_own_missed_call(tmp_path):
    path = tmp_path / "demo.rl"
    demo = build_demo(path)
    data, _ = read_everything(path)
    main_calls, branch_calls = data["conversations"]

    # The technician and the Lees ring at Turn 0 and are declined: the demo's story predates the cast.
    technician, lees, call = main_calls
    assert [(c.character, c.after_turn, c.outcome) for c in (technician, lees)] == [
        (TECHNICIAN, 0, "declined"), (LEES, 0, "declined"),
    ]
    assert (call.character, call.opened_by, call.after_turn, call.outcome) == (LEAD, "scenario", 1, "answered")
    assert (call.status, call.close_reason) == ("closed", "hung up")
    assert [x.speaker for x in call.transcript] == ["participant", LEAD, "participant", LEAD]
    assert [x.text for x in call.transcript] == [
        text for step in LEAD_SCRIPT for text in (step.participant, step.character)
    ]
    assert call.recap is not None and "Reservation 202 moved to Suite 501." in call.recap

    # The Branch inherits the declined Turn-0 calls. It forked while the lead was ringing in Main, so it rang
    # its own call, which nobody answered.
    *inherited, own = branch_calls
    assert [c.id for c in inherited] == [technician.id, lees.id]
    assert own.id != call.id and own.timeline_id == demo.branch
    assert (own.character, own.opened_by, own.after_turn, own.outcome) == (LEAD, "scenario", 1, "missed")
    assert own.transcript == []

    store = GraphStore(path)
    try:
        rows = store.run(
            lambda tx: tx.execute(
                "MATCH (a:Action)-[:AGREED_IN]->(c:Conversation) "
                "MATCH (a)-[:PERFORMED_BY]->(p) "
                "RETURN c.id AS conversation, a.type AS type, a.actor AS actor, a.status AS status, p.uid AS performer"
            )
        )
        assert [dict(r) for r in rows] == [
            {"conversation": call.id, "type": "accept_room_change", "actor": LEAD, "status": "accepted", "performer": LEAD}
        ]
    finally:
        store.close()


def test_the_demo_build_never_loads_an_llm_or_voice_provider(tmp_path):
    """Regeneration submits scripted Actions through the Engine, so no provider is built, let alone called.

    Checked in a fresh interpreter: after building the demo, no LLM or speech module (or SDK) was ever imported.
    """
    code = (
        "import sys\n"
        "from consequence.demo import build_demo\n"
        f"build_demo({str(tmp_path / 'demo.rl')!r})\n"
        "loaded = [m for m in sys.modules if m.split('.')[0] in ('anthropic', 'elevenlabs', 'httpx') "
        "or m in ('consequence.llm', 'consequence.speech', 'consequence.character_service', 'consequence.translator', 'consequence.api')]\n"
        "sys.exit('loaded ' + ', '.join(loaded) if loaded else 0)\n"
    )

    result = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, cwd=ROOT)

    assert result.returncode == 0, result.stderr or result.stdout


def test_the_scripted_call_is_the_same_in_every_build_and_is_not_empty(tmp_path):
    first, second = tmp_path / "first.rl", tmp_path / "second.rl"
    build_demo(first)
    build_demo(second)

    (a, ids_a), (b, ids_b) = read_everything(first), read_everything(second)

    assert plain(a["conversations"], ids_a) == plain(b["conversations"], ids_b)
    assert a["conversations"][0][-1].transcript  # the lead's Transcript was compared, and it isn't empty
