"""Hotel Scenario, through the Engine seam: the cast of the voice-first play (ADR-0005).

The maintenance technician rings at Turn 0 about the burst pipe. The Lee family ring once his call has ended,
while they are still in a flooded room. The wedding party lead rings after Turn 1 while the party's rooms are
out of service. The housekeeper never rings: the trainee reaches her. Each Character knows only its briefing,
may be offered only its own concessions, and has a short script whose agreements validate.
"""

import pytest

from consequence.character_service import CharacterService
from consequence.engine import HUNG_UP, Engine
from consequence.graph_store import GraphStore
from consequence.llm import ChatReply
from consequence.scenario import PARTICIPANT
from consequence.scenarios.hotel import HOTEL, HOUSEKEEPER, LEAD, LEES, TECHNICIAN
from consequence.scripted import ScriptExhausted, play_next

SIX_ACTION_TYPES = {
    "relocate_guest", "compensate_guest", "assign_staff", "call_contractor", "override_policy", "accept_room_change",
}


@pytest.fixture
def store(tmp_path):
    s = GraphStore(tmp_path / "hotel-cast.rl")
    yield s
    s.close()


@pytest.fixture
def game(store):
    engine = Engine(store, HOTEL)
    return engine, engine.start_run(seed=1).timeline_id


def ringing(engine, timeline, character):
    call = engine.current_conversation(timeline)
    assert call is not None and (call.character, call.status) == (character, "ringing"), call
    return call


def decline(engine, timeline, character):
    engine.decline_conversation(ringing(engine, timeline, character).id)


def play(engine, timeline, call_id):
    """Play the call's script in full, confirming every agreement as it is offered (each one fully validated),
    then hang up. Stops early if a Turn ends the Timeline, which closes the call. Returns each agreement as
    (status, type, params, actor)."""
    results = []
    while engine.conversation(call_id).status == "open":
        try:
            step = play_next(engine, call_id)
        except ScriptExhausted:
            engine.close_conversation(call_id, HUNG_UP)
            break
        if step.proposal is not None:
            result = engine.submit(
                timeline, step.proposal.type, step.proposal.params, actor=step.actor, conversation_id=call_id
            )
            results.append((result.status, step.proposal.type, step.proposal.params, result.actor))
    return results


def answer_and_play(engine, timeline, character):
    call = ringing(engine, timeline, character)
    engine.answer_conversation(call.id)
    return play(engine, timeline, call.id)


# The cast


def test_the_cast_is_the_technician_the_lees_the_housekeeper_and_the_lead_in_priority_order():
    assert [(c.entity, c.name) for c in HOTEL.characters] == [
        (TECHNICIAN, "Maintenance technician"),
        (LEES, "Lee family"),
        (HOUSEKEEPER, "Housekeeper"),
        (LEAD, "Wedding party lead"),
    ]
    assert [c.action_types for c in HOTEL.characters] == [(), (), (), ("accept_room_change",)]
    assert HOTEL.characters[2].opening_trigger is None


@pytest.mark.parametrize(
    ("character", "scope"),
    [
        (TECHNICIAN, ("call_contractor", "assign_staff")),
        (LEES, ("relocate_guest", "compensate_guest", "override_policy")),
        (HOUSEKEEPER, ("assign_staff", "override_policy")),
        (LEAD, ("compensate_guest",)),
    ],
)
def test_each_character_has_its_own_concession_scope(character, scope):
    spec = next(c for c in HOTEL.characters if c.entity == character)
    assert spec.participant_action_types == scope


def test_every_persona_is_neutral_about_who_placed_the_call():
    for character in HOTEL.characters:
        assert character.persona
        assert "calling" not in character.persona


# Triggers and their order


def test_the_technician_rings_at_turn_0_about_the_burst_pipe_and_the_lees_wait_behind_him(game):
    engine, timeline = game

    call = ringing(engine, timeline, TECHNICIAN)

    assert (call.opened_by, call.after_turn) == ("scenario", 0)
    assert call.opening_reason == "A pipe has burst on floor 2: Room 201, Room 202, Room 203 and Room 204 are flooded"
    assert [w.uid for w in engine.waiting(timeline)] == [LEES]


