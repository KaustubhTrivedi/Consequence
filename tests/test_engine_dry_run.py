"""`Engine.dry_run`: the check-only entry point for an Action. It runs the Turn's own validation (actor, schema, the
call's scope and limits, preconditions) and writes nothing: no Turn, no Rejected Action, no note in a call."""

import pytest
from pydantic import BaseModel

from consequence.engine import (
    ConversationMismatch,
    Engine,
    TimelineEnded,
    UnknownConversation,
    UnknownTimeline,
)
from consequence.graph_store import GraphStore
from consequence.scenario import ActionType, Character, EntitySpec, EventSpec, Scenario, World


class Target(BaseModel):
    counter: str


def world() -> World:
    return World([EntitySpec("a", "Counter", {"value": 1}), EntitySpec("keeper", "Person")], [])


def bump_preconditions(w, p):
    counters = w.entities("Counter")
    return [] if p.counter in counters else [f"there is no counter {p.counter}"]


def poke_limits(w, action_type, params):
    return ["the keeper won't poke the counter a"] if params["counter"] == "a" else []


KEEPER = Character("keeper", "Keeper", ("poke",), persona="A keeper.", agreement_limits=poke_limits)
KEEPERS = Scenario(
    "keepers",
    world,
    (
        ActionType("bump", "Raise a counter.", Target, lambda w, p: [EventSpec("bumped", "Bumped")], bump_preconditions),
        ActionType("poke", "Poke a counter.", Target, lambda w, p: [], performer="character"),
    ),
    characters=(KEEPER,),
    end_condition=lambda w: "done",
)


@pytest.fixture
def engine(tmp_path):
    store = GraphStore(tmp_path / "dry.rl")
    yield Engine(store, KEEPERS)
    store.close()


@pytest.fixture
def timeline(engine):
    return engine.start_run(seed=1).timeline_id


def test_an_action_the_world_allows_passes(engine, timeline):
    assert engine.dry_run(timeline, "bump", {"counter": "a"}) == []


def test_a_failed_precondition_gives_its_reasons(engine, timeline):
    assert engine.dry_run(timeline, "bump", {"counter": "zzz"}) == ["there is no counter zzz"]


def test_a_schema_failure_actor_refusal_and_unknown_type_give_reasons(engine, timeline):
    [schema] = engine.dry_run(timeline, "bump", {})
    assert schema.startswith("counter:")
    assert engine.dry_run(timeline, "poke", {"counter": "a"}) == ["the Participant may not poke"]
    assert engine.dry_run(timeline, "nope", {}) == ["unknown action type 'nope'"]
    call = engine.open_conversation(timeline, "keeper").id
    assert engine.dry_run(timeline, "bump", {"counter": "a"}, "keeper", call) == ["Keeper may not bump"]


def test_it_gives_the_same_reasons_a_real_submit_is_rejected_with(engine, timeline):
    reasons = engine.dry_run(timeline, "bump", {"counter": "zzz"})

    rejected = engine.submit(timeline, "bump", {"counter": "zzz"})

    assert rejected.status == "rejected" and rejected.reasons == reasons


def test_a_conversation_scope_and_agreement_limits_count(engine, timeline):
    call = engine.open_conversation(timeline, "keeper").id

    assert engine.dry_run(timeline, "poke", {"counter": "a"}, "keeper", call) == ["the keeper won't poke the counter a"]
    assert engine.dry_run(timeline, "poke", {"counter": "b"}, "keeper", call) == []


def test_it_records_nothing_and_changes_nothing(engine, timeline):
    call = engine.open_conversation(timeline, "keeper").id
    before = (engine.history(timeline), engine.world_view(timeline), engine.conversation(call))

    engine.dry_run(timeline, "bump", {"counter": "zzz"})
    engine.dry_run(timeline, "bump", {"counter": "a"})
    engine.dry_run(timeline, "poke", {"counter": "a"}, "keeper", call)

    assert (engine.history(timeline), engine.world_view(timeline), engine.conversation(call)) == before
    assert engine.history(timeline).turns == [] and engine.history(timeline).rejected_after == []
    assert engine.timeline_status(timeline).sim_time == 0


def test_a_character_may_not_be_dry_run_outside_a_call_it_is_in(engine, timeline):
    with pytest.raises(ConversationMismatch):
        engine.dry_run(timeline, "poke", {"counter": "b"}, "keeper")
    with pytest.raises(UnknownConversation):
        engine.dry_run(timeline, "poke", {"counter": "b"}, "keeper", "conversation-nope")


def test_an_unknown_or_ended_timeline_is_refused_like_a_submit(engine, timeline):
    with pytest.raises(UnknownTimeline):
        engine.dry_run("timeline-nope", "bump", {"counter": "a"})
    assert engine.submit(timeline, "bump", {"counter": "a"}).ended

    with pytest.raises(TimelineEnded):
        engine.dry_run(timeline, "bump", {"counter": "a"})
