"""Hotel Scenario, through the Engine seam: the Wedding party lead is a Character who can accept a room change."""

from dataclasses import replace

import pytest

from consequence.engine import Engine
from consequence.graph_store import GraphStore
from consequence.scenario import EntitySpec, World
from consequence.scenarios.hotel import HOTEL, AcceptRoomChange, build_world
from idling import IDLE_ACTIONS

LEAD = "guest-vip-lead"


@pytest.fixture
def store(tmp_path):
    s = GraphStore(tmp_path / "hotel-lead.rl")
    yield s
    s.close()


def quiet(engine, timeline):
    """Decline the calls that ring at Turn 0 (the technician, then the Lee family), so the line is free for the lead."""
    while (call := engine.current_conversation(timeline)) is not None and call.status == "ringing":
        engine.decline_conversation(call.id)
    return timeline


@pytest.fixture
def game(store):
    engine = Engine(store, HOTEL)
    return engine, quiet(engine, engine.start_run(seed=1).timeline_id)


def as_lead(engine, timeline, action_type, params):
    """The lead acts only through an open call with them: open one if none is, then submit."""
    call = engine.current_conversation(timeline) or engine.open_conversation(timeline, LEAD)
    return engine.submit(timeline, action_type, params, actor=LEAD, conversation_id=call.id)


def reserved(engine, timeline, reservation):
    return [r.target for r in engine.world_view(timeline).relationships if r.type == "RESERVED" and r.source == reservation]


def test_the_wedding_party_lead_is_a_character_who_may_only_accept_a_room_change():
    lead = next(c for c in HOTEL.characters if c.entity == LEAD)
    assert (lead.entity, lead.name, lead.action_types) == (LEAD, "Wedding party lead", ("accept_room_change",))
    performers = {a.name: a.performer for a in HOTEL.action_types}
    assert performers.pop("accept_room_change") == "character"
    assert set(performers.values()) == {"participant"}


def test_the_lead_moves_a_reservation_to_a_free_room_and_it_is_honoured_at_t_plus_60(game):
    engine, timeline = game

    result = as_lead(engine, timeline, "accept_room_change", {"reservation": "res-202", "room": "room-303"})

    assert result.status == "accepted"
    assert result.actor == LEAD
    moved = result.cascade[0]
    assert moved.type == "room_change_accepted"
    assert moved.summary == "Wedding party lead accepted Room 303 for Reservation 202 instead of Room 202"
    assert [(c.kind, c.entity, c.property, c.before, c.after) for c in moved.changes] == [
        ("unlink", "res-202", "RESERVED", "room-202", None),
        ("link", "res-202", "RESERVED", None, "room-303"),
    ]
    assert reserved(engine, timeline, "res-202") == ["room-303"]

    # Five more Turns, preparing the room the party now expects; the party arrives at T+60.
    for action in IDLE_ACTIONS[:5]:
        last = engine.submit(timeline, action["type"], action["params"])
        assert last.status == "accepted"
    assert last.ended

    resolved = next(
        e for e in last.cascade if e.type == "vip_reservation_resolved" and e.changes[0].entity == "res-202"
    )
    assert resolved.summary == "Reservation 202 honoured: Wedding party lead checked in to Room 303"
    lead_room = [r.target for r in engine.world_view(timeline).relationships if r.type == "STAYS_IN" and r.source == LEAD]
    assert lead_room == ["room-303"]


@pytest.mark.parametrize(
    ("params", "reasons"),
    [
        ({"reservation": "res-202", "room": "room-201"}, ["Room 201 is flooded"]),
        ({"reservation": "res-202", "room": "room-301"}, ["Room 301 is occupied"]),
        ({"reservation": "res-202", "room": "room-203"}, ["Room 203 is flooded", "Room 203 is occupied",
                                                          "Room 203 is reserved by another reservation"]),
        ({"reservation": "res-202", "room": "room-202"}, ["Reservation 202 already has Room 202"]),
        ({"reservation": "res-999", "room": "room-303"}, ["there is no reservation res-999"]),
        ({"reservation": "res-202", "room": "room-999"}, ["there is no room room-999"]),
        ({"reservation": "guest-lee", "room": "hotel"}, ["there is no reservation guest-lee", "there is no room hotel"]),
    ],
)
def test_the_lead_cannot_accept_a_room_that_is_not_free_and_in_service(game, params, reasons):
    engine, timeline = game
    result = as_lead(engine, timeline, "accept_room_change", params)
    assert result.status == "rejected"
    assert result.reasons == reasons
    assert reserved(engine, timeline, "res-202") == ["room-202"]


