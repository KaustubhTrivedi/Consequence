"""Raw entity ids are never said aloud (aa8.23): briefings keep ids for tool parameters, the prompt says names, and the
engine swaps any id that still reaches a spoken or shown line for the entity's name."""

import re

import pytest
from pydantic import BaseModel

from consequence import wording
from consequence.character_service import CharacterService
from consequence.engine import Engine
from consequence.graph_store import GraphStore
from consequence.llm import ChatReply
from consequence.scenario import ActionType, Character, EntitySpec, Scenario, World
from consequence.scenarios.hotel import HOTEL

LEAD = "guest-vip-lead"


class Target(BaseModel):
    counter: str


def keepers_world() -> World:
    return World(
        [
            EntitySpec("counter-a", "Counter", {"name": "Counter A"}),
            EntitySpec("keeper", "Person", {"name": "Keeper"}),
            EntitySpec("nameless", "Thing"),
        ],
        [],
    )


def leaky_recap(world, agreed):
    return f"counter-a was poked by keeper, in the hotel. nameless stays. {len(agreed)} agreed."


KEEPERS = Scenario(
    "keepers",
    keepers_world,
    (ActionType("poke", "Poke a counter.", Target, lambda w, p: [], performer="character"),),
    characters=(
        Character("keeper", "Keeper", ("poke",), recap=leaky_recap),
        Character("nameless", "Nobody"),
    ),
)


class Provider:
    def __init__(self, text):
        self.text = text
        self.systems = []

    def converse(self, system, messages, tools):
        self.systems.append(system)
        return ChatReply(self.text)


@pytest.fixture
def store(tmp_path):
    s = GraphStore(tmp_path / "names.rl")
    yield s
    s.close()


def quiet(engine, timeline):
    while (call := engine.current_conversation(timeline)) is not None and call.status == "ringing":
        engine.decline_conversation(call.id)
    return timeline


def test_say_names_swaps_whole_ids_longest_first_and_capitalises_a_sentence_start():
    names = {"room-20": "Room 20", "room-203": "Room 203", "guest-lee": "the Lee family"}

    said = wording.say_names(names, "Moving room-203 now. guest-lee agreed; room-2031 and xroom-20 stay. room-20, too.")

    assert said == "Moving Room 203 now. The Lee family agreed; room-2031 and xroom-20 stay. Room 20, too."


def test_an_id_that_is_a_plain_word_is_left_alone_since_it_cant_be_told_from_the_word():
    assert wording.say_names({"hotel": "Grand Hotel", "room-1": "Room 1"}, "the hotel, room-1") == "the hotel, Room 1"


def test_say_names_leaves_text_alone_when_there_is_nothing_to_swap():
    assert wording.say_names({}, "room-203") == "room-203"


def test_the_entity_name_property_is_the_default_spoken_name_and_a_nameless_entity_keeps_its_id(store):
    engine = Engine(store, KEEPERS)
    timeline = engine.start_run(seed=1).timeline_id

    assert engine.spoken_names(timeline) == {"counter-a": "Counter A", "keeper": "Keeper"}


def test_a_scenario_hook_overrides_the_name_and_a_failing_hook_falls_back_to_it(store):
    def hook(world, uid):
        if uid == "keeper":
            raise RuntimeError("bug")
        return "the counter" if uid == "counter-a" else None

    engine = Engine(store, Scenario("k", keepers_world, spoken_name=hook))
    timeline = engine.start_run(seed=1).timeline_id

    assert engine.spoken_names(timeline) == {"counter-a": "the counter", "keeper": "Keeper"}


def test_a_characters_reply_never_carries_a_raw_id_into_the_transcript(store):
    engine = Engine(store, KEEPERS)
    timeline = engine.start_run(seed=1).timeline_id
    call = engine.open_conversation(timeline, "keeper")

    reply = CharacterService(Provider("I will poke counter-a for you.")).say(engine, call.id, "Hello.")

    assert reply.text == "I will poke Counter A for you."
    assert [x.text for x in engine.conversation(call.id).transcript][-1] == "I will poke Counter A for you."


def test_the_recap_swaps_ids_for_names(store):
    engine = Engine(store, KEEPERS)
    timeline = engine.start_run(seed=1).timeline_id
    call = engine.open_conversation(timeline, "keeper")

    closed = engine.close_conversation(call.id, "hung up")

    assert closed.recap == "Counter A was poked by keeper, in the hotel. nameless stays. 0 agreed."


def test_the_hotel_lead_says_names_not_ids_and_is_told_to(store):
    engine = Engine(store, HOTEL)
    timeline = quiet(engine, engine.start_run(seed=1).timeline_id)
    call = engine.open_conversation(timeline, LEAD)
    provider = Provider("res-202 could take room-303, or ask guest-lee and staff-housekeeper.")

    reply = CharacterService(provider).say(engine, call.id, "What do you need?")

    assert reply.text == "Reservation 202 could take Room 303, or ask the Lee family and the housekeeper."
    [system] = provider.systems
    assert "Always say the name aloud, never the id" in system
    assert "ids exist only to fill in parameters" in system


def test_every_hotel_briefing_shows_entities_as_a_name_with_its_id(store):
    engine = Engine(store, HOTEL)
    timeline = quiet(engine, engine.start_run(seed=1).timeline_id)
    uids = {e.id for e in engine.world_view(timeline).entities}
    # Plain-word ids ("hotel") can't be told from the word, and the technician's `target hotel` parameter is one.
    ids = sorted((re.escape(u) for u in uids if "-" in u), key=len, reverse=True)
    pattern = re.compile(r"(?<![\w-])(" + "|".join(ids) + r")(?![\w-])")

    for character in HOTEL.characters:
        briefing = engine.character_briefing(timeline, character.entity)
        assert briefing
        for match in pattern.finditer(briefing):
            assert briefing[: match.start()].endswith("[id "), (character.entity, briefing[max(0, match.start() - 40):match.end()])
