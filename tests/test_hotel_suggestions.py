"""Hotel Scenario, through the Engine seam: suggested Actions follow the current state."""

import pytest

from consequence.engine import Engine
from consequence.graph_store import GraphStore
from consequence.scenarios.hotel import HOTEL


@pytest.fixture
def game(tmp_path):
    store = GraphStore(tmp_path / "hotel-suggest.rl")
    engine = Engine(store, HOTEL)
    yield engine, engine.start_run(seed=1).timeline_id
    store.close()


def labels(engine, timeline):
    return [s.label for s in engine.suggested_actions(timeline)]


def test_opening_suggestions_are_one_room_per_stranded_guest_and_the_contractor(game):
    engine, timeline = game
    assert [(s.type, s.params) for s in engine.suggested_actions(timeline)] == [
        ("relocate_guest", {"guest": "guest-lee", "room": "room-303"}),
        ("relocate_guest", {"guest": "guest-ana", "room": "room-501"}),
        ("call_contractor", {"urgency": "emergency"}),
    ]
    assert labels(engine, timeline)[2] == "Call an emergency contractor (1500)"


def test_relocated_unhappy_guests_are_offered_a_meal_and_the_contractor_unlocks_repair_help(game):
    engine, timeline = game
    engine.submit(timeline, "relocate_guest", {"guest": "guest-lee", "room": "room-303"})
    engine.submit(timeline, "call_contractor", {"urgency": "emergency"})

    suggestions = engine.suggested_actions(timeline)

    assert [(s.type, s.params) for s in suggestions] == [
        ("relocate_guest", {"guest": "guest-ana", "room": "room-501"}),
        ("compensate_guest", {"guest": "guest-lee", "kind": "meal", "amount": 100}),
        ("assign_staff", {"staff": "staff-maintenance", "task": "assist_repair", "target": "hotel"}),
    ]
    assert [s.label for s in suggestions][1:] == [
        "Give Lee family a meal worth 100",
        "Have Maintenance technician assist the repair",
    ]


def test_a_compensated_guest_is_no_longer_suggested_and_a_poor_hotel_gets_the_standard_contractor(game):
    engine, timeline = game
    for guest in ("guest-okafor", "guest-duarte"):
        engine.submit(timeline, "compensate_guest", {"guest": guest, "kind": "meal", "amount": 1800})
    assert [s.params for s in engine.suggested_actions(timeline)][-1] == {"urgency": "standard"}

    engine.submit(timeline, "compensate_guest", {"guest": "guest-lee", "kind": "meal", "amount": 500})
    engine.submit(timeline, "compensate_guest", {"guest": "guest-ana", "kind": "meal", "amount": 450})

    assert all(s.type != "call_contractor" for s in engine.suggested_actions(timeline))


def test_an_assignment_the_overtime_cap_would_refuse_is_not_suggested(game):
    engine, timeline = game
    engine.submit(timeline, "call_contractor", {"urgency": "standard"})
    engine.submit(timeline, "assign_staff", {"staff": "staff-maintenance", "task": "assist_repair", "target": "hotel"})

    assist = ("assign_staff", {"staff": "staff-maintenance", "task": "assist_repair", "target": "hotel"})
    assert assist not in [(s.type, s.params) for s in engine.suggested_actions(timeline)]

    engine.submit(timeline, "override_policy", {"policy": "policy-overtime"})
    assert assist in [(s.type, s.params) for s in engine.suggested_actions(timeline)]