def test_a_room_that_is_dry_but_out_of_service_is_refused(store):
    def world():
        base = build_world()
        entities = [
            replace(e, props={**e.props, "in_service": False}) if e.uid == "room-303" else e for e in base.entities
        ]
        return World(entities, base.relationships)

    engine = Engine(store, replace(HOTEL, build_world=world))
    timeline = quiet(engine, engine.start_run(seed=1).timeline_id)
    result = as_lead(engine, timeline, "accept_room_change", {"reservation": "res-202", "room": "room-303"})
    assert result.reasons == ["Room 303 is out of service"]


def test_the_lead_speaks_only_for_booked_vip_reservations(store):
    def world():
        base = build_world()
        extra = [
            EntitySpec("res-ordinary", "Reservation", {"name": "Reservation 9", "vip": False, "status": "booked"}),
            EntitySpec("res-done", "Reservation", {"name": "Reservation 8", "vip": True, "status": "honoured"}),
        ]
        return World([*base.entities, *extra], base.relationships)

    engine = Engine(store, replace(HOTEL, build_world=world))
    timeline = quiet(engine, engine.start_run(seed=1).timeline_id)

    ordinary = as_lead(engine, timeline, "accept_room_change", {"reservation": "res-ordinary", "room": "room-303"})
    done = as_lead(engine, timeline, "accept_room_change", {"reservation": "res-done", "room": "room-303"})

    assert ordinary.reasons == ["Reservation 9 is not a VIP reservation"]
    assert done.reasons == ["Reservation 8 is already honoured"]


def test_the_participant_cannot_accept_a_room_change_for_the_party(game):
    engine, timeline = game
    result = engine.submit(timeline, "accept_room_change", {"reservation": "res-202", "room": "room-303"})
    assert result.status == "rejected"
    assert result.reasons == ["the Participant may not accept_room_change"]


def test_the_lead_cannot_call_a_contractor(game):
    engine, timeline = game
    result = as_lead(engine, timeline, "call_contractor", {"urgency": "emergency"})
    assert result.reasons == ["Wedding party lead may not call_contractor"]


def test_suggestions_never_offer_the_leads_action(game):
    engine, timeline = game
    character_types = {a.name for a in HOTEL.action_types if a.performer == "character"}
    seen = {s.type for s in engine.suggested_actions(timeline)}
    engine.submit(timeline, "relocate_guest", {"guest": "guest-lee", "room": "room-303"})
    engine.submit(timeline, "call_contractor", {"urgency": "emergency"})
    seen |= {s.type for s in engine.suggested_actions(timeline)}
    assert seen
    assert not seen & character_types


def test_a_reservation_moved_to_the_suite_keeps_it_and_no_two_parties_share_a_room(game):
    engine, timeline = game

    moved = as_lead(engine, timeline, "accept_room_change", {"reservation": "res-204", "room": "room-501"})
    assert moved.status == "accepted"
    prepared = engine.submit(
        timeline, "assign_staff", {"staff": "staff-housekeeper", "task": "prepare_room", "target": "room-501"}
    )
    assert prepared.status == "accepted"
    for action in IDLE_ACTIONS[:1] + IDLE_ACTIONS[2:5]:
        last = engine.submit(timeline, action["type"], action["params"])
        assert last.status == "accepted"
    assert last.ended

    outcomes = {
        e.changes[0].entity: e.summary for e in last.cascade if e.type == "vip_reservation_resolved"
    }
    assert outcomes["res-204"] == "Reservation 204 honoured: Wedding guest checked in to Suite 501"
    assert "upgraded" not in outcomes["res-202"]
    stays = [r for r in engine.world_view(timeline).relationships if r.type == "STAYS_IN"]
    rooms = [r.target for r in stays]
    assert len(rooms) == len(set(rooms)), f"two parties share a room: {sorted(rooms)}"


def test_a_guest_cannot_be_relocated_into_a_room_the_lead_has_taken_for_the_party(game):
    engine, timeline = game
    as_lead(engine, timeline, "accept_room_change", {"reservation": "res-202", "room": "room-303"})

    result = engine.submit(timeline, "relocate_guest", {"guest": "guest-lee", "room": "room-303"})

    assert result.status == "rejected"


