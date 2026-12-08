"""Hotel Scenario, through the Engine seam: contractor and staff assignments, overtime and fatigue."""

import pytest

from consequence.engine import Accepted, Engine, Rejected
from consequence.graph_store import GraphStore
from consequence.scenarios.hotel import HOTEL
from idling import PATIENT_HOTEL


@pytest.fixture
def game(tmp_path):
    store = GraphStore(tmp_path / "hotel-ops.rl")
    engine = Engine(store, PATIENT_HOTEL)
    yield engine, engine.start_run(seed=1).timeline_id
    store.close()


def prop(engine, timeline, uid, name):
    return next(e.props[name] for e in engine.world_view(timeline).entities if e.id == uid)


def assign(staff, task, target):
    return {"staff": staff, "task": task, "target": target}


def test_an_emergency_contractor_costs_1500_and_records_the_repair_time(game):
    engine, timeline = game

    result = engine.submit(timeline, "call_contractor", {"urgency": "emergency"})

    assert isinstance(result, Accepted)
    assert [e.type for e in result.cascade[:2]] == ["contractor_called", "budget_changed"]
    assert result.cascade[0].summary == "An emergency contractor was called: the repair needs 20 minutes"
    assert result.cascade[1].summary == "The emergency contractor cost 1500: hotel budget 5000 -> 3500"
    assert prop(engine, timeline, "hotel", "contractor_called") is True
    assert prop(engine, timeline, "hotel", "repair_minutes_needed") == 10  # 20, less the Turn's own 10 minutes
    assert prop(engine, timeline, "hotel", "budget") == 3500


def test_a_standard_contractor_costs_500_and_needs_120_minutes(game):
    engine, timeline = game
    result = engine.submit(timeline, "call_contractor", {"urgency": "standard"})
    assert result.cascade[0].summary == "A standard contractor was called: the repair needs 120 minutes"
    assert result.cascade[0].changes[1].after == 120
    assert prop(engine, timeline, "hotel", "repair_minutes_needed") == 110  # the Turn's clock already took 10
    assert prop(engine, timeline, "hotel", "budget") == 4500


def test_a_contractor_cannot_be_called_twice(game):
    engine, timeline = game
    engine.submit(timeline, "call_contractor", {"urgency": "standard"})

    result = engine.submit(timeline, "call_contractor", {"urgency": "emergency"})

    assert isinstance(result, Rejected)
    assert result.reasons == ["a contractor has already been called"]
    assert prop(engine, timeline, "hotel", "budget") == 4500


def test_a_contractor_the_hotel_cannot_afford_is_rejected(game):
    engine, timeline = game
    for guest in ("guest-lee", "guest-ana", "guest-okafor"):
        engine.submit(timeline, "compensate_guest", {"guest": guest, "kind": "meal", "amount": 1400})
    assert prop(engine, timeline, "hotel", "budget") == 800

    result = engine.submit(timeline, "call_contractor", {"urgency": "emergency"})

    assert result.reasons == ["an emergency contractor costs 1500 but the hotel budget is 800"]


def test_assigning_staff_adds_hours_without_overtime_up_to_the_cap(game):
    engine, timeline = game

    result = engine.submit(timeline, "assign_staff", assign("staff-housekeeper", "prepare_room", "room-303"))

    assert result.cascade[0].type == "staff_assigned"
    assert result.cascade[0].summary == "Housekeeper was assigned to prepare Room 303: hours worked 6 -> 10"
    assert prop(engine, timeline, "staff-housekeeper", "hours_worked") == 10
    assert prop(engine, timeline, "room-303", "prepared") is True
    assert prop(engine, timeline, "hotel", "budget") == 5000


def test_going_over_the_overtime_cap_costs_pay_and_adds_fatigue_that_lowers_served_guests_satisfaction(game):
    engine, timeline = game
    engine.submit(timeline, "override_policy", {"policy": "policy-overtime"})
    engine.submit(timeline, "assign_staff", assign("staff-desk", "guest_services", "guest-ana"))

    result = engine.submit(timeline, "assign_staff", assign("staff-desk", "guest_services", "guest-lee"))

    assert [e.type for e in result.cascade[:6]] == [
        "staff_assigned",
        "overtime_incurred",
        "staff_fatigued",
        "satisfaction_changed",  # Lee's +5 for personal attention
        "satisfaction_changed",  # Ana's -4 for a tired clerk
        "satisfaction_changed",  # Lee's -4
    ]
    assert result.cascade[1].summary == (
        "Front desk clerk worked 4 hours over the 10 hour cap, so overtime pay cost 200: hotel budget 5000 -> 4800"
    )
    assert result.cascade[2].summary == "Front desk clerk is more tired after 4 overtime hours: fatigue 0 -> 20"
    assert [e.summary for e in result.cascade[4:6]] == [
        "Ana lost 4 satisfaction: Front desk clerk is more tired and serves them worse",
        "Lee family lost 4 satisfaction: Front desk clerk is more tired and serves them worse",
    ]
    assert prop(engine, timeline, "staff-desk", "hours_worked") == 14
    assert prop(engine, timeline, "staff-desk", "fatigue") == 20
    # Each Turn's clock also costs a stranded guest 5 (the override is a Turn too): Ana 70 - 5 + 5 - 5, then - 4 - 5;
    # Lee 70 - 5 - 5, then + 5 - 4 - 5.
    assert prop(engine, timeline, "guest-ana", "satisfaction") == 56
    assert prop(engine, timeline, "guest-lee", "satisfaction") == 56


