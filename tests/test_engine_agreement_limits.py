"""Engine seam: per-Character agreement limits, Actions in plain words, and scripted lines that check the world.

Uses a tiny keepers Scenario so the hooks stay domain-free.

- `Character.agreement_limits(world, action_type, params)` says why an Action can't be agreed in a call with that
  Character (empty: it can). The engine checks it on every conversation-linked submit, the Participant's concessions
  and the Character's own Actions alike, after the schema check and before preconditions. A limit refusal is an
  ordinary Rejected Action with its reasons, linked to the call, and the Character hears why.
- `Scenario.describe_action(world, action_type, params, actor)` says an Action in plain words, as a phrase without its
  subject ("raise counter A"). Without one, or if it fails, the engine renders the type and params mechanically.
- `ScriptedExchange.outdated(world)` says why a scripted exchange's lines no longer fit the world. Scripted mode
  then refuses to play it, and nothing joins the Transcript.
"""

import pytest
from pydantic import BaseModel

from consequence.engine import ConversationClosed, ConversationMismatch, Engine
from consequence.graph_store import GraphStore
from consequence.scenario import (
    PARTICIPANT,
    ActionType,
    Character,
    EntitySpec,
    EventSpec,
    RelationshipSpec,
    Scenario,
    ScriptedExchange,
    ScriptedProposal,
    SetProperty,
    World,
)
from consequence.scripted import ScriptOutdated, play_next


class Target(BaseModel):
    counter: str


def world() -> World:
    return World(
        [
            EntitySpec("a", "Counter", {"name": "Counter A", "value": 1}),
            EntitySpec("b", "Counter", {"name": "Counter B", "value": 1}),
            EntitySpec("keeper", "Person", {"name": "Keeper"}),
            EntitySpec("warden", "Person", {"name": "Warden"}),
        ],
        [RelationshipSpec("LOOKS_AFTER", "keeper", "a"), RelationshipSpec("LOOKS_AFTER", "warden", "b")],
    )


def bump(world, params):
    value = world.entity(params.counter)["value"]
    return [EventSpec("bumped", f"bumped {params.counter}", [SetProperty(params.counter, "value", value + 1)])]


def poke(world, params):
    return [EventSpec("poked", f"poked {params.counter}", [SetProperty(params.counter, "poked", True)])]


def broken_preconditions(world, params):
    return ["a precondition ran"]


BUMP = ActionType("bump", "Raise a counter", Target, bump)
POKE = ActionType("poke", "Poke a counter", Target, poke, performer="character")
STRICT = ActionType("strict", "Raise a counter, if its preconditions allow", Target, bump, broken_preconditions)


def only_own_counters(world, action_type, params):
    """In a call with this Character, only the counters it looks after can be agreed."""
    if params["counter"] in world.related("keeper", "LOOKS_AFTER"):
        return []
    return [f"ask whoever looks after {world.entity(params['counter'])['name']}"]


KEEPER = Character("keeper", "Keeper", ("poke",), agreement_limits=only_own_counters)
WARDEN = Character("warden", "Warden", ("poke",))
KEEPERS = Scenario("keepers", world, (BUMP, POKE, STRICT), characters=(KEEPER, WARDEN), turn_cap=10)


@pytest.fixture
def store(tmp_path):
    s = GraphStore(tmp_path / "limits.rl")
    yield s
    s.close()


def started(store, scenario=KEEPERS):
    engine = Engine(store, scenario)
    return engine, engine.start_run(seed=1).timeline_id


def agreed_in(store, conversation_id):
    return store.run(
        lambda tx: [
            (r["status"], r["reason"])
            for r in tx.execute(
                "MATCH (a:Action)-[:AGREED_IN]->(:Conversation {id: $c}) "
                "RETURN a.status AS status, a.reason AS reason ORDER BY a.id",
                {"c": conversation_id},
            )
        ]
    )


# Agreement limits


def test_a_concession_outside_the_characters_limits_is_a_rejected_action_with_its_reason(store):
    engine, timeline = started(store)
    call = engine.open_conversation(timeline, "keeper")

    result = engine.submit(timeline, "bump", {"counter": "b"}, conversation_id=call.id)

    assert result.status == "rejected"
    assert result.reasons == ["ask whoever looks after Counter B"]
    assert agreed_in(store, call.id) == [("rejected", "ask whoever looks after Counter B")]
    [rejected] = engine.history(timeline).rejected_after
    assert (rejected.type, rejected.params, rejected.actor) == ("bump", {"counter": "b"}, PARTICIPANT)
    # The Character hears why, like any refusal of an agreement.
    [note] = engine.conversation(call.id).transcript
    assert note.speaker == "system" and "ask whoever looks after Counter B" in note.text
    assert engine.world_view(timeline).entities[1].props["value"] == 1


def test_the_characters_own_action_is_held_to_its_limits_too(store):
    engine, timeline = started(store)
    call = engine.open_conversation(timeline, "keeper")

    refused = engine.submit(timeline, "poke", {"counter": "b"}, actor="keeper", conversation_id=call.id)
    allowed = engine.submit(timeline, "poke", {"counter": "a"}, actor="keeper", conversation_id=call.id)

    assert refused.status == "rejected" and refused.reasons == ["ask whoever looks after Counter B"]
    assert refused.actor == "keeper"
    assert allowed.status == "accepted"


def test_within_its_limits_an_agreement_is_accepted(store):
    engine, timeline = started(store)
    call = engine.open_conversation(timeline, "keeper")

    result = engine.submit(timeline, "bump", {"counter": "a"}, conversation_id=call.id)

    assert result.status == "accepted"


