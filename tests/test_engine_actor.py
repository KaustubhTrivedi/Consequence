"""Engine seam: every Action has an actor, and Characters may perform only the Action types they are allowed.

Uses a tiny keepers Scenario so engine behaviour stays independent of the hotel.
"""

from dataclasses import replace

import pytest
from pydantic import BaseModel

from consequence.engine import ConversationMismatch, Engine
from consequence.graph_store import GraphStore
from consequence.scenario import (
    ActionType,
    Character,
    EntitySpec,
    EventSpec,
    RelationshipSpec,
    Rule,
    Scenario,
    SetProperty,
    ScriptedExchange,
    ScriptedProposal,
    SuggestedAction,
    World,
)
from consequence.scripted import play_next


class Target(BaseModel):
    counter: str


def world() -> World:
    return World(
        [
            EntitySpec("a", "Counter", {"value": 1}),
            EntitySpec("b", "Counter", {"value": 1}),
            EntitySpec("keeper", "Person", {"name": "Keeper"}),
            EntitySpec("warden", "Person", {"name": "Warden"}),
        ],
        [RelationshipSpec("LOOKS_AFTER", "keeper", "a")],
    )


def bump(world, params):
    value = world.entity(params.counter)["value"]
    return [EventSpec("bumped", f"{world.actor} bumped {params.counter}", [SetProperty(params.counter, "value", value + 1)])]


def poke_preconditions(world, params):
    # Only what the actor looks after: preconditions see who is acting.
    if params.counter not in world.related(world.actor, "LOOKS_AFTER"):
        return [f"{world.actor} does not look after {params.counter}"]
    return []


def poke(world, params):
    return [
        EventSpec("poked", f"{world.actor} poked {params.counter}",
                  [SetProperty(params.counter, "poked_by", world.actor)], {"counter": params.counter})
    ]


def note_rule(world, event):
    # Rules see the actor of the Turn's Action.
    return [EventSpec("noted", f"noted for {world.actor}", [SetProperty(event.data["counter"], "noted_for", world.actor)])]


BUMP = ActionType("bump", "Raise a counter", Target, bump)
POKE = ActionType("poke", "Poke a counter you look after", Target, poke, poke_preconditions, performer="character")
LOCK = ActionType("lock", "Lock a counter", Target, lambda w, p: [], performer="character")
KEEPER = Character("keeper", "Keeper", ("poke",))
WARDEN = Character("warden", "Warden", ("lock",))
KEEPERS = Scenario(
    "keepers", world, (BUMP, POKE, LOCK), (Rule("poked", note_rule),),
    suggested_actions=lambda w: [
        SuggestedAction("bump", {"counter": "a"}, "Bump a"),
        SuggestedAction("poke", {"counter": "a"}, "Poke a"),
    ],
    characters=(KEEPER, WARDEN),
)


@pytest.fixture
def store(tmp_path):
    s = GraphStore(tmp_path / "actor.rl")
    yield s
    s.close()


@pytest.fixture
def game(store):
    engine = Engine(store, KEEPERS)
    return engine, engine.start_run(seed=1).timeline_id


def act(engine, timeline, action_type, params, character):
    """Submit as a Character, which acts only through an open Conversation with it: hang up any other call first."""
    call = engine.current_conversation(timeline)
    if call is None or call.character != character:
        if call is not None:
            engine.close_conversation(call.id, "hung up")
        call = engine.open_conversation(timeline, character)
    return engine.submit(timeline, action_type, params, actor=character, conversation_id=call.id)