def test_good_service_raises_satisfaction(game):
    engine, timeline = game
    result = engine.submit(timeline, "assign_staff", assign("staff-desk", "guest_services", "guest-ana"))
    assert result.cascade[1].summary == "Ana regained 5 satisfaction: Front desk clerk gave them personal attention"
    assert prop(engine, timeline, "guest-ana", "satisfaction") == 70  # +5 service, -5 for the Turn stranded


def test_lifting_the_overtime_cap_only_permits_overtime_which_still_costs_pay_and_fatigue(game):
    engine, timeline = game
    engine.submit(timeline, "override_policy", {"policy": "policy-overtime"})
    assert prop(engine, timeline, "hotel", "reputation") == 68  # 70, less 2 for the override

    first = engine.submit(timeline, "assign_staff", assign("staff-housekeeper", "prepare_room", "room-303"))
    second = engine.submit(timeline, "assign_staff", assign("staff-housekeeper", "prepare_room", "room-501"))

    assert "overtime_incurred" not in [e.type for e in first.cascade]  # 6 -> 10: within the cap's value
    assert [e.type for e in second.cascade[:3]] == ["staff_assigned", "overtime_incurred", "staff_fatigued"]
    assert second.cascade[1].summary == (
        "Housekeeper worked 4 hours over the 10 hour cap, so overtime pay cost 200: hotel budget 5000 -> 4800"
    )
    assert prop(engine, timeline, "staff-housekeeper", "hours_worked") == 14
    assert prop(engine, timeline, "staff-housekeeper", "fatigue") == 20
    assert prop(engine, timeline, "hotel", "budget") == 4800


def test_an_assignment_past_the_overtime_cap_is_refused_until_the_cap_is_lifted(game):
    engine, timeline = game
    engine.submit(timeline, "assign_staff", assign("staff-housekeeper", "prepare_room", "room-303"))
    before = engine.world_view(timeline)

    refused = engine.submit(timeline, "assign_staff", assign("staff-housekeeper", "prepare_room", "room-501"))

    assert isinstance(refused, Rejected)
    assert refused.reasons == ["Housekeeper would go past the 10-hour overtime cap (lift the cap to allow overtime)"]
    assert engine.world_view(timeline) == before

    engine.submit(timeline, "override_policy", {"policy": "policy-overtime"})
    allowed = engine.submit(timeline, "assign_staff", assign("staff-housekeeper", "prepare_room", "room-501"))

    assert allowed.status == "accepted"
    assert allowed.cascade[1].type == "overtime_incurred"


def test_maintenance_assists_the_repair_only_after_a_contractor_is_called(game):
    engine, timeline = game
    task = assign("staff-maintenance", "assist_repair", "hotel")

    early = engine.submit(timeline, "assign_staff", task)
    assert early.reasons == ["there is no repair to assist: no contractor has been called"]

    engine.submit(timeline, "call_contractor", {"urgency": "standard"})
    result = engine.submit(timeline, "assign_staff", task)

    assert result.cascade[0].summary == (
        "Maintenance technician was assigned to assist the repair: hours worked 6 -> 10; "
        "the repair now needs 100 minutes"
    )
    assert prop(engine, timeline, "hotel", "repair_minutes_needed") == 90  # 120 - 10 - 10 - 10


@pytest.mark.parametrize(
    ("params", "reasons"),
    [
        (assign("staff-nobody", "prepare_room", "room-303"), ["there is no staff member staff-nobody"]),
        (assign("staff-desk", "prepare_room", "room-999"), ["there is no room room-999"]),
        (assign("staff-desk", "prepare_room", "room-201"), ["Room 201 is out of service"]),
        (assign("staff-desk", "guest_services", "room-303"), ["there is no guest room-303"]),
        (assign("staff-desk", "assist_repair", "hotel"), ["only maintenance can assist the repair"]),
        (assign("staff-maintenance", "assist_repair", "room-303"), ["assist_repair targets the hotel"]),
    ],
)
def test_impossible_assignments_are_rejected(game, params, reasons):
    engine, timeline = game
    engine.submit(timeline, "call_contractor", {"urgency": "standard"})
    before = engine.world_view(timeline)

    result = engine.submit(timeline, "assign_staff", params)

    assert isinstance(result, Rejected) and result.reasons == reasons
    assert engine.world_view(timeline) == before


def test_overtime_pay_the_hotel_cannot_afford_rejects_the_assignment(game):
    engine, timeline = game
    engine.submit(timeline, "compensate_guest", comp_meal("guest-okafor", 4900))
    assert prop(engine, timeline, "hotel", "budget") == 100
    engine.submit(timeline, "override_policy", {"policy": "policy-overtime"})
    engine.submit(timeline, "assign_staff", assign("staff-desk", "prepare_room", "room-303"))
    before = engine.world_view(timeline)

    result = engine.submit(timeline, "assign_staff", assign("staff-desk", "prepare_room", "room-303"))

    assert isinstance(result, Rejected)
    assert result.reasons == ["4 hours of overtime would cost 200 but the hotel budget is 100"]
    assert engine.world_view(timeline) == before


def comp_meal(guest, amount):
    return {"guest": guest, "kind": "meal", "amount": amount}
