"""Hotel Scenario, through the Engine seam: the recap after a call with the Wedding party lead."""

from dataclasses import replace

import pytest

from consequence.engine import Engine
from consequence.graph_store import GraphStore
from consequence.scenario import World
from consequence.scenarios.hotel import HOTEL, LEAD, build_world


@pytest.fixture
def store(tmp_path):
    s = GraphStore(tmp_path / "hotel-recap.rl")
    yield s
    s.close()


def quiet(engine, timeline):
    """Decline the calls that ring at Turn 0 (the technician, then the Lee family), so the line is free for the lead."""
    while (call := engine.current_conversation(timeline)) is not None and call.status == "ringing":
        engine.decline_conversation(call.id)
    return timeline


@pytest.fixture
def call(store):
    """A game where the lead has rung after Turn 1 and the Participant has answered."""
    engine = Engine(store, HOTEL)
    timeline = quiet(engine, engine.start_run(seed=1).timeline_id)
    engine.submit(timeline, "compensate_guest", {"guest": "guest-ana", "kind": "meal", "amount": 20})
    ringing = engine.current_conversation(timeline)
    return engine, timeline, engine.answer_conversation(ringing.id).id


def test_the_recap_lists_the_accepted_changes_the_concession_and_the_reservation_still_flooded(call):
    engine, timeline, conversation = call
    lead = {"actor": LEAD, "conversation_id": conversation}
    assert engine.submit(timeline, "accept_room_change", {"reservation": "res-202", "room": "room-302"}, **lead).status == "rejected"
    assert engine.submit(timeline, "accept_room_change", {"reservation": "res-202", "room": "room-501"}, **lead).status == "accepted"
    assert engine.submit(timeline, "accept_room_change", {"reservation": "res-204", "room": "room-203"}, **lead).status == "rejected"
    conceded = engine.submit(
        timeline, "compensate_guest", {"guest": "guest-vip-lead", "kind": "meal", "amount": 40},
        conversation_id=conversation,
    )
    assert conceded.status == "accepted"

    closed = engine.close_conversation(conversation, "hung up")

    assert closed.recap == (
        "Agreed:\n"
        "- Reservation 202 moved to Suite 501.\n"
        f"- You agreed: {conceded.cascade[0].summary}.\n"
        "Still open:\n"
        "- Reservation 203 is still booked into Room 203 (flooded and out of service).\n"
        "- Reservation 204 is still booked into Room 204 (flooded and out of service)."
    )


def test_the_recap_with_one_change_accepted_and_one_flooded_reservation_left(call):
    engine, timeline, conversation = call
    lead = {"actor": LEAD, "conversation_id": conversation}
    engine.submit(timeline, "accept_room_change", {"reservation": "res-202", "room": "room-303"}, **lead)
    engine.submit(timeline, "accept_room_change", {"reservation": "res-204", "room": "room-501"}, **lead)

    closed = engine.close_conversation(conversation, "Character ended")

    assert closed.recap == (
        "Agreed:\n"
        "- Reservation 202 moved to Room 303.\n"
        "- Reservation 204 moved to Suite 501.\n"
        "Still open:\n"
        "- Reservation 203 is still booked into Room 203 (flooded and out of service)."
    )


def test_a_call_that_agreed_nothing_leaves_every_flooded_reservation_open(call):
    engine, _, conversation = call

    closed = engine.close_conversation(conversation, "hung up")

    assert closed.recap == (
        "Nothing was agreed.\n"
        "Still open:\n"
        "- Reservation 202 is still booked into Room 202 (flooded and out of service).\n"
        "- Reservation 203 is still booked into Room 203 (flooded and out of service).\n"
        "- Reservation 204 is still booked into Room 204 (flooded and out of service)."
    )


def test_a_call_with_every_party_room_in_service_says_nothing_is_open(store):
    def world():
        base = build_world()
        entities = [replace(e, props={**e.props, "in_service": True}) if e.uid.startswith("room-2") else e
                    for e in base.entities]
        return World(entities, base.relationships)

    engine = Engine(store, replace(HOTEL, build_world=world))
    timeline = quiet(engine, engine.start_run(seed=1).timeline_id)
    call = engine.open_conversation(timeline, LEAD)

    assert engine.close_conversation(call.id, "hung up").recap == "Nothing was agreed.\nNothing is still open."


def test_the_housekeepers_recap_says_what_she_will_do_whether_the_cap_was_lifted_and_what_is_left(store):
    from consequence.scenarios.hotel import HOUSEKEEPER

    engine = Engine(store, HOTEL)
    timeline = quiet(engine, engine.start_run(seed=1).timeline_id)
    call = engine.open_conversation(timeline, HOUSEKEEPER).id
    prepare = {"staff": HOUSEKEEPER, "task": "prepare_room", "target": "room-501"}
    assert engine.submit(timeline, "assign_staff", prepare, conversation_id=call).status == "accepted"
    refused = engine.submit(
        timeline, "assign_staff", {**prepare, "task": "guest_services", "target": "guest-lee"}, conversation_id=call
    )
    assert refused.status == "rejected"

    capped = engine.close_conversation(call, "hung up").recap

    assert capped == (
        "Agreed:\n"
        "- You agreed to have the housekeeper prepare Suite 501.\n"
        "Still open:\n"
        "- The overtime cap still stands, so the housekeeper can't take another job today."
    )

    quiet(engine, timeline)  # the lead rang after Turn 1
    call = engine.open_conversation(timeline, HOUSEKEEPER).id
    assert engine.submit(timeline, "override_policy", {"policy": "policy-overtime"}, conversation_id=call).status == "accepted"
    lee = {"staff": HOUSEKEEPER, "task": "guest_services", "target": "guest-lee"}
    assert engine.submit(timeline, "assign_staff", lee, conversation_id=call).status == "accepted"

    lifted = engine.close_conversation(call, "hung up").recap

    assert lifted == (
        "Agreed:\n"
        "- You agreed to lift the overtime cap.\n"
        "- You agreed to have the housekeeper look after the Lee family.\n"
        "Nothing is still open."
    )
