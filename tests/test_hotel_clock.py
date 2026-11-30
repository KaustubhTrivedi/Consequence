"""Hotel Scenario, through the Engine seam: the clock, the repair finishing and the VIP party arriving."""

import pytest

from consequence.engine import Engine, TimelineEnded
from consequence.graph_store import GraphStore
from consequence.scenarios.hotel import HOTEL

# Staff cycled through so that idling a Turn costs nothing until the fifth one.
IDLERS = ("staff-desk", "staff-housekeeper", "staff-manager", "staff-maintenance", "staff-desk", "staff-housekeeper")


@pytest.fixture
def game(tmp_path):
    store = GraphStore(tmp_path / "hotel-clock.rl")
    engine = Engine(store, HOTEL)
    yield engine, engine.start_run(seed=1).timeline_id
    store.close()


def prop(engine, timeline, uid, name):
    return next(e.props[name] for e in engine.world_view(timeline).entities if e.id == uid)


def idle(engine, timeline, turns, start=0):
    """Let `turns` Turns pass doing nothing that matters (preparing a spare room)."""
    for staff in IDLERS[start : start + turns]:
        result = engine.submit(timeline, "assign_staff", {"staff": staff, "task": "prepare_room", "target": "room-303"})
        assert result.status == "accepted"


def types(result):
    return [e.type for e in result.cascade]


def test_each_turn_is_ten_minutes_and_the_timeline_ends_when_the_vip_party_arrives_at_t_plus_60(game):
    engine, timeline = game
    status = engine.timeline_status(timeline)
    assert (status.sim_time, status.turn_cap, status.turns_remaining, status.status) == (0, 6, 6, "active")

    idle(engine, timeline, 5)

    status = engine.timeline_status(timeline)
    assert (status.sim_time, status.turns_remaining, status.status) == (50, 1, "active")

    last = engine.submit(timeline, "assign_staff", {"staff": "staff-housekeeper", "task": "prepare_room", "target": "room-303"})

    assert (last.sim_time, last.ended, last.end_reason) == (60, True, "The VIP wedding party arrived at T+60 min")
    with pytest.raises(TimelineEnded):
        engine.submit(timeline, "override_policy", {"policy": "policy-no-refunds"})


def test_guests_stranded_in_flooded_rooms_lose_satisfaction_every_turn_until_moved(game):
    engine, timeline = game

    result = engine.submit(timeline, "assign_staff", {"staff": "staff-desk", "task": "prepare_room", "target": "room-303"})

    assert types(result) == ["staff_assigned", "clock_advanced", "satisfaction_changed", "satisfaction_changed"]
    assert [e.summary for e in result.cascade[2:]] == [
        "Ana lost 5 satisfaction: still in flooded Room 204",
        "Lee family lost 5 satisfaction: still in flooded Room 203",
    ]
    engine.submit(timeline, "relocate_guest", {"guest": "guest-lee", "room": "room-303"})
    assert prop(engine, timeline, "guest-lee", "satisfaction") == 55  # -5, then -10 for the move; no loss once moved

    engine.submit(timeline, "assign_staff", {"staff": "staff-manager", "task": "prepare_room", "target": "room-303"})

    assert prop(engine, timeline, "guest-lee", "satisfaction") == 55
    assert prop(engine, timeline, "guest-ana", "satisfaction") == 55  # still stranded: 70 - 5 * 3


def test_an_emergency_repair_finishes_after_20_minutes_and_returns_floor_2_to_service(game):
    engine, timeline = game

    first = engine.submit(timeline, "call_contractor", {"urgency": "emergency"})

    assert "repair_progressed" in types(first)
    assert next(e for e in first.cascade if e.type == "repair_progressed").summary == "The repair has 10 minutes to go"
    assert prop(engine, timeline, "room-202", "in_service") is False

    second = engine.submit(timeline, "assign_staff", {"staff": "staff-desk", "task": "prepare_room", "target": "room-303"})

    progressed = next(e for e in second.cascade if e.type == "repair_progressed")
    assert progressed.summary == "The repair work is done"
    assert second.cascade[-1].type == "repair_completed"
    assert second.cascade[-1].cause == progressed.id
    assert second.cascade[-1].summary == "The repair is finished: Room 201, Room 202, Room 203, Room 204 are back in service"
    for number in (201, 202, 203, 204):
        assert prop(engine, timeline, f"room-{number}", "flooded") is False
        assert prop(engine, timeline, f"room-{number}", "in_service") is True
    before = prop(engine, timeline, "guest-lee", "satisfaction")

    engine.submit(timeline, "assign_staff", {"staff": "staff-manager", "task": "prepare_room", "target": "room-303"})
    moved = engine.submit(timeline, "relocate_guest", {"guest": "guest-ana", "room": "room-201"})

    assert prop(engine, timeline, "guest-lee", "satisfaction") == before  # repaired: nothing left to lose
    assert moved.status == "accepted"


