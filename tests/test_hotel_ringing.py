"""Hotel Scenario, through the Engine seam: the Wedding party lead rings after Turn 1 while any of the party's
reserved rooms is out of service, and not once they are all fixed."""

from dataclasses import replace

import pytest

from consequence.engine import Engine
from consequence.graph_store import GraphStore
from consequence.scenario import World
from consequence.scenarios.hotel import HOTEL, LEAD, LEAD_PERSONA, build_world


@pytest.fixture
def store(tmp_path):
    s = GraphStore(tmp_path / "hotel-ringing.rl")
    yield s
    s.close()


def quiet(engine, timeline):
    """Decline the calls that ring at Turn 0 (the technician, then the Lee family), so the line is free for the lead."""
    while (call := engine.current_conversation(timeline)) is not None and call.status == "ringing":
        engine.decline_conversation(call.id)
    return timeline


def started(store, world=build_world):
    engine = Engine(store, replace(HOTEL, build_world=world))
    return engine, quiet(engine, engine.start_run(seed=1).timeline_id)


def move_lees(engine, timeline):
    assert engine.submit(timeline, "relocate_guest", {"guest": "guest-lee", "room": "room-303"}).status == "accepted"


def test_the_lead_rings_after_turn_1_about_the_party_rooms_out_of_service(store):
    engine, timeline = started(store)
    # Floor 2 is flooded from the start, but the lead only hears of it once the first Turn has passed.
    assert engine.current_conversation(timeline) is None

    move_lees(engine, timeline)

    ringing = engine.current_conversation(timeline)
    assert ringing is not None
    assert (ringing.character, ringing.opened_by, ringing.status, ringing.after_turn) == (LEAD, "scenario", "ringing", 1)
    assert ringing.opening_reason == (
        "The wedding party's reserved rooms are out of service: "
        "Room 202 (Reservation 202), Room 203 (Reservation 203), Room 204 (Reservation 204)"
    )


def test_the_persona_is_neutral_about_who_placed_the_call():
    # Who called is the Conversation's to say (opened_by), not the persona's.
    assert "on the phone with The Linden Hotel" in LEAD_PERSONA
    assert "calling" not in LEAD_PERSONA


def with_floor_2_dry() -> World:
    base = build_world()
    dry = {"flooded": False, "in_service": True}
    return replace(
        base,
        entities=[replace(e, props={**e.props, **dry}) if e.label == "Room" else e for e in base.entities],
    )


def test_the_lead_never_rings_while_every_party_room_is_in_service(store):
    engine, timeline = started(store, with_floor_2_dry)

    move_lees(engine, timeline)
    engine.submit(timeline, "call_contractor", {"urgency": "standard"})

    assert engine.current_conversation(timeline) is None
    assert engine.conversations(timeline) == []


def repair_under_way(minutes: int):
    def world() -> World:
        base = build_world()
        under_way = {"contractor_called": True, "repair_minutes_needed": minutes}
        return replace(
            base,
            entities=[replace(e, props={**e.props, **under_way}) if e.uid == "hotel" else e for e in base.entities],
        )

    return world


@pytest.mark.parametrize(("minutes", "rings"), [(10, False), (20, True)])
def test_the_lead_does_not_ring_if_the_rooms_were_repaired_during_turn_1(store, minutes, rings):
    engine, timeline = started(store, repair_under_way(minutes))

    move_lees(engine, timeline)

    repaired = engine.world_view(timeline)
    assert any(e.id == "hotel" and e.props["repaired"] is (not rings) for e in repaired.entities)
    assert (engine.current_conversation(timeline) is not None) is rings


def party_of_one() -> World:
    """Only the lead's own reservation, in flooded Room 202."""
    base = build_world()
    return replace(
        base,
        entities=[e for e in base.entities if e.uid not in ("res-203", "res-204")],
        relationships=[r for r in base.relationships if "res-203" not in (r.source, r.target)
                       and "res-204" not in (r.source, r.target)],
    )


@pytest.mark.parametrize(("lead_accepts", "rings"), [(True, False), (False, True)])
def test_the_lead_does_not_ring_once_the_party_was_resolved_first(store, lead_accepts, rings):
    engine, timeline = started(store, party_of_one)
    call = engine.open_conversation(timeline, LEAD)
    if lead_accepts:
        accepted = engine.submit(timeline, "accept_room_change", {"reservation": "res-202", "room": "room-303"}, actor=LEAD,
                                 conversation_id=call.id)
    else:
        accepted = engine.submit(timeline, "relocate_guest", {"guest": "guest-lee", "room": "room-303"})
    assert accepted.status == "accepted"
    # Turn 1 has passed, but the open call kept the trigger from ringing.
    assert engine.current_conversation(timeline) == engine.conversation(call.id)
    engine.close_conversation(call.id, "hung up")

    engine.submit(timeline, "call_contractor", {"urgency": "standard"})

    ringing = engine.current_conversation(timeline)
    assert (ringing is not None) is rings
    if rings:
        assert ringing.opening_reason == "The wedding party's reserved rooms are out of service: Room 202 (Reservation 202)"
