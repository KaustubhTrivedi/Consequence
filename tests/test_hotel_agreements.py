"""Hotel Scenario: who agrees what (agreement limits), Actions in plain words, briefings from history, and scripts
that check the world before they are played.

Each decision belongs to the person the trainee would realistically discuss it with (AGENTS.md, Experience): the
technician agrees only to his own help on the repair, the housekeeper only to her own work and the overtime cap, the
Lees only to what is theirs and the no-refunds policy, and the lead only to the party's guests.
"""

import pytest

from consequence.engine import HUNG_UP, Engine
from consequence.graph_store import GraphStore
from consequence.scenario import PARTICIPANT
from consequence.scenarios.hotel import HOTEL, HOUSEKEEPER, LEAD, LEES, TECHNICIAN
from consequence.scripted import ScriptOutdated, play_next


@pytest.fixture
def store(tmp_path):
    s = GraphStore(tmp_path / "hotel-agreements.rl")
    yield s
    s.close()


@pytest.fixture
def game(store):
    engine = Engine(store, HOTEL)
    timeline = engine.start_run(seed=1).timeline_id
    # The technician and then the Lees ring at Turn 0; the line is freed for whoever each test calls.
    for _ in range(2):
        engine.decline_conversation(engine.current_conversation(timeline).id)
    return engine, timeline


def in_call(engine, timeline, character):
    current = engine.current_conversation(timeline)
    if current is not None:
        engine.decline_conversation(current.id)
    return engine.open_conversation(timeline, character).id


def agree(engine, timeline, character, action_type, params, actor=PARTICIPANT):
    call = in_call(engine, timeline, character)
    return engine.submit(timeline, action_type, params, actor=actor, conversation_id=call)


ASSIST = {"staff": TECHNICIAN, "task": "assist_repair", "target": "hotel"}
PREPARE_501 = {"staff": HOUSEKEEPER, "task": "prepare_room", "target": "room-501"}


# Agreement limits: refused, with a reason the Character can pass on


@pytest.mark.parametrize(
    ("character", "action_type", "params", "reason"),
    [
        (TECHNICIAN, "assign_staff", PREPARE_501, "you'd need to ask the housekeeper about that"),
        (TECHNICIAN, "assign_staff", {"staff": TECHNICIAN, "task": "guest_services", "target": LEES},
         "the maintenance technician only agrees to helping with the repair"),
        (HOUSEKEEPER, "assign_staff", ASSIST, "you'd need to ask the maintenance technician about that"),
        (HOUSEKEEPER, "assign_staff", {"staff": "staff-desk", "task": "guest_services", "target": LEES},
         "you'd need to ask the front desk clerk about that"),
        (HOUSEKEEPER, "override_policy", {"policy": "policy-no-refunds"},
         "the no-refunds policy isn't for the housekeeper to settle"),
        (LEES, "override_policy", {"policy": "policy-overtime"}, "the overtime cap isn't for the Lee family to settle"),
        (LEES, "compensate_guest", {"guest": "guest-ana", "kind": "meal", "amount": 50},
         "you'd need to ask Ana about that"),
        (LEES, "relocate_guest", {"guest": "guest-okafor", "room": "room-303"}, "you'd need to ask Mr. Okafor about that"),
        (LEAD, "compensate_guest", {"guest": LEES, "kind": "meal", "amount": 50},
         "you'd need to ask the Lee family about that"),
    ],
)
def test_an_agreement_outside_the_characters_limits_is_refused_with_its_reason(game, character, action_type, params, reason):
    engine, timeline = game

    result = agree(engine, timeline, character, action_type, params)

    assert result.status == "rejected"
    assert result.reasons == [reason]
    [rejected] = engine.history(timeline).rejected_after
    assert rejected.conversation_id is not None and rejected.reasons == [reason]


