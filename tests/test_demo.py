"""The demo script, through the Engine seam: it rebuilds the same Run every time, with the story it promises."""

import dataclasses
import subprocess
import sys
from pathlib import Path

from consequence.demo import build_demo
from consequence.engine import WITHDRAWN, Engine
from consequence.graph_store import GraphStore
from consequence.scenarios.hotel import HOTEL, HOUSEKEEPER, LEAD, LEES, TECHNICIAN
from consequence.scenarios.hotel_script import HOUSEKEEPER_SCRIPT, LEAD_SCRIPT, TECHNICIAN_SCRIPT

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
    # The Branch forks before any Turn, so the two Timelines share nothing and differ from the first decision.
    assert (main_score.total, branch_score.total, comparison.score.delta, comparison.shared_turn) == (57, 77, 20, 0)
    assert [(t.action.actor, t.action.type) for t in main_history.turns] == [
        ("participant", "call_contractor"),
        ("participant", "assign_staff"),
        ("participant", "compensate_guest"),
        ("participant", "relocate_guest"),
        (LEAD, "accept_room_change"),
        ("participant", "assign_staff"),
        ("participant", "override_policy"),
        ("participant", "assign_staff"),
    ]
    assert [(t.action.actor, t.action.type) for t in branch_history.turns] == [
        ("participant", "call_contractor"),
        ("participant", "assign_staff"),
        ("participant", "override_policy"),
        ("participant", "compensate_guest"),
        ("participant", "compensate_guest"),
        ("participant", "assign_staff"),
    ]
    assert main_history.turns[0].action.params == {"urgency": "standard"}
    assert branch_history.turns[0].action.params == {"urgency": "emergency"}
    assert branch_history.turns[-1].action.params == {
        "staff": HOUSEKEEPER, "task": "prepare_room", "target": "room-501",
    }
    assert any("Reservation 203 upgraded" in event.summary for event in branch_history.turns[-1].cascade)
    assert any("Reservation 204 bumped" in event.summary for event in branch_history.turns[-1].cascade)
    assert not any(event.type == "vip_checkin_waiting" for event in branch_history.turns[-1].cascade)
    assert [r.reasons for t in main_history.turns for r in t.rejected_before] == [
        ["a discount is a refund and the No refunds policy is active"],
    ]
    assert not [r for t in branch_history.turns for r in t.rejected_before]
    chances = [(e.type, c.happened) for t in main_history.turns for e in t.cascade for c in e.chance]
    assert chances == [("chance_resolved", False), ("bad_review_posted", True)]
    # The standard contractor leaves floor 2 flooded; the emergency one and the technician's help repair it in Turn 2.
    assert not any(e.type == "repair_completed" for t in main_history.turns for e in t.cascade)
    assert [t.number for t in branch_history.turns for e in t.cascade if e.type == "repair_completed"] == [2]