def test_a_standard_repair_is_still_going_when_the_vip_party_arrives(game):
    engine, timeline = game
    engine.submit(timeline, "call_contractor", {"urgency": "standard"})

    idle(engine, timeline, 5)

    assert prop(engine, timeline, "hotel", "repair_minutes_needed") == 60
    assert prop(engine, timeline, "hotel", "repaired") is False
    assert prop(engine, timeline, "room-202", "in_service") is False


def test_with_floor_2_still_flooded_the_vip_party_gets_the_suite_or_is_bumped(game):
    engine, timeline = game

    idle(engine, timeline, 6)

    summaries = [
        e.summary
        for e in engine.history(timeline).turns[-1].cascade
        if e.type in ("vip_party_arrived", "vip_reservation_resolved")
    ]
    assert summaries == [
        "The VIP wedding party arrived at T+60 min",
        "Reservation 202 upgraded: Room 202 is out of service, so Wedding party lead checked in to Suite 501",
        "Reservation 203 bumped: Room 203 is out of service and no better room is free, so Wedding guest was sent elsewhere",
        "Reservation 204 bumped: Room 204 is out of service and no better room is free, so Wedding guest was sent elsewhere",
    ]
    assert prop(engine, timeline, "res-202", "status") == "upgraded"
    assert prop(engine, timeline, "res-203", "status") == "bumped"
    assert prop(engine, timeline, "guest-vip-lead", "arrived") is True
    assert prop(engine, timeline, "guest-vip-2", "arrived") is False
    assert prop(engine, timeline, "guest-vip-lead", "satisfaction") == 100
    assert prop(engine, timeline, "guest-vip-2", "satisfaction") == 20
    assert prop(engine, timeline, "guest-vip-3", "satisfaction") == 20
    assert prop(engine, timeline, "hotel", "vip_arrived") is True


def test_a_repaired_hotel_with_the_stranded_guests_moved_honours_every_vip_reservation(game):
    engine, timeline = game
    engine.submit(timeline, "call_contractor", {"urgency": "emergency"})
    idle(engine, timeline, 1)
    engine.submit(timeline, "relocate_guest", {"guest": "guest-lee", "room": "room-303"})
    engine.submit(timeline, "relocate_guest", {"guest": "guest-ana", "room": "room-201"})

    idle(engine, timeline, 2, start=1)

    for number in (202, 203, 204):
        assert prop(engine, timeline, f"res-{number}", "status") == "honoured"
    assert [prop(engine, timeline, g, "satisfaction") for g in ("guest-vip-lead", "guest-vip-2", "guest-vip-3")] == [90, 90, 90]
    assert all(prop(engine, timeline, g, "arrived") for g in ("guest-vip-lead", "guest-vip-2", "guest-vip-3"))
    status = engine.timeline_status(timeline)
    assert (status.status, status.end_reason) == ("ended", "The VIP wedding party arrived at T+60 min")


def test_a_vip_already_at_full_satisfaction_gains_nothing_from_an_honoured_reservation(game):
    engine, timeline = game
    engine.submit(timeline, "compensate_guest", {"guest": "guest-vip-lead", "kind": "meal", "amount": 300})
    engine.submit(timeline, "call_contractor", {"urgency": "emergency"})
    engine.submit(timeline, "relocate_guest", {"guest": "guest-lee", "room": "room-303"})
    engine.submit(timeline, "relocate_guest", {"guest": "guest-ana", "room": "room-201"})
    idle(engine, timeline, 1)

    last = engine.submit(timeline, "assign_staff", {"staff": "staff-housekeeper", "task": "prepare_room", "target": "room-303"})

    assert [e.summary for e in last.cascade if e.type == "satisfaction_changed"] == [
        "Wedding guest regained 20 satisfaction: their reservation was honoured",
        "Wedding guest regained 20 satisfaction: their reservation was honoured",
    ]
    assert [prop(engine, timeline, g, "satisfaction") for g in ("guest-vip-lead", "guest-vip-2", "guest-vip-3")] == [100, 90, 90]


def test_a_bumped_vip_loses_50_from_where_they_were(game):
    engine, timeline = game
    engine.submit(timeline, "compensate_guest", {"guest": "guest-vip-2", "kind": "meal", "amount": 300})

    idle(engine, timeline, 5)

    assert prop(engine, timeline, "guest-vip-2", "satisfaction") == 50
    assert prop(engine, timeline, "guest-vip-3", "satisfaction") == 20
