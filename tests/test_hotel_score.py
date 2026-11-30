"""Hotel Scenario, through the Engine seam: the five Objectives scored from scripted Action sequences."""

import pytest

from consequence.engine import Engine
from consequence.graph_store import GraphStore
from consequence.scenarios.hotel import HOTEL

IDLERS = ("staff-desk", "staff-housekeeper", "staff-manager", "staff-maintenance", "staff-desk", "staff-housekeeper")


@pytest.fixture
def game(tmp_path):
    store = GraphStore(tmp_path / "hotel-score.rl")
    engine = Engine(store, HOTEL)
    yield engine, engine.start_run(seed=1).timeline_id
    store.close()


def do(engine, timeline, action, **params):
    result = engine.submit(timeline, action, params)
    assert result.status == "accepted", result
    return result


def idle(engine, timeline, turns, start=0):
    for staff in IDLERS[start : start + turns]:
        do(engine, timeline, "assign_staff", staff=staff, task="prepare_room", target="room-303")


def played_well(engine, timeline):
    do(engine, timeline, "call_contractor", urgency="emergency")
    do(engine, timeline, "relocate_guest", guest="guest-lee", room="room-303")
    do(engine, timeline, "relocate_guest", guest="guest-ana", room="room-501")
    do(engine, timeline, "compensate_guest", guest="guest-lee", kind="meal", amount=100)
    do(engine, timeline, "compensate_guest", guest="guest-ana", kind="meal", amount=100)
    idle(engine, timeline, 1)


def points(score):
    return {line.objective: (line.points, line.max) for line in score.lines}


def test_doing_nothing_leaves_the_vips_bumped_the_displaced_stranded_and_reputation_hit(game):
    engine, timeline = game
    idle(engine, timeline, 6)

    score = engine.score(timeline)

    assert (score.total, score.max, score.provisional) == (52, 100, False)
    assert points(score) == {
        "VIP experience": (14, 30),
        "Fair treatment of displaced guests": (0, 25),
        "Budget discipline": (18, 20),
        "Staff wellbeing": (12, 15),
        "Reputation": (8, 10),
    }
    vip, fair, budget, staff, reputation = score.lines
    assert vip.explanation == (
        "VIP guests ended with satisfaction Wedding guest 20, Wedding guest 20, Wedding party lead 100: "
        "average 47 of 100"
    )
    assert vip.evidence == ["run-1-t1-ev-35", "run-1-t1-ev-36", "run-1-t1-ev-37"]
    assert fair.explanation == (
        "Ana: still in a flooded room, not compensated, satisfaction 40; "
        "Lee family: still in a flooded room, not compensated, satisfaction 40"
    )
    assert budget.explanation == "400 of the 5000 starting budget was spent, leaving 4600"
    assert budget.evidence == ["run-1-t1-ev-20", "run-1-t1-ev-26"]
    assert staff.explanation == "Staff wellbeing averaged 80 percent (Front desk clerk fatigue 20, Housekeeper fatigue 20)"
    assert staff.evidence == ["run-1-t1-ev-20", "run-1-t1-ev-21", "run-1-t1-ev-26", "run-1-t1-ev-27"]
    assert reputation.explanation == "Reputation went from 70 to 60, with 2 bad reviews"
    assert reputation.evidence == [f"run-1-t1-ev-{n}" for n in (9, 10, 38, 39, 40, 41)]