def actions(store, timeline):
    """Each Action attempted in the Timeline with its actor and the Timeline of the entity it was PERFORMED_BY."""
    def read(tx):
        rows = tx.execute(
            "MATCH (:Timeline {id: $t})<-[:IN_TIMELINE]-(:Turn)-[:STARTED_BY]->(a:Action) "
            "RETURN a.id AS id, a.actor AS actor",
            {"t": timeline},
        ) + tx.execute(
            "MATCH (a:Action)-[:ATTEMPTED_IN]->(:Timeline {id: $t}) RETURN a.id AS id, a.actor AS actor",
            {"t": timeline},
        )
        out = {}
        for row in rows:
            performed = tx.execute(
                "MATCH (:Action {id: $id})-[:PERFORMED_BY]->(n:Entity) RETURN n.uid AS uid, n.timeline_id AS t",
                {"id": row["id"]},
            )
            out[row["id"]] = (row["actor"], [(p["uid"], p["t"]) for p in performed])
        return out

    return store.run(read)


def test_the_participant_is_the_default_actor_and_effects_see_it(game, store):
    engine, timeline = game

    result = engine.submit(timeline, "bump", {"counter": "a"})

    assert result.status == "accepted"
    assert result.actor == "participant"
    assert result.cascade[0].summary == "participant bumped a"
    assert actions(store, timeline) == {result.action_id: ("participant", [])}


def test_a_character_action_sees_its_actor_in_preconditions_effects_and_rules(game, store):
    engine, timeline = game

    refused = act(engine, timeline, "poke", {"counter": "b"}, "keeper")
    assert refused.status == "rejected"
    assert refused.reasons == ["keeper does not look after b"]

    result = act(engine, timeline, "poke", {"counter": "a"}, "keeper")
    assert result.status == "accepted"
    assert result.actor == "keeper"
    assert [e.summary for e in result.cascade[:2]] == ["keeper poked a", "noted for keeper"]
    a = next(e for e in engine.world_view(timeline).entities if e.id == "a")
    assert (a.props["poked_by"], a.props["noted_for"]) == ("keeper", "keeper")

    # Both the refused and the accepted Action are the keeper's, and point at the keeper's node.
    assert actions(store, timeline) == {
        refused.action_id: ("keeper", [("keeper", timeline)]),
        result.action_id: ("keeper", [("keeper", timeline)]),
    }


def test_the_participant_may_not_submit_a_character_action_type(game):
    engine, timeline = game
    result = engine.submit(timeline, "poke", {"counter": "a"})
    assert result.status == "rejected"
    assert result.actor == "participant"
    assert result.reasons == ["the Participant may not poke"]


def test_a_character_may_submit_only_its_own_action_types(game, store):
    engine, timeline = game

    participant_type = act(engine, timeline, "bump", {"counter": "a"}, "keeper")
    others_type = act(engine, timeline, "lock", {"counter": "a"}, "keeper")

    assert participant_type.reasons == ["Keeper may not bump"]
    assert others_type.reasons == ["Keeper may not lock"]
    # A type the Scenario doesn't know can't have been agreed in a call: refused outright, nothing recorded.
    with pytest.raises(ConversationMismatch, match="nope"):
        act(engine, timeline, "nope", {}, "keeper")
    assert len(actions(store, timeline)) == 2
    assert engine.history(timeline).turns == []
    assert {actor for actor, _ in actions(store, timeline).values()} == {"keeper"}


def test_an_unknown_actor_is_refused_and_points_at_nothing(game, store):
    engine, timeline = game

    # "a" is an entity, but not a Character.
    for actor in ("stranger", "a"):
        result = engine.submit(timeline, "bump", {"counter": "a"}, actor=actor)
        assert result.status == "rejected"
        assert result.reasons == [f"unknown actor {actor!r}"]

    assert sorted(actions(store, timeline).values()) == [("a", []), ("stranger", [])]


def test_the_actor_check_runs_before_the_schema_check_and_preconditions(game):
    engine, timeline = game

    # Bad params and a failing precondition, but only the actor is reported.
    assert engine.submit(timeline, "poke", {"counter": 7}).reasons == ["the Participant may not poke"]
    assert act(engine, timeline, "bump", {}, "warden").reasons == ["Warden may not bump"]
    assert act(engine, timeline, "poke", {"counter": "b"}, "warden").reasons == ["Warden may not poke"]