@pytest.mark.parametrize("ending", ["declined", "hung up"])
def test_the_lees_ring_as_soon_as_the_technicians_call_ends_while_they_are_stranded(game, ending):
    engine, timeline = game
    call = ringing(engine, timeline, TECHNICIAN)
    if ending == "declined":
        engine.decline_conversation(call.id)
    else:
        engine.answer_conversation(call.id)
        engine.close_conversation(call.id, HUNG_UP)

    lees = ringing(engine, timeline, LEES)

    assert lees.opening_reason == "The Lee family are still in flooded Room 203"
    assert engine.waiting(timeline) == []


def test_the_lees_do_not_ring_once_they_were_moved_and_the_lead_rings_instead(game):
    engine, timeline = game
    call = ringing(engine, timeline, TECHNICIAN)
    engine.answer_conversation(call.id)
    moved = engine.submit(timeline, "relocate_guest", {"guest": LEES, "room": "room-303"})
    assert moved.status == "accepted"

    engine.close_conversation(call.id, HUNG_UP)

    assert ringing(engine, timeline, LEAD).after_turn == 1


def test_ready_characters_ring_in_priority_order_technician_then_lees_then_lead(game):
    engine, timeline = game
    call = ringing(engine, timeline, TECHNICIAN)
    engine.answer_conversation(call.id)
    engine.submit(timeline, "call_contractor", {"urgency": "standard"}, conversation_id=call.id)

    # Turn 1 has passed with the technician still on the line: the Lees and the lead both wait, in order.
    assert [w.uid for w in engine.waiting(timeline)] == [LEES, LEAD]

    engine.close_conversation(call.id, HUNG_UP)
    decline(engine, timeline, LEES)

    assert ringing(engine, timeline, LEAD).opening_reason.startswith("The wedding party's reserved rooms are out of service")


def test_the_housekeeper_never_rings_but_can_be_reached_whenever_no_call_is_going(game):
    engine, timeline = game
    decline(engine, timeline, TECHNICIAN)
    decline(engine, timeline, LEES)
    engine.submit(timeline, "call_contractor", {"urgency": "standard"})
    decline(engine, timeline, LEAD)
    engine.submit(timeline, "assign_staff", {"staff": HOUSEKEEPER, "task": "prepare_room", "target": "room-501"})

    assert engine.current_conversation(timeline) is None
    assert engine.waiting(timeline) == []
    assert [c.uid for c in engine.reachable(timeline)] == [TECHNICIAN, LEES, HOUSEKEEPER, LEAD]


# Briefings: only what each Character would know, with entity ids


def test_the_technicians_briefing_has_the_leak_the_repair_and_the_contractors_but_no_guests_or_budget(game):
    engine, timeline = game

    briefing = engine.character_briefing(timeline, TECHNICIAN)

    for known in (
        "Room 201 [id room-201]", "Room 204 [id room-204]", "No contractor has been called yet",
        "standard contractor costs 500 and needs 120 minutes", "emergency contractor costs 1500 and needs 20 minutes",
        "[id staff-maintenance]", "assist_repair", "takes 10 minutes off", "6 hours", "60 minutes",
    ):
        assert known in briefing
    for unknown in ("guest-", "Lee", "res-", "Reservation", "budget", "5000", "satisfaction", "Housekeeper"):
        assert unknown not in briefing


def test_the_technicians_briefing_follows_the_repair(game):
    engine, timeline = game
    engine.submit(timeline, "call_contractor", {"urgency": "standard"})

    briefing = engine.character_briefing(timeline, TECHNICIAN)

    assert "A contractor is on the job: 110 minutes of work left" in briefing
    assert "No contractor has been called yet" not in briefing


def test_the_lees_briefing_has_their_room_and_what_they_were_offered_but_nothing_of_the_hotels_business(game):
    engine, timeline = game

    before = engine.character_briefing(timeline, LEES)
    engine.submit(timeline, "compensate_guest", {"guest": LEES, "kind": "meal", "amount": 100})
    after = engine.character_briefing(timeline, LEES)

    for known in ("[id guest-lee]", "Room 203 [id room-203]", "flooded", "No refunds [id policy-no-refunds]", "room-303"):
        assert known in before
    assert "Nothing has been offered to you yet" in before
    assert "Compensation worth 100 while you wait to be moved" in after
    for briefing in (before, after):
        for unknown in ("budget", "5000", "staff-", "res-", "Wedding", "contractor", "Ana", "Okafor", "satisfaction"):
            assert unknown not in briefing