def test_every_call_is_answered_and_its_agreements_link_to_it(tmp_path):
    path = tmp_path / "demo.rl"
    demo = build_demo(path)
    data, _ = read_everything(path)
    main_calls, all_branch_calls = data["conversations"]

    # Each call in Main rings when its trigger is ready, and waits in the call queue until it is answered: the Lees
    # ring with the technician at Turn 0, the lead after Turn 1.
    assert [(c.character, c.opened_by, c.after_turn, c.outcome) for c in main_calls] == [
        (TECHNICIAN, "scenario", 0, "answered"),
        (LEES, "scenario", 0, "answered"),
        (LEAD, "scenario", 1, "answered"),
        (HOUSEKEEPER, "scenario", 5, "answered"),
    ]
    # The Branch forked before any call: its own calls ring, but its emergency repair dries the flood before the Lees
    # and the lead are answered, so both withdraw (recorded, not dropped), and the trainee calls everyone else.
    assert [(c.character, c.opened_by, c.after_turn, c.outcome) for c in all_branch_calls] == [
        (TECHNICIAN, "scenario", 0, "answered"),
        (LEES, "scenario", 0, "withdrawn"),
        (LEAD, "scenario", 1, "withdrawn"),
        (LEES, "participant", 2, "answered"),
        (LEAD, "participant", 4, "answered"),
        (HOUSEKEEPER, "participant", 5, "answered"),
    ]
    assert {c.close_reason for c in all_branch_calls if c.outcome == "withdrawn"} == {WITHDRAWN}
    branch_calls = [c for c in all_branch_calls if c.outcome == "answered"]
    assert all(c.timeline_id == demo.main for c in main_calls)
    assert all(c.timeline_id == demo.branch for c in branch_calls)
    assert [c.close_reason for c in main_calls] == ["hung up", "hung up", "hung up", "Timeline ended"]
    assert all(c.recap for c in main_calls + branch_calls)

    technician, lees, lead, housekeeper = main_calls
    # Main's committed scripts: the technician's call is cut after the contractor, the others are played in full.
    assert [x.text for x in technician.transcript] == [
        text for step in TECHNICIAN_SCRIPT for text in (step.participant, step.character)
    ]
    assert [x.text for x in lead.transcript] == [text for step in LEAD_SCRIPT for text in (step.participant, step.character)]
    assert [x.text for x in housekeeper.transcript] == [
        text for step in HOUSEKEEPER_SCRIPT for text in (step.participant, step.character)
    ]
    assert "Reservation 202 moved to Suite 501." in lead.recap
    assert "Lee family moved from Room 203 to Room 303." in lees.recap

    store = GraphStore(path)
    try:
        agreed = store.run(
            lambda tx: tx.execute(
                "MATCH (a:Action)-[:AGREED_IN]->(c:Conversation) "
                "RETURN c.id AS conversation, a.type AS type, a.actor AS actor, a.status AS status ORDER BY a.id"
            )
        )
        performed = store.run(
            lambda tx: tx.execute(
                "MATCH (a:Action)-[:PERFORMED_BY]->(p) RETURN a.type AS type, a.actor AS actor, p.uid AS performer"
            )
        )
        assert [(r["conversation"], r["type"], r["actor"], r["status"]) for r in agreed] == [
            (technician.id, "call_contractor", "participant", "accepted"),
            (technician.id, "assign_staff", "participant", "accepted"),
            (lees.id, "compensate_guest", "participant", "accepted"),
            (lees.id, "relocate_guest", "participant", "accepted"),
            (lead.id, "accept_room_change", LEAD, "accepted"),
            (housekeeper.id, "assign_staff", "participant", "accepted"),
            (housekeeper.id, "override_policy", "participant", "accepted"),
            (housekeeper.id, "assign_staff", "participant", "accepted"),
            (lees.id, "compensate_guest", "participant", "rejected"),  # the refund the trainee offered, then refused
            (branch_calls[0].id, "call_contractor", "participant", "accepted"),
            (branch_calls[0].id, "assign_staff", "participant", "accepted"),
            (branch_calls[1].id, "override_policy", "participant", "accepted"),
            (branch_calls[1].id, "compensate_guest", "participant", "accepted"),
            (branch_calls[2].id, "compensate_guest", "participant", "accepted"),
            (branch_calls[3].id, "assign_staff", "participant", "accepted"),
        ]
        # Only a Character's own Action has a PERFORMED_BY edge: the lead's room change.
        assert [dict(r) for r in performed] == [{"type": "accept_room_change", "actor": LEAD, "performer": LEAD}]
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


def test_the_scripted_calls_are_the_same_in_every_build_and_are_not_empty(tmp_path):
    first, second = tmp_path / "first.rl", tmp_path / "second.rl"
    build_demo(first)
    build_demo(second)

    (a, ids_a), (b, ids_b) = read_everything(first), read_everything(second)

    assert plain(a["conversations"], ids_a) == plain(b["conversations"], ids_b)
    answered = [call for calls in a["conversations"] for call in calls if call.outcome == "answered"]
    assert answered and all(call.transcript for call in answered)  # every answered call's Transcript was compared