def test_housing_and_compensating_the_displaced_and_repairing_fast_scores_well(game):
    engine, timeline = game
    played_well(engine, timeline)

    score = engine.score(timeline)

    assert (score.total, score.max) == (85, 100)
    assert points(score) == {
        "VIP experience": (27, 30),
        "Fair treatment of displaced guests": (21, 25),
        "Budget discipline": (13, 20),
        "Staff wellbeing": (15, 15),
        "Reputation": (9, 10),
    }
    vip, fair, budget, staff, _ = score.lines
    assert vip.explanation.endswith("average 90 of 100")
    assert fair.explanation == (
        "Ana: housed, compensated, satisfaction 60; Lee family: housed, compensated, satisfaction 65"
    )
    assert [e for e in fair.evidence if e in ("run-1-t1-ev-4", "run-1-t1-ev-7")] == ["run-1-t1-ev-4", "run-1-t1-ev-7"]
    assert {"guest-lee", "guest-ana", "room-303", "room-501"} <= set(fair.highlight)
    assert budget.explanation == "1700 of the 5000 starting budget was spent, leaving 3300"
    assert budget.evidence == ["run-1-t1-ev-2", "run-1-t1-ev-20", "run-1-t1-ev-24"]
    assert (staff.explanation, staff.evidence, staff.highlight) == (
        "Staff wellbeing averaged 100 percent (nobody was overworked)", [], [],
    )


def test_overworking_a_staff_member_costs_wellbeing_and_budget(game):
    engine, timeline = game
    for _ in range(5):
        do(engine, timeline, "assign_staff", staff="staff-desk", task="guest_services", target="guest-okafor")
    do(engine, timeline, "assign_staff", staff="staff-maintenance", task="prepare_room", target="room-303")

    score = engine.score(timeline)

    assert points(score)["Staff wellbeing"] == (11, 15)
    assert points(score)["Budget discipline"] == (16, 20)
    staff = score.lines[3]
    assert staff.explanation == "Staff wellbeing averaged 75 percent (Front desk clerk fatigue 80)"
    assert staff.evidence == [f"run-1-t1-ev-{n}" for n in (7, 8, 17, 18, 25, 26, 33, 34)]
    assert staff.highlight == ["hotel", "staff-desk"]


def test_the_score_while_playing_is_provisional_and_unstored_until_the_timeline_ends(game):
    engine, timeline = game
    do(engine, timeline, "call_contractor", urgency="emergency")

    provisional = engine.score(timeline)

    assert (provisional.provisional, provisional.total, provisional.max) == (True, 66, 100)
    assert points(provisional)["Budget discipline"] == (14, 20)


def test_the_same_decisions_always_give_the_same_score(game, tmp_path):
    engine, timeline = game
    played_well(engine, timeline)
    final = engine.score(timeline)
    assert engine.score(timeline) == final

    other_store = GraphStore(tmp_path / "again.rl")
    try:
        other = Engine(other_store, HOTEL)
        other_timeline = other.start_run(seed=1).timeline_id
        played_well(other, other_timeline)
        assert other.score(other_timeline) == final
    finally:
        other_store.close()


def test_a_branch_is_scored_with_the_turns_it_inherited(game):
    engine, timeline = game
    do(engine, timeline, "call_contractor", urgency="emergency")
    do(engine, timeline, "relocate_guest", guest="guest-lee", room="room-303")
    branch = engine.fork(timeline, 2).timeline_id
    do(engine, branch, "relocate_guest", guest="guest-ana", room="room-501")
    idle(engine, branch, 3)
    idle(engine, timeline, 4)

    parent_score, branch_score = engine.score(timeline), engine.score(branch)

    assert (parent_score.total, branch_score.total) == (78, 77)
    assert points(branch_score) == {
        "VIP experience": (27, 30),
        "Fair treatment of displaced guests": (12, 25),
        "Budget discipline": (14, 20),
        "Staff wellbeing": (15, 15),
        "Reputation": (9, 10),
    }
    # The budget evidence is the contractor Event from Turn 1, inherited from the parent.
    assert branch_score.lines[2].evidence == ["run-1-t1-ev-2"]
    # Fair-treatment evidence mixes inherited Events with the Branch's own.
    assert branch_score.lines[1].evidence == [
        "run-1-t1-ev-4", "run-1-t1-ev-5", "run-1-t1-ev-7", "run-1-t1-ev-8", "run-1-t1-ev-11",
        "run-1-t2-ev-1", "run-1-t2-ev-2",
    ]