def test_history_and_explain_name_each_actions_actor(game):
    engine, timeline = game
    act(engine, timeline, "poke", {"counter": "b"}, "keeper")
    engine.submit(timeline, "bump", {"counter": "b"})
    act(engine, timeline, "poke", {"counter": "a"}, "keeper")
    engine.submit(timeline, "bump", {"counter": "x"}, actor="stranger")

    history = engine.history(timeline)

    assert [t.action.actor for t in history.turns] == ["participant", "keeper"]
    assert [r.actor for r in history.turns[0].rejected_before] == ["keeper"]
    assert [r.actor for r in history.rejected_after] == ["stranger"]
    noted = history.turns[1].cascade[1]
    assert noted.type == "noted"
    assert engine.explain(noted.id).action.actor == "keeper"


def test_after_a_fork_each_timelines_actions_point_at_its_own_entity_copies(game, store):
    engine, timeline = game
    parent_action = act(engine, timeline, "poke", {"counter": "a"}, "keeper").action_id
    branch = engine.fork(timeline, at_turn=1).timeline_id

    branch_action = act(engine, branch, "poke", {"counter": "a"}, "keeper").action_id
    branch_refused = act(engine, branch, "lock", {"counter": "a"}, "keeper").action_id

    # A fork copies only entity-to-entity relationships, so the inherited Action still points at the
    # parent's keeper, while the Branch's own Actions point at the Branch's copy.
    assert actions(store, timeline) == {parent_action: ("keeper", [("keeper", timeline)])}
    assert actions(store, branch) == {
        branch_action: ("keeper", [("keeper", branch)]),
        branch_refused: ("keeper", [("keeper", branch)]),
    }
    # The Branch's history shares the parent's Turn 1, actor and all.
    assert [(t.action.id, t.action.actor) for t in engine.history(branch).turns] == [
        (parent_action, "keeper"), (branch_action, "keeper"),
    ]


def test_compare_names_the_actor_behind_each_diverging_event(game):
    engine, timeline = game
    branch = engine.fork(timeline, at_turn=0).timeline_id
    engine.submit(timeline, "bump", {"counter": "a"})
    act(engine, branch, "poke", {"counter": "a"}, "keeper")

    comparison = engine.compare(timeline, branch)

    assert {(e.type, e.actor) for e in comparison.events_a} == {("bumped", "participant")}
    assert {(e.type, e.actor) for e in comparison.events_b} == {("poked", "keeper"), ("noted", "keeper")}


def test_suggestions_never_offer_character_action_types(game):
    engine, timeline = game
    assert [s.type for s in engine.suggested_actions(timeline)] == ["bump"]


def test_an_action_recorded_without_an_actor_reads_as_the_participants(game, store):
    # Stores written before Actions had actors have no actor property.
    engine, timeline = game
    result = engine.submit(timeline, "bump", {"counter": "a"})
    rejected = engine.submit(timeline, "bump", {"counter": 1})
    store.run(lambda tx: tx.execute("MATCH (a:Action) REMOVE a.actor"))

    history = engine.history(timeline)

    assert history.turns[0].action.actor == "participant"
    assert history.rejected_after[0].actor == "participant"
    assert engine.explain(result.cascade[0].id).action.actor == "participant"
    assert rejected.status == "rejected"


def test_a_character_cannot_act_outside_a_conversation(game, store):
    engine, timeline = game

    # Refused outright: a Character only ever acts on something agreed in a call, so nothing is recorded.
    with pytest.raises(ConversationMismatch, match="Keeper can act only through an open Conversation"):
        engine.submit(timeline, "poke", {"counter": "a"}, actor="keeper")
    with pytest.raises(ConversationMismatch, match="Warden"):
        engine.submit(timeline, "bump", {}, actor="warden")

    assert actions(store, timeline) == {}


def scripted(action_type, params):
    return ScriptedExchange("Hello", "Hi", ScriptedProposal(action_type, params, "agreed"))


def test_a_scope_of_real_participant_action_types_is_accepted_at_registration(store):
    Engine(store, replace(KEEPERS, characters=(replace(KEEPER, participant_action_types=("bump",)), WARDEN)))
    Engine(store, replace(KEEPERS, characters=(replace(KEEPER, participant_action_types=()), WARDEN)))