def test_the_leads_persona_is_stressed_but_reasonable_and_keeps_the_party_together():
    lead = next(c for c in HOTEL.characters if c.entity == LEAD)
    persona = lead.persona.lower()
    for trait in ("stressed", "reasonable", "together", "floor 3", "suite", "bumped"):
        assert trait in persona, trait


def test_the_leads_briefing_covers_the_partys_rooms_the_free_rooms_and_the_time_left(game):
    engine, timeline = game

    briefing = engine.character_briefing(timeline, LEAD)

    # The party's reservations and the state of their rooms.
    for known in ("Reservation 202", "Reservation 203", "Reservation 204", "Room 202", "Room 203", "Room 204",
                  "flooded", "for you", "Wedding guest"):
        assert known in briefing, known
    # Rooms free right now: dry, in service, nobody in them and not reserved.
    free = briefing[briefing.index("free right now"):]
    assert "Room 303" in free and "Suite 501" in free
    for taken in ("Room 201", "Room 301", "Room 302"):
        assert taken not in free, taken
    assert "60 minutes" in briefing


def test_the_leads_briefing_omits_what_the_lead_would_not_know(game):
    engine, timeline = game
    engine.submit(timeline, "relocate_guest", {"guest": "guest-lee", "room": "room-303"})

    briefing = engine.character_briefing(timeline, LEAD)

    # No other guests, no satisfaction, no budget, no staff, no reputation or policies.
    for unknown in ("Lee family", "Ana", "Okafor", "Duarte", "satisfaction", "70", "budget", "5000",
                    "Duty manager", "Front desk", "Housekeeper", "Maintenance", "fatigue", "reputation",
                    "No refunds", "Overtime", "contractor"):
        assert unknown not in briefing, unknown
    # Room 303 is now occupied, so it is no longer offered as free; the clock has moved on.
    assert "Room 303" not in briefing[briefing.index("free right now"):]
    assert "50 minutes" in briefing


def test_the_leads_briefing_and_tool_name_the_ids_an_agreement_must_use(game):
    # Live check (2026-12-02): the lead proposed reservation "203" and room "303", which validation refused.
    engine, timeline = game

    briefing = engine.character_briefing(timeline, LEAD)

    for uid in ("res-202", "res-203", "res-204", "room-303", "room-501"):
        assert uid in briefing, uid
    schema = AcceptRoomChange.model_json_schema()["properties"]
    assert "res-202" in schema["reservation"]["description"]
    assert "room-303" in schema["room"]["description"]


def test_the_promised_suite_is_lost_if_it_misses_the_checkin_deadline(game):
    engine, timeline = game
    moved = as_lead(engine, timeline, "accept_room_change", {"reservation": "res-202", "room": "room-501"})
    assert moved.status == "accepted"
    # Spend the rest of the shift on other guests while the promised suite stays unprepared.
    for turn in range(2, 9):
        result = engine.submit(timeline, "compensate_guest", {"guest": "guest-lee", "kind": "meal", "amount": 10})
        assert result.status == "accepted"
        assert result.ended is (turn == 8)
        if turn == 6:
            assert "waiting at the desk for Suite 501" in engine.character_briefing(timeline, "staff-housekeeper")
            assert "awaiting housekeeping" in engine.character_briefing(timeline, LEAD)
    assert result.end_reason == "Check-in closed at T+80 min: Reservation 202 bumped"
    outcome = next(e for e in result.cascade if e.type == "vip_reservation_resolved")
    assert "Reservation 202 bumped" in outcome.summary
    assert "still unprepared at the check-in deadline" in outcome.summary
    assert all(
        link.source != LEAD or link.type != "STAYS_IN" for link in engine.world_view(timeline).relationships
    )


def test_a_delayed_checkin_on_a_branch_links_to_the_inherited_promise(game):
    engine, timeline = game
    committed = as_lead(engine, timeline, "accept_room_change", {"reservation": "res-202", "room": "room-501"})
    assert committed.status == "accepted"
    promise = committed.cascade[0]
    branch = engine.fork(timeline, committed.turn).timeline_id
    for _ in range(6):
        result = engine.submit(branch, "compensate_guest", {"guest": "guest-lee", "kind": "meal", "amount": 10})
        assert result.status == "accepted"
    assert result.turn == 7
    delayed = next(e for e in result.cascade if e.type == "vip_checkin_delayed")
    assert delayed.origin.id == promise.id
    assert engine.history(branch).turns[-1].cascade == result.cascade