def test_the_housekeepers_briefing_has_her_hours_the_rooms_and_the_guests_but_not_the_money(game):
    engine, timeline = game

    briefing = engine.character_briefing(timeline, HOUSEKEEPER)

    for known in (
        "[id staff-housekeeper]", "worked 6 hours", "overtime cap of 10 hours", "takes you to 10 hours, within your cap",
        "Suite 501 [id room-501]", "Room 303 [id room-303]", "Room 201 [id room-201]", "flooded",
        "Lee family [id guest-lee]",
    ):
        assert known in briefing
    for unknown in ("budget", "5000", "1500", "contractor", "satisfaction", "res-"):
        assert unknown not in briefing


def test_the_housekeeper_hears_when_one_more_job_would_put_her_over_her_hours(game):
    engine, timeline = game
    engine.submit(timeline, "assign_staff", {"staff": HOUSEKEEPER, "task": "prepare_room", "target": "room-501"})

    over = engine.character_briefing(timeline, HOUSEKEEPER)
    engine.submit(timeline, "override_policy", {"policy": "policy-overtime"})
    lifted = engine.character_briefing(timeline, HOUSEKEEPER)

    assert "worked 10 hours" in over
    assert "takes you to 14 hours: 4 hours over your cap" in over
    assert "Suite 501 [id room-501] (ready, prepared)" in over
    assert "The overtime cap [id policy-overtime] is lifted for today" in lifted


# Scoped tools


class Recording:
    def __init__(self):
        self.tools = []

    def converse(self, system, messages, tools):
        self.tools.append([t.name for t in tools])
        return ChatReply("Right.")


@pytest.mark.parametrize(
    ("character", "tools"),
    [
        (TECHNICIAN, ["assign_staff", "call_contractor", "end_conversation"]),
        (LEES, ["relocate_guest", "compensate_guest", "override_policy", "end_conversation"]),
        (HOUSEKEEPER, ["assign_staff", "override_policy", "end_conversation"]),
        (LEAD, ["accept_room_change", "compensate_guest", "end_conversation"]),
    ],
)
def test_each_character_is_offered_only_its_own_tools(game, character, tools):
    engine, timeline = game
    decline(engine, timeline, TECHNICIAN)
    decline(engine, timeline, LEES)
    call = engine.open_conversation(timeline, character)
    provider = Recording()

    CharacterService(provider).say(engine, call.id, "Hello")

    assert provider.tools == [tools]


# Scripts


def test_the_technicians_script_agrees_the_contractor_and_his_help_on_the_repair(game):
    engine, timeline = game

    results = answer_and_play(engine, timeline, TECHNICIAN)

    assert results == [
        ("accepted", "call_contractor", {"urgency": "standard"}, PARTICIPANT),
        ("accepted", "assign_staff", {"staff": TECHNICIAN, "task": "assist_repair", "target": "hotel"}, PARTICIPANT),
    ]


def test_the_lees_script_compensates_them_then_moves_them(game):
    engine, timeline = game
    decline(engine, timeline, TECHNICIAN)

    results = answer_and_play(engine, timeline, LEES)

    assert results == [
        ("accepted", "compensate_guest", {"guest": LEES, "kind": "meal", "amount": 100}, PARTICIPANT),
        ("accepted", "relocate_guest", {"guest": LEES, "room": "room-303"}, PARTICIPANT),
    ]


def test_the_housekeepers_script_pushes_back_over_her_hours_until_the_cap_is_lifted(game):
    engine, timeline = game
    decline(engine, timeline, TECHNICIAN)
    decline(engine, timeline, LEES)
    call = engine.open_conversation(timeline, HOUSEKEEPER)

    results = play(engine, timeline, call.id)

    spec = next(c for c in HOTEL.characters if c.entity == HOUSEKEEPER)
    assert spec.script[0].proposal is None and "cap" in spec.script[0].character
    assert results == [
        ("accepted", "override_policy", {"policy": "policy-overtime"}, PARTICIPANT),
        ("accepted", "assign_staff", {"staff": HOUSEKEEPER, "task": "prepare_room", "target": "room-501"}, PARTICIPANT),
    ]