@pytest.mark.parametrize(
    ("character", "action_type", "params"),
    [
        (TECHNICIAN, "call_contractor", {"urgency": "standard"}),
        (HOUSEKEEPER, "assign_staff", PREPARE_501),
        (HOUSEKEEPER, "assign_staff", {"staff": HOUSEKEEPER, "task": "guest_services", "target": LEES}),
        (HOUSEKEEPER, "override_policy", {"policy": "policy-overtime"}),
        (LEES, "override_policy", {"policy": "policy-no-refunds"}),
        (LEES, "compensate_guest", {"guest": LEES, "kind": "meal", "amount": 50}),
        (LEES, "relocate_guest", {"guest": LEES, "room": "room-303"}),
        (LEAD, "compensate_guest", {"guest": LEAD, "kind": "meal", "amount": 50}),
        (LEAD, "compensate_guest", {"guest": "guest-vip-3", "kind": "upgrade", "amount": 50}),
    ],
)
def test_an_agreement_within_the_characters_limits_is_accepted(game, character, action_type, params):
    engine, timeline = game

    assert agree(engine, timeline, character, action_type, params).status == "accepted"


def test_the_technician_agrees_to_his_own_help_once_a_contractor_is_on_site(game):
    engine, timeline = game
    call = in_call(engine, timeline, TECHNICIAN)
    engine.submit(timeline, "call_contractor", {"urgency": "standard"}, conversation_id=call)

    assert engine.submit(timeline, "assign_staff", ASSIST, conversation_id=call).status == "accepted"


def test_the_lead_agrees_room_changes_for_the_party(game):
    engine, timeline = game

    result = agree(engine, timeline, LEAD, "accept_room_change", {"reservation": "res-202", "room": "room-501"}, LEAD)

    assert result.status == "accepted"


def test_a_concession_outside_the_characters_scope_is_refused_even_submitted_directly(game):
    # The Lees' relocation is no business of the technician: even linked to the technician's call straight through
    # Engine.submit, bypassing the offers, it is refused and recorded, like a limit.
    engine, timeline = game

    result = agree(engine, timeline, TECHNICIAN, "relocate_guest", {"guest": LEES, "room": "room-303"})

    assert result.status == "rejected"
    assert result.reasons == ["Maintenance technician can't agree to relocate guest"]
    [record] = engine.history(timeline).rejected_after
    assert record.conversation_id is not None
    assert engine.history(timeline).turns == []


def test_limits_apply_only_in_calls_the_trainee_still_decides_anything_directly(game):
    engine, timeline = game

    assert engine.submit(timeline, "assign_staff", PREPARE_501).status == "accepted"


def test_every_scripted_agreement_is_within_its_characters_limits(game):
    engine, timeline = game

    def limits(character, proposal, actor):
        def check(world):
            world.actor = actor
            return character.agreement_limits(world, proposal.type, proposal.params)

        return engine.reading(timeline, check)

    for character in HOTEL.characters:
        for step in character.script:
            if step.proposal is None:
                continue
            actor = character.entity if step.proposal.type in character.action_types else PARTICIPANT
            assert limits(character, step.proposal, actor) == [], (character.name, step.proposal)


# Actions in plain words


@pytest.mark.parametrize(
    ("action_type", "params", "actor", "said"),
    [
        ("relocate_guest", {"guest": LEES, "room": "room-303"}, PARTICIPANT, "move the Lee family to Room 303"),
        ("compensate_guest", {"guest": LEAD, "kind": "meal", "amount": 200}, PARTICIPANT,
         "give the wedding party lead a meal worth 200"),
        ("compensate_guest", {"guest": "guest-ana", "kind": "upgrade", "amount": 150}, PARTICIPANT,
         "give Ana an upgrade worth 150"),
        ("compensate_guest", {"guest": LEES, "kind": "discount", "amount": 100}, PARTICIPANT,
         "give the Lee family a refund of 100"),
        ("assign_staff", PREPARE_501, PARTICIPANT, "have the housekeeper prepare Suite 501"),
        ("assign_staff", {"staff": HOUSEKEEPER, "task": "guest_services", "target": LEES}, PARTICIPANT,
         "have the housekeeper look after the Lee family"),
        ("assign_staff", ASSIST, PARTICIPANT, "have the maintenance technician help with the repair"),
        ("call_contractor", {"urgency": "standard"}, PARTICIPANT, "call the standard contractor, for 500"),
        ("call_contractor", {"urgency": "emergency"}, PARTICIPANT, "call the emergency contractor, for 1500"),
        ("override_policy", {"policy": "policy-no-refunds"}, PARTICIPANT, "waive the no-refunds policy"),
        ("override_policy", {"policy": "policy-overtime"}, PARTICIPANT, "lift the overtime cap"),
        ("accept_room_change", {"reservation": "res-202", "room": "room-501"}, LEAD,
         "take Suite 501 for Reservation 202"),
    ],
)
def test_every_action_type_is_described_in_plain_words(game, action_type, params, actor, said):
    engine, timeline = game

    assert engine.describe_action(timeline, action_type, params, actor) == said


