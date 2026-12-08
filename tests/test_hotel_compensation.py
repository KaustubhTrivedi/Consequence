"""Hotel Scenario, through the Engine seam: compensating guests and how it interacts with relocation."""

import pytest

from consequence.engine import Accepted, Engine, Rejected
from consequence.graph_store import GraphStore
from consequence.scenarios.hotel import HOTEL
from idling import PATIENT_HOTEL


@pytest.fixture
def game(tmp_path):
    store = GraphStore(tmp_path / "hotel-comp.rl")
    engine = Engine(store, PATIENT_HOTEL)
    yield engine, engine.start_run(seed=1).timeline_id
    store.close()


def prop(engine, timeline, uid, name):
    return next(e.props[name] for e in engine.world_view(timeline).entities if e.id == uid)


def comp(guest, kind, amount):
    return {"guest": guest, "kind": kind, "amount": amount}


def test_a_meal_restores_satisfaction_in_proportion_and_costs_budget(game):
    engine, timeline = game

    result = engine.submit(timeline, "compensate_guest", comp("guest-okafor", "meal", 100))

    assert isinstance(result, Accepted)
    assert [e.type for e in result.cascade[:3]] == ["guest_compensated", "satisfaction_changed", "budget_changed"]
    assert result.cascade[0].summary == "Mr. Okafor was given a meal worth 100"
    assert result.cascade[1].summary == "Mr. Okafor regained 10 satisfaction: compensation worth 100"
    assert result.cascade[2].summary == "Compensating Mr. Okafor cost 100: hotel budget 5000 -> 4900"
    assert prop(engine, timeline, "guest-okafor", "satisfaction") == 80
    assert prop(engine, timeline, "hotel", "budget") == 4900


def test_satisfaction_never_exceeds_100(game):
    engine, timeline = game
    engine.submit(timeline, "compensate_guest", comp("guest-okafor", "upgrade", 500))
    assert prop(engine, timeline, "guest-okafor", "satisfaction") == 100
    assert prop(engine, timeline, "hotel", "budget") == 4500


def test_discount_is_a_refund_blocked_by_no_refunds_policy_until_overridden(game):
    engine, timeline = game

    blocked = engine.submit(timeline, "compensate_guest", comp("guest-lee", "discount", 100))
    assert isinstance(blocked, Rejected)
    assert blocked.reasons == ["a discount is a refund and the No refunds policy is active"]

    engine.submit(timeline, "override_policy", {"policy": "policy-no-refunds"})
    result = engine.submit(timeline, "compensate_guest", comp("guest-lee", "discount", 100))

    assert isinstance(result, Accepted)
    assert result.cascade[1].summary == (
        "Lee family's compensation worth 100 was banked as 10 points of credit against being moved: credit 0 -> 10"
    )
    assert result.cascade[2].summary == (
        "Compensating Lee family cost 150 (100 plus a 50 refund fee): hotel budget 5000 -> 4850"
    )


def test_compensation_beyond_the_budget_is_rejected(game):
    engine, timeline = game
    result = engine.submit(timeline, "compensate_guest", comp("guest-lee", "meal", 6000))
    assert isinstance(result, Rejected)
    assert result.reasons == ["compensation of 6000 exceeds the hotel budget of 5000"]
    assert prop(engine, timeline, "hotel", "budget") == 5000


@pytest.mark.parametrize(
    ("params", "reason"),
    [
        (comp("guest-nobody", "meal", 10), "there is no guest guest-nobody"),
    ],
)
def test_compensating_an_unknown_guest_is_rejected(game, params, reason):
    engine, timeline = game
    result = engine.submit(timeline, "compensate_guest", params)
    assert isinstance(result, Rejected) and result.reasons == [reason]


def test_nonpositive_amount_fails_the_schema_check(game):
    engine, timeline = game
    assert isinstance(engine.submit(timeline, "compensate_guest", comp("guest-lee", "meal", 0)), Rejected)


def test_compensating_a_stranded_guest_is_banked_as_credit_not_satisfaction(game):
    engine, timeline = game

    result = engine.submit(timeline, "compensate_guest", comp("guest-lee", "meal", 100))

    assert [e.type for e in result.cascade[:3]] == ["guest_compensated", "compensation_credited", "budget_changed"]
    assert prop(engine, timeline, "guest-lee", "satisfaction") == 65  # 70 minus 5 for the Turn spent stranded
    assert prop(engine, timeline, "guest-lee", "relocation_credit") == 10


def test_credit_offsets_the_relocation_loss_and_is_consumed(game):
    engine, timeline = game
    engine.submit(timeline, "compensate_guest", comp("guest-lee", "meal", 100))

    result = engine.submit(timeline, "relocate_guest", {"guest": "guest-lee", "room": "room-303"})

    assert [e.type for e in result.cascade[:2]] == ["guest_relocated", "compensation_credit_used"]
    assert result.cascade[1].summary == (
        "Lee family's compensation covered 10 of the 10 satisfaction the move cost: credit 10 -> 0"
    )
    assert prop(engine, timeline, "guest-lee", "satisfaction") == 65
    assert prop(engine, timeline, "guest-lee", "relocation_credit") == 0