def test_a_valid_scripted_proposal_is_accepted_at_registration(store):
    keeper = replace(KEEPER, script=(scripted("poke", {"counter": "a"}),))

    Engine(store, replace(KEEPERS, characters=(keeper, WARDEN)))


def test_a_scripted_concession_in_scope_is_accepted_at_registration(store):
    # An agreement of a Participant Action type is a concession the Participant makes aloud in the call.
    for scope in (None, ("bump",)):
        keeper = replace(KEEPER, script=(scripted("bump", {"counter": "a"}),), participant_action_types=scope)
        Engine(store, replace(KEEPERS, characters=(keeper, WARDEN)))


def test_playing_a_script_offers_each_agreement_with_the_actor_its_type_has(store):
    """A Character type is the Character's own; a Participant type is the Participant's concession."""
    keeper = replace(KEEPER, script=(scripted("poke", {"counter": "a"}), scripted("bump", {"counter": "b"})))
    engine = Engine(store, replace(KEEPERS, characters=(keeper, WARDEN)))
    timeline = engine.start_run(seed=1).timeline_id
    call = engine.open_conversation(timeline, "keeper")

    own, conceded = play_next(engine, call.id), play_next(engine, call.id)

    assert (own.proposal.type, own.actor) == ("poke", "keeper")
    assert (conceded.proposal.type, conceded.actor) == ("bump", "participant")
    accepted = engine.submit(timeline, "bump", {"counter": "b"}, actor=conceded.actor, conversation_id=call.id)
    assert (accepted.status, accepted.actor) == ("accepted", "participant")


def test_a_step_without_an_agreement_has_no_actor(store):
    keeper = replace(KEEPER, script=(ScriptedExchange("Hello", "Hi"),))
    engine = Engine(store, replace(KEEPERS, characters=(keeper, WARDEN)))
    call = engine.open_conversation(engine.start_run(seed=1).timeline_id, "keeper")

    assert play_next(engine, call.id).actor is None


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"characters": (Character("ghost", "Ghost", ()),)}, "entity 'ghost'"),
        ({"characters": (Character("keeper", "Keeper", ("fly",)),)}, "unknown action type 'fly'"),
        ({"characters": (Character("keeper", "Keeper", ("bump",)),)}, "'bump' is not a character action type"),
        (
            {"characters": (replace(KEEPER, participant_action_types=("fly",)),)},
            "concession scope has unknown action type 'fly'",
        ),
        (
            {"characters": (replace(KEEPER, participant_action_types=("poke",)),)},
            "'poke' is not a participant action type",
        ),
        ({"characters": (KEEPER, Character("keeper", "Keeper again", ()))}, "more than one Character"),
        ({"characters": (Character("participant", "Me", ()),)}, "'participant' is reserved"),
        ({"action_types": (replace(BUMP, performer="robot"), POKE, LOCK)}, "performer 'robot'"),
        (
            {"characters": (replace(KEEPER, script=(scripted("lock", {"counter": "a"}),)), WARDEN)},
            "script offers 'lock', which Keeper may not perform",
        ),
        (
            {
                "characters": (
                    replace(KEEPER, script=(scripted("bump", {"counter": "a"}),), participant_action_types=()),
                    WARDEN,
                )
            },
            "script offers 'bump', outside Keeper's concession scope",
        ),
        (
            {"characters": (replace(KEEPER, script=(scripted("fly", {"counter": "a"}),)), WARDEN)},
            "script offers 'fly', which Keeper may not perform",
        ),
        (
            {"characters": (replace(KEEPER, script=(scripted("poke", {"wrong": "a"}),)), WARDEN)},
            "script offers 'poke' with params that don't fit",
        ),
    ],
)
def test_the_scenario_registration_is_checked_when_the_engine_is_built(store, change, message):
    with pytest.raises(ValueError, match=message):
        Engine(store, replace(KEEPERS, **change))