@pytest.mark.parametrize(
    ("action_type", "params", "actor", "speaker", "said"),
    [
        ("assign_staff", {"staff": "staff-housekeeper", "task": "prepare_room", "target": "room-501"}, PARTICIPANT,
         "staff-housekeeper", "have me prepare Suite 501"),
        ("relocate_guest", {"guest": LEES, "room": "room-501"}, PARTICIPANT, LEES, "move us to Suite 501"),
        ("compensate_guest", {"guest": LEAD, "kind": "meal", "amount": 200}, PARTICIPANT, LEAD,
         "give me a meal worth 200"),
        # Anyone else is still named.
        ("relocate_guest", {"guest": LEES, "room": "room-501"}, PARTICIPANT, "staff-housekeeper",
         "move the Lee family to Suite 501"),
    ],
)
def test_a_character_speaks_of_itself_as_me_or_us(game, action_type, params, actor, speaker, said):
    engine, timeline = game

    assert engine.describe_action(timeline, action_type, params, actor, speaker=speaker) == said


def test_every_hotel_action_type_has_a_plain_description(game):
    engine, timeline = game
    described = {
        "relocate_guest": {"guest": LEES, "room": "room-303"},
        "compensate_guest": {"guest": LEES, "kind": "meal", "amount": 1},
        "assign_staff": ASSIST,
        "call_contractor": {"urgency": "standard"},
        "override_policy": {"policy": "policy-overtime"},
        "accept_room_change": {"reservation": "res-202", "room": "room-501"},
    }
    assert set(described) == {a.name for a in HOTEL.action_types}
    for action_type, params in described.items():
        said = engine.describe_action(timeline, action_type, params, PARTICIPANT)
        assert "_" not in said and "-" not in said.replace("no-refunds", ""), said


def test_an_unknown_id_is_described_without_failing(game):
    engine, timeline = game

    said = engine.describe_action(timeline, "relocate_guest", {"guest": "guest-nobody", "room": "room-999"}, PARTICIPANT)

    assert said == "move guest-nobody to room-999"


# Briefings


def test_the_lees_briefing_keeps_their_compensation_after_they_have_moved(game):
    engine, timeline = game
    engine.submit(timeline, "compensate_guest", {"guest": LEES, "kind": "meal", "amount": 100})
    engine.submit(timeline, "compensate_guest", {"guest": "guest-ana", "kind": "meal", "amount": 60})
    # Refused (no refunds while the policy stands): never given, so never in the briefing.
    engine.submit(timeline, "compensate_guest", {"guest": LEES, "kind": "discount", "amount": 70})
    engine.submit(timeline, "relocate_guest", {"guest": LEES, "room": "room-303"})

    briefing = engine.character_briefing(timeline, LEES)

    assert "- A meal worth 100." in briefing
    assert "60" not in briefing and "70" not in briefing
    assert "Room 303 [id room-303] on floor 3, which is dry" in briefing


def test_a_branch_briefs_the_lees_with_the_compensation_it_inherits(game):
    engine, timeline = game
    engine.submit(timeline, "compensate_guest", {"guest": LEES, "kind": "upgrade", "amount": 80})
    engine.submit(timeline, "compensate_guest", {"guest": LEES, "kind": "meal", "amount": 40})

    branch = engine.fork(timeline, 1).timeline_id
    briefing = engine.character_briefing(branch, LEES)

    assert "- An upgrade worth 80." in briefing
    assert "worth 40" not in briefing