def test_a_small_credit_only_offsets_part_of_the_relocation_loss(game):
    engine, timeline = game
    engine.submit(timeline, "compensate_guest", comp("guest-lee", "meal", 30))

    result = engine.submit(timeline, "relocate_guest", {"guest": "guest-lee", "room": "room-303"})

    assert [e.type for e in result.cascade[:3]] == [
        "guest_relocated", "compensation_credit_used", "satisfaction_changed",
    ]
    assert result.cascade[1].summary == (
        "Lee family's compensation covered 3 of the 10 satisfaction the move cost: credit 3 -> 0"
    )
    assert result.cascade[2].summary == "Lee family lost 7 satisfaction: moved with only 3 points of credit"
    assert prop(engine, timeline, "guest-lee", "satisfaction") == 58


def test_credit_is_used_once(game):
    engine, timeline = game
    engine.submit(timeline, "compensate_guest", comp("guest-lee", "meal", 100))
    engine.submit(timeline, "relocate_guest", {"guest": "guest-lee", "room": "room-303"})

    result = engine.submit(timeline, "relocate_guest", {"guest": "guest-lee", "room": "room-501"})

    assert result.cascade[1].summary == "Lee family lost 10 satisfaction: moved before being compensated"
    assert prop(engine, timeline, "guest-lee", "satisfaction") == 55


def test_relocation_without_compensation_says_so_and_compensating_afterwards_restores(game):
    engine, timeline = game
    moved = engine.submit(timeline, "relocate_guest", {"guest": "guest-lee", "room": "room-303"})
    assert moved.cascade[1].summary == "Lee family lost 10 satisfaction: moved before being compensated"

    engine.submit(timeline, "compensate_guest", comp("guest-lee", "meal", 100))

    assert prop(engine, timeline, "guest-lee", "satisfaction") == 70


def test_a_compensation_that_changes_nothing_emits_no_satisfaction_event(game):
    engine, timeline = game
    engine.submit(timeline, "compensate_guest", comp("guest-okafor", "meal", 300))

    result = engine.submit(timeline, "compensate_guest", comp("guest-okafor", "meal", 100))

    assert [e.type for e in result.cascade[:2]] == ["guest_compensated", "budget_changed"]
    assert prop(engine, timeline, "guest-okafor", "satisfaction") == 100


def test_overriding_a_policy_costs_reputation_and_deactivates_it(game):
    engine, timeline = game

    result = engine.submit(timeline, "override_policy", {"policy": "policy-no-refunds"})

    assert [e.type for e in result.cascade[:2]] == ["policy_overridden", "reputation_changed"]
    assert result.cascade[0].summary == "The No refunds policy was overridden"
    assert result.cascade[1].summary == (
        "Overriding the No refunds policy made the hotel look arbitrary: hotel reputation -2"
    )
    assert prop(engine, timeline, "policy-no-refunds", "active") is False
    assert prop(engine, timeline, "hotel", "reputation") == 68


def test_overriding_an_inactive_or_unknown_policy_is_rejected(game):
    engine, timeline = game
    engine.submit(timeline, "override_policy", {"policy": "policy-no-refunds"})

    again = engine.submit(timeline, "override_policy", {"policy": "policy-no-refunds"})
    unknown = engine.submit(timeline, "override_policy", {"policy": "policy-x"})

    assert again.reasons == ["the No refunds policy is not active"]
    assert unknown.reasons == ["there is no policy policy-x"]


def test_credit_beyond_the_cost_of_the_move_becomes_satisfaction_when_the_guest_is_moved(game):
    engine, timeline = game
    engine.submit(timeline, "compensate_guest", comp("guest-lee", "meal", 300))

    result = engine.submit(timeline, "relocate_guest", {"guest": "guest-lee", "room": "room-303"})

    assert [e.type for e in result.cascade[:3]] == ["guest_relocated", "compensation_credit_used", "satisfaction_changed"]
    assert result.cascade[1].summary == (
        "Lee family's compensation covered 10 of the 10 satisfaction the move cost: credit 30 -> 0; "
        "the other 20 points became satisfaction"
    )
    assert result.cascade[2].summary == (
        "Lee family regained 20 satisfaction: moved with 30 points of credit, 10 of them used on the move"
    )
    assert prop(engine, timeline, "guest-lee", "satisfaction") == 85
    assert prop(engine, timeline, "guest-lee", "relocation_credit") == 0


def test_credit_a_guest_never_used_becomes_satisfaction_when_the_repair_finishes(game):
    engine, timeline = game
    engine.submit(timeline, "compensate_guest", comp("guest-lee", "meal", 100))
    engine.submit(timeline, "call_contractor", {"urgency": "emergency"})

    result = engine.submit(
        timeline, "assign_staff", {"staff": "staff-desk", "task": "prepare_room", "target": "room-303"}
    )

    assert [e.type for e in result.cascade[-3:]] == [
        "repair_completed", "compensation_credit_converted", "satisfaction_changed",
    ]
    assert result.cascade[-2].summary == (
        "Lee family no longer needs to be moved, so 10 points of banked compensation credit "
        "became satisfaction: credit 10 -> 0"
    )
    assert result.cascade[-1].summary == "Lee family regained 10 satisfaction: their unused compensation credit"
    assert prop(engine, timeline, "guest-lee", "relocation_credit") == 0
    # 70 - 5 per Turn spent stranded (3 Turns) + 10 from the converted credit.
    assert prop(engine, timeline, "guest-lee", "satisfaction") == 65
    assert prop(engine, timeline, "guest-ana", "satisfaction") == 55