def test_every_scripted_agreement_keeps_to_what_its_character_can_agree():
    """A scope names Action types, not staff or policies, so the scripts are held to the rest here."""
    allowed = {
        TECHNICIAN: lambda t, p: t == "call_contractor" or (t == "assign_staff" and p["staff"] == TECHNICIAN
                                                             and p["task"] == "assist_repair"),
        LEES: lambda t, p: (t in ("relocate_guest", "compensate_guest") and p["guest"] == LEES)
        or (t == "override_policy" and p["policy"] == "policy-no-refunds"),
        HOUSEKEEPER: lambda t, p: (t == "assign_staff" and p["staff"] == HOUSEKEEPER
                                   and p["task"] in ("prepare_room", "guest_services"))
        or (t == "override_policy" and p["policy"] == "policy-overtime"),
        LEAD: lambda t, p: t == "accept_room_change" or (t == "compensate_guest" and p["guest"] == LEAD),
    }
    for character in HOTEL.characters:
        assert character.script, character.name
        for step in character.script:
            if step.proposal is not None:
                assert allowed[character.entity](step.proposal.type, step.proposal.params), (character.name, step)


def test_a_scripted_play_through_of_the_whole_cast_reaches_all_six_action_types(game):
    """No LLM: the technician rings, then the Lees, then the lead, and the trainee reaches the housekeeper.
    Every agreement offered is confirmed until the VIP party arrives and the Timeline ends."""
    engine, timeline = game

    by_call = {}
    for character in (TECHNICIAN, LEES, LEAD):
        by_call[character] = answer_and_play(engine, timeline, character)
    assert engine.current_conversation(timeline) is None
    housekeeper = engine.open_conversation(timeline, HOUSEKEEPER)
    by_call[HOUSEKEEPER] = play(engine, timeline, housekeeper.id)

    assert all(r[0] == "accepted" for results in by_call.values() for r in results)
    history = engine.history(timeline)
    assert [t.action.type for t in history.turns] == [
        "call_contractor", "assign_staff", "compensate_guest", "relocate_guest", "accept_room_change", "override_policy",
    ]
    assert {t.action.type for t in history.turns} == SIX_ACTION_TYPES
    assert engine.timeline_status(timeline).status == "ended"
    calls = engine.conversations(timeline)
    assert [(c.character, c.opened_by) for c in calls] == [
        (TECHNICIAN, "scenario"), (LEES, "scenario"), (LEAD, "scenario"), (HOUSEKEEPER, PARTICIPANT),
    ]
    # Every Turn was agreed in a call: each links to the call it was agreed in.
    agreed_in = {c.id: c.character for c in calls}
    assert [agreed_in[t.action.conversation_id] for t in history.turns] == [
        TECHNICIAN, TECHNICIAN, LEES, LEES, LEAD, HOUSEKEEPER,
    ]
    assert calls[-1].close_reason == "Timeline ended"


# Recaps


def test_the_technicians_recap_says_what_was_agreed_and_how_long_the_repair_still_needs(game):
    engine, timeline = game
    call = ringing(engine, timeline, TECHNICIAN)

    answer_and_play(engine, timeline, TECHNICIAN)

    recap = engine.conversation(call.id).recap
    assert recap.startswith("Agreed:\n- You agreed: A standard contractor was called")
    assert "- You agreed: Maintenance technician was assigned to assist the repair" in recap
    assert recap.endswith("Still open:\n- The repair needs 90 more minutes.")


def test_the_lees_recap_has_nothing_open_once_they_are_moved(game):
    engine, timeline = game
    decline(engine, timeline, TECHNICIAN)
    call = ringing(engine, timeline, LEES)

    answer_and_play(engine, timeline, LEES)

    recap = engine.conversation(call.id).recap
    assert "- You agreed: Lee family moved from Room 203 to Room 303." in recap
    assert recap.endswith("Nothing is still open.")


def test_the_lees_recap_says_they_are_still_stranded_if_nothing_was_agreed(game):
    engine, timeline = game
    decline(engine, timeline, TECHNICIAN)
    call = ringing(engine, timeline, LEES)
    engine.answer_conversation(call.id)
    engine.close_conversation(call.id, HUNG_UP)

    assert engine.conversation(call.id).recap == (
        "Nothing was agreed.\nStill open:\n- The Lee family are still in flooded Room 203."
    )