def test_limits_come_after_the_schema_and_before_preconditions(store):
    engine, timeline = started(store)
    call = engine.open_conversation(timeline, "keeper")

    bad_schema = engine.submit(timeline, "strict", {"counter": 3}, conversation_id=call.id)
    limited = engine.submit(timeline, "strict", {"counter": "b"}, conversation_id=call.id)
    within = engine.submit(timeline, "strict", {"counter": "a"}, conversation_id=call.id)

    assert bad_schema.reasons and "counter" in bad_schema.reasons[0]
    assert limited.reasons == ["ask whoever looks after Counter B"]
    assert within.reasons == ["a precondition ran"]


def test_a_character_without_limits_allows_every_agreement_and_limits_apply_only_inside_its_calls(store):
    engine, timeline = started(store)

    outside = engine.submit(timeline, "bump", {"counter": "b"})
    call = engine.open_conversation(timeline, "warden")
    with_warden = engine.submit(timeline, "bump", {"counter": "a"}, conversation_id=call.id)

    assert (outside.status, with_warden.status) == ("accepted", "accepted")


def test_provenance_failures_are_still_request_errors_that_record_nothing(store):
    engine, timeline = started(store)
    call = engine.open_conversation(timeline, "keeper")
    engine.close_conversation(call.id, "hung up")

    with pytest.raises(ConversationClosed):
        engine.submit(timeline, "bump", {"counter": "b"}, conversation_id=call.id)
    other = engine.open_conversation(timeline, "warden")
    with pytest.raises(ConversationMismatch):
        engine.submit(timeline, "poke", {"counter": "b"}, actor="keeper", conversation_id=other.id)

    history = engine.history(timeline)
    assert history.turns == [] and history.rejected_after == []


def test_a_limit_sees_the_actor_of_the_agreement(store):
    seen = []

    def record(world, action_type, params):
        seen.append((world.actor, action_type, params))
        return []

    scenario = Scenario(
        "keepers", world, (BUMP, POKE), characters=(Character("keeper", "Keeper", ("poke",), agreement_limits=record),)
    )
    engine, timeline = started(store, scenario)
    call = engine.open_conversation(timeline, "keeper")

    engine.submit(timeline, "bump", {"counter": "a"}, conversation_id=call.id)
    engine.submit(timeline, "poke", {"counter": "a"}, actor="keeper", conversation_id=call.id)

    assert seen == [(PARTICIPANT, "bump", {"counter": "a"}), ("keeper", "poke", {"counter": "a"})]


# Actions in plain words


def test_without_a_scenario_description_an_action_is_rendered_mechanically_with_entity_names(store):
    engine, timeline = started(store)

    assert engine.describe_action(timeline, "bump", {"counter": "a"}, PARTICIPANT) == "bump, counter Counter A"


def test_a_scenario_describes_an_action_in_its_own_words(store):
    calls = []

    def describe(world, action_type, params, actor, speaker):
        calls.append((action_type, params, actor, speaker))
        counter = "me" if params["counter"] == speaker else world.entity(params["counter"])["name"]
        return f"raise {counter} by one"

    engine, timeline = started(store, Scenario("keepers", world, (BUMP,), describe_action=describe))

    assert engine.describe_action(timeline, "bump", {"counter": "b"}, PARTICIPANT) == "raise Counter B by one"
    # Who says it: a Character speaking of itself can say "me".
    assert engine.describe_action(timeline, "bump", {"counter": "b"}, PARTICIPANT, speaker="b") == "raise me by one"
    assert calls == [("bump", {"counter": "b"}, PARTICIPANT, None), ("bump", {"counter": "b"}, PARTICIPANT, "b")]


@pytest.mark.parametrize("said", [None, "", "   ", RuntimeError("bug")])
def test_a_description_that_fails_or_says_nothing_falls_back_to_the_mechanical_one(store, said):
    def describe(world, action_type, params, actor, speaker):
        if isinstance(said, Exception):
            raise said
        return said

    engine, timeline = started(store, Scenario("keepers", world, (BUMP,), describe_action=describe))

    assert engine.describe_action(timeline, "bump", {"counter": "a"}, PARTICIPANT) == "bump, counter Counter A"


# Scripted lines that depend on the world


def counter_a_untouched(world):
    return None if world.entity("a")["value"] == 1 else "Counter A has been raised already"


SCRIPTED = Character(
    "keeper",
    "Keeper",
    ("poke",),
    script=(
        ScriptedExchange("Hello.", "Counter A still reads one.", outdated=counter_a_untouched),
        ScriptedExchange("Raise it.", "Raising it.", ScriptedProposal("bump", {"counter": "a"}, "Raise A.")),
    ),
)


def test_a_scripted_exchange_that_no_longer_fits_the_world_is_not_played(store):
    engine, timeline = started(store, Scenario("keepers", world, (BUMP, POKE), characters=(SCRIPTED,)))
    engine.submit(timeline, "bump", {"counter": "a"})
    call = engine.open_conversation(timeline, "keeper")

    with pytest.raises(ScriptOutdated, match="Counter A has been raised already"):
        play_next(engine, call.id)

    assert engine.conversation(call.id).transcript == []


def test_a_scripted_exchange_that_fits_the_world_plays(store):
    engine, timeline = started(store, Scenario("keepers", world, (BUMP, POKE), characters=(SCRIPTED,)))
    call = engine.open_conversation(timeline, "keeper")

    first = play_next(engine, call.id)
    second = play_next(engine, call.id)

    assert first.reply == "Counter A still reads one."
    assert second.proposal is not None