def test_the_leads_briefing_names_the_lead_and_the_party_guests_by_id(game):
    engine, timeline = game

    briefing = engine.character_briefing(timeline, LEAD)

    assert "You are the Wedding party lead [id guest-vip-lead]." in briefing
    assert "for you [id guest-vip-lead]" in briefing
    for guest in ("Wedding guest [id guest-vip-2]", "Wedding guest [id guest-vip-3]"):
        assert guest in briefing


# Scripts check the world before a line is said


def test_the_lees_script_is_not_played_once_they_have_been_moved(game):
    engine, timeline = game
    engine.submit(timeline, "relocate_guest", {"guest": LEES, "room": "room-303"})
    call = in_call(engine, timeline, LEES)

    with pytest.raises(ScriptOutdated, match="The Lee family are no longer in a flooded room"):
        play_next(engine, call)

    assert engine.conversation(call).transcript == []


def test_the_lees_last_line_is_not_played_if_they_were_moved_during_the_call(game):
    engine, timeline = game
    call = in_call(engine, timeline, LEES)
    play_next(engine, call)
    play_next(engine, call)
    assert engine.submit(timeline, "relocate_guest", {"guest": LEES, "room": "room-501"}).status == "accepted"

    with pytest.raises(ScriptOutdated):
        play_next(engine, call)


@pytest.mark.parametrize(
    ("character", "change", "why"),
    [
        (TECHNICIAN, ("call_contractor", {"urgency": "emergency"}), "A contractor has already been called"),
        (LEAD, ("relocate_guest", {"guest": LEES, "room": "room-303"}), None),
        (HOUSEKEEPER, ("assign_staff", PREPARE_501), "The housekeeper has worked 10 hours, not 6"),
        (HOUSEKEEPER, ("override_policy", {"policy": "policy-overtime"}), "The overtime cap has already been lifted"),
    ],
)
def test_each_script_opens_only_while_its_first_lines_still_fit_the_world(game, character, change, why):
    engine, timeline = game
    engine.submit(timeline, *change)
    call = in_call(engine, timeline, character)

    if why is None:
        assert play_next(engine, call).remaining >= 0
    else:
        with pytest.raises(ScriptOutdated, match=why):
            play_next(engine, call)


def test_the_leads_script_is_not_played_once_reservation_202_has_a_room_in_service(game):
    engine, timeline = game
    agree(engine, timeline, LEAD, "accept_room_change", {"reservation": "res-202", "room": "room-501"}, LEAD)
    engine.close_conversation(engine.current_conversation(timeline).id, HUNG_UP)
    call = in_call(engine, timeline, LEAD)

    with pytest.raises(ScriptOutdated, match="Reservation 202 is no longer booked into a room out of service"):
        play_next(engine, call)


# The no-refunds line, and the guard sharing the writer job with the append

WAIVE_NO_REFUNDS = {"policy": "policy-no-refunds"}


def test_the_lees_policy_line_is_not_played_once_no_refunds_has_been_waived(game):
    engine, timeline = game
    call = in_call(engine, timeline, LEES)
    play_next(engine, call)
    assert engine.submit(timeline, "override_policy", WAIVE_NO_REFUNDS).status == "accepted"
    saved = engine.conversation(call).transcript

    with pytest.raises(ScriptOutdated, match="no-refunds policy has been waived"):
        play_next(engine, call)

    assert engine.conversation(call).transcript == saved


def test_a_turn_landing_after_the_script_is_read_cannot_make_a_stale_line_save(game, monkeypatch):
    engine, timeline = game
    call = in_call(engine, timeline, LEES)
    play_next(engine, call)
    saved = engine.conversation(call).transcript
    real = Engine.append_exchange

    def waived_first(self, *args, **kwargs):
        # The Turn lands after play_next has read the Transcript and picked the exchange, just before it saves.
        assert self.submit(timeline, "override_policy", WAIVE_NO_REFUNDS).status == "accepted"
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Engine, "append_exchange", waived_first)

    with pytest.raises(ScriptOutdated, match="no-refunds policy has been waived"):
        play_next(engine, call)

    assert engine.conversation(call).transcript == saved
