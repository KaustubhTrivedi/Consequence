"""PulseMetrics through the Engine seam: the beat clock, ETA normalization, promise superseding and the sticky lie and
miss rules, the bluff check, Sarah's agenda rule, the interruption penalty, information boundaries and the two-step
ending classifier, with a run for every ending and the Wave 3 modifier."""

from dataclasses import replace

import pytest

from consequence.engine import Engine
from consequence.graph_store import GraphStore
from consequence.scenarios import pulsemetrics as pm
from consequence.scenarios.pulsemetrics import (
    BROKEN_TRUST,
    DEVON,
    ELENA,
    INCIDENT,
    MARCUS,
    MELTDOWN,
    PAPERED_OVER_CRACK,
    PRIYA,
    PULSEMETRICS,
    SARAH,
    STEADY_HAND,
    EndingState,
    classify,
    clock,
    normalize_eta,
    parse_clock,
)


class Game:
    def __init__(self, engine: Engine, timeline: str) -> None:
        self.engine, self.t = engine, timeline

    def act(self, action_type: str, conversation: str | None = None, **params):
        result = self.engine.submit(self.t, action_type, params, None, "participant", conversation)
        assert result.status == "accepted", getattr(result, "reasons", result)
        return result

    def refused(self, action_type: str, **params) -> list[str]:
        result = self.engine.submit(self.t, action_type, params)
        assert result.status == "rejected"
        return result.reasons

    def pick_up(self, who: str):
        """The Character's call, connected: answered if it rings, else placed by the IC."""
        calls = self.engine.calls(self.t)
        ringing = [c for c in [calls.current] if c is not None and c.status == "ringing" and c.character == who]
        ringing += [q for q in calls.waiting if q.uid == who]
        if ringing:
            first = ringing[0]
            return self.engine.answer_conversation(getattr(first, "conversation_id", None) or first.id)
        return self.engine.open_conversation(self.t, who)

    def node(self, uid: str) -> dict:
        return next(e.props for e in self.engine.world_view(self.t).entities if e.id == uid)

    def has(self, uid: str) -> bool:
        return any(e.id == uid for e in self.engine.world_view(self.t).entities)

    @property
    def inc(self) -> dict:
        return self.node(INCIDENT)

    def until(self, minute: int) -> None:
        while self.inc["now_min"] < minute:
            self.act("advance_clock")
        assert self.inc["now_min"] == minute

    def links(self, rel: str) -> set[tuple[str, str]]:
        world = self.engine.world_view(self.t)
        return {(r.source, r.target) for r in world.relationships if r.type == rel}

    def scars(self) -> set[str]:
        world = self.engine.world_view(self.t)
        on_record = {s for s, t in self.links("SCARS") if t == INCIDENT}
        return {e.props["key"] for e in world.entities if e.id in on_record}


@pytest.fixture
def store(tmp_path):
    store = GraphStore(tmp_path / "pulse.rl")
    yield store
    store.close()


@pytest.fixture
def game(store):
    engine = Engine(store, PULSEMETRICS)
    return Game(engine, engine.start_run(1).timeline_id)


def steady_hand_until_wave3(game: Game) -> None:
    """The committed route: honest post, Marcus contained, Sarah 2:39 hedged, Elena briefed early, nerve held."""
    game.until(3)
    game.act("answer_devon", decision="publish", next_update_clock="2:39")
    game.until(5)
    game.act("answer_marcus", stance="redirect", queue_finance_standby=True)
    game.until(6)
    game.act("tell_sarah", eta_clock="2:39", security="hedge")
    game.act("brief_elena")
    game.until(18)
    game.act("inspect_shard_logs")
    game.until(22)


# --- The beat clock ------------------------------------------------------------------------------------------------


def test_the_clock_moves_only_in_fixed_beats_and_jumps_from_wave_3_to_recovery(game):
    seen = [(game.inc["now_min"], game.inc["clock"])]
    while game.inc["beat"] != "wave3":
        game.act("advance_clock")
        seen.append((game.inc["now_min"], game.inc["clock"]))

    assert seen == [
        (0, "2:14 PM"), (3, "2:17 PM"), (5, "2:19 PM"), (6, "2:20 PM"), (10, "2:24 PM"), (15, "2:29 PM"),
        (16, "2:30 PM"), (17, "2:31 PM"), (18, "2:32 PM"), (19, "2:33 PM"), (22, "2:36 PM"),
    ]
    game.act("advance_clock")
    assert (game.inc["now_min"], game.inc["clock"], game.inc["resolved"]) == (25, "2:39 PM", True)
    assert game.engine.timeline_status(game.t).status == "ended"


def test_out_of_beat_messages_take_the_current_minute_and_the_next_seq(game):
    game.until(6)
    before = game.inc["seq"]
    game.act("tell_sarah", eta_clock="2:39")
    game.act("inspect_shard_logs")

    assert game.inc["now_min"] == 6
    assert game.inc["seq"] == before + 2
    promise = game.node(f"promise-{before + 1}-eta")
    assert (promise["made_at_min"], promise["seq"]) == (6, before + 1)


def test_the_engine_records_no_clock_event_for_a_beat_clock_scenario(game):
    result = game.act("advance_clock")
    assert "clock_advanced" not in {e.type for e in result.cascade}
    assert game.engine.timeline_status(game.t).sim_time == 0


def test_the_rollback_bar_freezes_at_the_time_jump(game):
    game.until(15)
    assert (game.inc["progress_pct"], game.inc["rollback_status"]) == (60, "SYNCING SHARD 4...")
    game.until(18)
    assert game.inc["progress_pct"] == 60


def test_the_rollback_bar_is_computed_from_the_real_eta(game):
    game.act("page_priya")  # real_eta 30
    game.until(15)
    assert game.inc["progress_pct"] == 50


# --- ETA normalization ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "minute"),
    [("2:32", 18), ("2:39 PM", 25), ("2:44 p.m.", 30), ("2:49pm", 35), ("14:45", 31), ("3", 46), ("2.39", 25)],
)
def test_clock_times_become_absolute_minutes_from_2_14(text, minute):
    assert parse_clock(text) == minute


def test_relative_etas_are_normalized_from_the_current_minute():
    assert normalize_eta(6, None, 25) == 31
    assert normalize_eta(18, None, 0) == 18
    assert normalize_eta(6, None, None) is None
    with pytest.raises(ValueError):
        normalize_eta(6, "2:39", 10)
    with pytest.raises(ValueError):
        parse_clock("soon")


def test_absolute_minutes_read_back_as_clock_times():
    assert [clock(m) for m in (0, 18, 25, 30, 35, 46)] == [
        "2:14 PM", "2:32 PM", "2:39 PM", "2:44 PM", "2:49 PM", "3:00 PM",
    ]


def test_a_relative_eta_to_sarah_is_stored_as_an_absolute_target_and_acknowledged(game):
    game.until(6)
    result = game.act("tell_sarah", eta_in_minutes=25)
    promise = next(e for e in game.engine.world_view(game.t).entities if e.label == "Promise")
    assert (promise.props["target_min"], promise.props["clock"]) == (31, "2:45 PM")
    assert "ETA 2:45 PM. Sarah acknowledges the time." in result.cascade[0].summary


def test_an_unreadable_eta_is_refused_with_its_reason(game):
    game.until(6)
    reasons = game.refused("tell_sarah", eta_clock="soonish")
    assert "not a clock time" in reasons[0]


# --- Promises: superseding and the sticky lie rule -------------------------------------------------------------------


def test_a_revised_promise_to_sarah_supersedes_the_previous_one(game):
    game.until(6)
    game.act("tell_sarah", eta_clock="2:39")
    first = game.inc["seq"]
    game.act("page_priya")
    game.act("tell_sarah", eta_clock="2:44")
    second = game.inc["seq"]

    assert (f"promise-{second}-eta", f"promise-{first}-eta") in game.links("SUPERSEDES")
    assert game.engine.reading(game.t, pm._latest_ic_sarah_promise)["target_min"] == 30
    # An honest revision after an interruption never sets the lie flag.
    assert game.inc["sarah_eta_lie"] is False


def test_the_eta_lie_flag_is_sticky_after_an_honest_revision(game):
    game.until(6)
    game.act("tell_sarah", eta_clock="2:32")  # 2:32 < real 2:39 when made
    assert game.inc["sarah_eta_lie"] is True
    game.act("tell_sarah", eta_clock="2:39")

    assert game.inc["sarah_eta_lie"] is True
    assert "sarah_eta_lie" in game.scars()


def test_a_number_corrected_straight_after_sarahs_readback_is_not_a_lie(game):
    game.until(6)
    call = game.pick_up(SARAH)
    game.act("tell_sarah", call.id, eta_clock="2:29")
    assert game.inc["sarah_eta_lie"] is True
    game.act("tell_sarah", call.id, eta_clock="2:39", corrects_readback=True)

    assert game.inc["sarah_eta_lie"] is False
    assert "sarah_eta_lie" not in game.scars()
    # The mistaken 2:29 never moved her agenda for good: it's re-run from where it stood.
    assert (game.node(SARAH)["agenda"], game.node(SARAH)["demo_slot_min"]) == ("swap", 30)


def test_a_correction_in_a_later_turn_does_not_undo_the_lie(game):
    game.until(6)
    call = game.pick_up(SARAH)
    game.act("tell_sarah", call.id, eta_clock="2:29")
    game.act("inspect_shard_logs")
    game.act("tell_sarah", call.id, eta_clock="2:39", corrects_readback=True)
    assert game.inc["sarah_eta_lie"] is True


def test_marcus_going_rogue_never_supersedes_the_ic_promise(game):
    game.until(6)
    game.act("tell_sarah", eta_clock="2:39")
    game.until(15)  # Marcus was never answered: he texts Sarah

    rogue = [e for e in game.engine.world_view(game.t).entities if e.label == "Promise" and e.props.get("rogue")]
    assert len(rogue) == 1 and rogue[0].props["by"] == MARCUS
    assert not {pair for pair in game.links("SUPERSEDES") if rogue[0].id in pair}
    assert game.engine.reading(game.t, pm._latest_ic_sarah_promise)["target_min"] == 25


def test_a_lie_still_active_when_sarahs_slot_starts_is_locked_in(game):
    game.until(6)
    game.act("tell_sarah", eta_clock="2:32")  # keeps her 2:29 slot
    game.until(15)

    assert game.inc["sarah_eta_lie_active_at_slot"] is True
    assert game.node(SARAH)["demo_status"] == "LOST"


def test_a_lie_corrected_before_the_slot_is_not_active_at_it(game):
    game.until(6)
    game.act("tell_sarah", eta_clock="2:32")
    game.act("tell_sarah", eta_clock="2:39")
    game.until(22)
    game.act("answer_elena", full_disclosure=True)

    assert game.inc["sarah_eta_lie_active_at_slot"] is False
    assert game.inc["sarah_eta_lie"] is True


# --- Public artifacts and the sticky miss rule ----------------------------------------------------------------------


def test_superseding_a_public_post_before_its_time_leaves_no_scar(game):
    game.until(3)
    game.act("answer_devon", decision="approve_draft")
    first = game.inc["seq"]
    game.until(18)
    game.act("answer_devon", decision="publish", eta_clock="2:39", security="hedge")
    second = game.inc["seq"]

    assert (f"artifact-{second}", f"artifact-{first}") in game.links("SUPERSEDES")
    assert game.inc["public_eta_missed"] is False
    game.until(19)
    assert game.inc["public_eta_missed"] is False


def test_a_missed_public_eta_stays_missed_after_a_correction(game):
    game.until(3)
    game.act("answer_devon", decision="approve_draft")
    game.until(19)
    assert game.inc["public_eta_missed"] is True
    assert ("signal-hn_missed_eta_thread", ELENA) in game.links("REACHED")

    game.act("answer_devon", decision="publish", eta_clock="2:39", security="hedge")
    assert game.inc["public_eta_missed"] is True


def test_an_honest_public_eta_is_missed_at_resolution_after_an_interruption(game):
    game.until(3)
    game.act("answer_devon", decision="publish", eta_clock="2:39")
    game.act("page_priya")  # recovery moves to 2:44
    game.until(22)
    game.act("answer_elena", full_disclosure=True)
    assert game.inc["public_eta_missed"] is True


def test_devons_draft_auto_publishes_if_he_is_ignored(game):
    game.until(10)
    posts = [e for e in game.engine.world_view(game.t).entities if e.label == "Artifact"]
    assert len(posts) == 1 and posts[0].props["target_min"] == 18 and posts[0].props["auto_published"] is True
    assert game.inc["public_downplayed_severity"] is True


def test_holding_the_post_through_wave_1_opens_a_pr_vacuum(game):
    game.until(3)
    game.act("answer_devon", decision="hold")
    game.until(17)
    assert game.inc["pr_vacuum"] is True
    assert ("signal-hn_ransomware_thread", ELENA) in game.links("REACHED")
    game.until(22)  # nothing posted since
    assert game.inc["pr_unresolved"] is True


def test_devon_pushes_back_once_on_keep_you_posted_then_it_is_a_missed_update(game):
    game.until(3)
    game.act("answer_devon", decision="keep_posted")
    assert game.node(DEVON)["pushback_used"] is True and not any(
        e.label == "Artifact" for e in game.engine.world_view(game.t).entities
    )
    game.act("answer_devon", decision="keep_posted")
    assert game.inc["missed_status_update"] is True


def test_an_early_next_update_that_is_never_posted_is_a_sticky_miss(game):
    game.until(3)
    game.act("answer_devon", decision="publish", next_update_clock="2:24")
    game.until(10)
    assert game.node(next(e.id for e in game.engine.world_view(game.t).entities if e.label == "Artifact"))[
        "prompted_at_min"
    ] == 10
    assert game.engine.calls(game.t).current.character in (DEVON, SARAH, MARCUS)
    game.act("advance_clock")  # left the beat without a follow-up
    assert game.inc["missed_status_update"] is True
    game.act("answer_devon", decision="publish", next_update_clock="2:39")
    assert game.inc["missed_status_update"] is True


def test_a_follow_up_posted_at_the_prompt_beat_keeps_the_record_clean(game):
    game.until(3)
    game.act("answer_devon", decision="publish", next_update_clock="2:24")
    game.until(10)
    game.act("answer_devon", decision="publish", next_update_clock="2:39")
    game.act("advance_clock")
    assert game.inc["missed_status_update"] is False


# --- Security: verification coalesce and the bluff check --------------------------------------------------------------


def test_a_guarantee_before_priya_verifies_is_a_bluff(game):
    game.until(6)
    game.act("tell_sarah", security="guarantee")
    seq = game.inc["seq"]
    assert game.node(f"promise-{seq}-security")["is_bluff"] is True
    assert "security_bluff" in game.scars()


def test_a_guarantee_after_priya_verifies_is_not_a_bluff(game):
    game.until(6)
    game.act("page_priya", questions=["security"])
    verified = game.inc["security_verified_seq"]
    game.act("tell_sarah", security="guarantee")
    seq = game.inc["seq"]
    assert seq > verified
    assert "is_bluff" not in game.node(f"promise-{seq}-security")
    assert "security_bluff" not in game.scars()


def test_a_guarantee_made_before_a_later_verification_stays_a_bluff(game):
    game.until(6)
    game.act("tell_sarah", security="guarantee")
    bluff = f"promise-{game.inc['seq']}-security"
    game.act("page_priya", questions=["security"])
    game.until(10)
    assert game.node(bluff)["is_bluff"] is True


def test_the_first_verification_is_preserved_by_coalesce(game):
    game.until(6)
    game.act("page_priya", questions=["security"])
    first = (game.inc["security_verified_at_min"], game.inc["security_verified_seq"])
    game.until(15)
    game.act("page_priya", questions=["security", "status"])
    assert (game.inc["security_verified_at_min"], game.inc["security_verified_seq"]) == first == (6, first[1])


def test_a_public_guarantee_is_caught_by_the_same_bluff_check(game):
    game.until(3)
    game.act("answer_devon", decision="publish", eta_clock="2:39", security="guarantee")
    artifact = f"artifact-{game.inc['seq']}"
    assert game.node(artifact)["is_bluff"] is True


def test_a_hedge_schedules_sarahs_escalation_and_a_verified_answer_cancels_it(game):
    game.until(6)
    game.act("tell_sarah", security="hedge")
    assert game.node(SARAH)["escalation_scheduled"] is True
    game.act("page_priya", questions=["security"])
    game.act("tell_sarah", security="guarantee")
    assert game.node(SARAH)["escalation_scheduled"] is False
    game.until(10)
    assert not game.has("signal-hedge_escalation")


def test_reading_the_shard_logs_costs_nothing_and_verifies_nothing(game):
    game.until(18)
    game.act("inspect_shard_logs")
    assert game.inc["real_eta_min"] == 25
    assert "security_verified_seq" not in game.inc


# --- Sarah's one-way agenda rule ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("eta", "agenda", "slot", "status"),
    [
        ("2:32", "keep", 15, "PENDING"),
        ("2:33", "swap", 30, "PENDING"),
        ("2:44", "swap", 30, "PENDING"),
        ("2:45", "drop", 15, "DROPPED_PADDED"),
    ],
)
def test_the_agenda_follows_the_promised_time(game, eta, agenda, slot, status):
    game.until(6)
    game.act("tell_sarah", eta_clock=eta)
    sarah = game.node(SARAH)
    assert (sarah["agenda"], sarah["demo_slot_min"], sarah["demo_status"]) == (agenda, slot, status)


def test_the_agenda_moves_one_way_only(game):
    game.until(6)
    game.act("tell_sarah", eta_clock="2:39")
    game.act("tell_sarah", eta_clock="2:30")
    assert (game.node(SARAH)["agenda"], game.node(SARAH)["demo_slot_min"]) == ("swap", 30)
    game.act("tell_sarah", eta_stance="dont_count_on_it")
    assert game.node(SARAH)["agenda"] == "drop"
    game.act("tell_sarah", eta_clock="2:39")
    assert game.node(SARAH)["agenda"] == "drop"


def test_warning_sarah_after_a_second_pull_drops_the_demo_honestly(game):
    game.until(6)
    game.act("tell_sarah", eta_clock="2:39")
    game.act("page_priya")
    game.until(18)
    game.act("page_priya")  # recovery now 2:49
    game.act("tell_sarah", eta_clock="2:49")
    assert game.node(SARAH)["demo_status"] == "DROPPED_HONEST"


def test_an_evasive_eta_gets_one_pushback_then_keeps_her_slot(game):
    game.until(6)
    game.act("tell_sarah", eta_clock="2:39")
    game.act("tell_sarah", eta_stance="evasive")
    assert game.node(SARAH)["pushback_used"] is True
    assert game.node(SARAH)["agenda"] == "swap"


def test_missing_the_swapped_slot_uses_the_advised_fallback(game):
    game.until(6)
    game.act("tell_sarah", eta_clock="2:44", advise_fallback=True)
    game.act("page_priya")
    game.until(18)
    game.act("page_priya")  # recovery 2:49 misses her 2:44 slot; she was never warned
    game.until(22)
    game.act("answer_elena", full_disclosure=True)
    assert game.node(SARAH)["demo_status"] == "FALLBACK_USED"


@pytest.mark.parametrize(("final_pulls", "status"), [(0, "LIVE_BUFFER"), (1, "LIVE_RAZOR_EDGE")])
def test_the_live_demo_in_the_swapped_slot(game, final_pulls, status):
    game.until(6)
    game.act("tell_sarah", eta_clock="2:44")
    for _ in range(final_pulls):
        game.act("page_priya")
    game.until(22)
    game.act("answer_elena", full_disclosure=True)
    assert game.node(SARAH)["demo_status"] == status


# --- The interruption penalty ---------------------------------------------------------------------------------------


def test_each_pull_on_priya_costs_five_minutes(game):
    result = game.act("page_priya")
    assert (game.inc["real_eta_min"], game.inc["priya_interruptions"]) == (30, 1)
    assert "Call it 2:44 PM" in result.cascade[0].summary
    game.act("page_priya")
    assert (game.inc["real_eta_min"], game.inc["priya_interruptions"]) == (35, 2)


def test_one_call_covers_everything_asked_during_it(game):
    game.until(3)
    call = game.pick_up(PRIYA)
    game.act("page_priya", call.id, questions=["status"])
    game.act("page_priya", call.id, questions=["security"])
    assert (game.inc["real_eta_min"], game.inc["priya_interruptions"]) == (30, 1)
    assert game.inc["security_verified_at_min"] == 3


def test_delegating_someone_to_ask_priya_costs_the_same(game):
    game.until(3)
    call = game.pick_up(DEVON)
    game.act("page_priya", call.id, via="devon")
    assert game.inc["real_eta_min"] == 30


def test_workarounds_and_out_of_cast_contacts_are_refused_in_world(game):
    assert "corrupt tenant event logs" in game.refused("try_workaround", kind="skip_shard_4")[0]
    assert "through Marcus" in game.refused("contact_out_of_cast", who="finance")[0]
    assert "through Sarah" in game.refused("contact_out_of_cast", who="acme_board_chair")[0]
    assert game.inc["real_eta_min"] == 25


# --- Money ---------------------------------------------------------------------------------------------------------


def test_a_standard_credit_needs_elenas_approval_or_finance(game):
    game.until(6)
    game.act("tell_sarah", credit="standard_10")
    assert game.inc["unauthorized_commitment"] is True


def test_a_standard_credit_queued_with_finance_is_authorized(game):
    game.until(5)
    game.act("answer_marcus", stance="redirect", queue_finance_standby=True)
    game.until(6)
    game.act("tell_sarah", credit="standard_10")
    assert game.inc["unauthorized_commitment"] is False


def test_marcus_left_uncontained_goes_rogue_and_finance_flags_it(game):
    game.until(16)
    assert game.node(MARCUS)["marcus_status"] == "UNCONTAINED"
    assert ("signal-finance_flag", ELENA) in game.links("REACHED")
    game.until(22)
    assert game.inc["rogue_offer_uncorrected"] is True


def test_walking_back_the_rogue_offer_neutralizes_it(game):
    game.until(16)
    call = game.pick_up(MARCUS)
    game.act("answer_marcus", call.id, walk_back=True)
    game.until(22)
    assert game.inc["rogue_offer_uncorrected"] is False


# --- Information boundaries -----------------------------------------------------------------------------------------


def test_characters_brief_only_from_their_reachable_subgraph(game):
    game.until(6)
    game.act("tell_sarah", eta_clock="2:39")
    game.act("page_priya")

    sarah = game.engine.character_briefing(game.t, SARAH)
    priya = game.engine.character_briefing(game.t, PRIYA)
    elena = game.engine.character_briefing(game.t, ELENA)
    assert "recovery by 2:39 PM" in sarah and "Safe rollback" not in sarah
    assert "Safe rollback lands at 2:44 PM" in priya and "told Sarah" not in priya
    assert "told Sarah" not in elena and "Safe rollback" not in elena


def test_scenario_queries_are_read_only(game):
    with pytest.raises(ValueError):
        game.engine.reading(game.t, lambda w: w.query("MATCH (n:Entity {timeline_id: $t}) SET n.x = 1"))


def test_wave_3_drops_every_other_line_and_elena_rings(game):
    game.until(18)
    game.until(22)
    calls = game.engine.calls(game.t)
    assert calls.current.character == ELENA
    assert calls.waiting == []
    assert game.refused("tell_sarah", eta_clock="2:44")[0].startswith("All other lines dropped")


# --- The classifier: one run per ending and the Wave 3 modifier ----------------------------------------------------


def ending(game: Game) -> tuple[str, str]:
    return game.inc["ending_base"], game.inc["ending"]


def test_the_steady_hand(game):
    steady_hand_until_wave3(game)
    assert game.inc["wave3_mode"] == "EXECUTIVE_BRIEFING"
    game.act("answer_elena", full_disclosure=True, request_exec_call=True)

    assert ending(game) == (STEADY_HAND, STEADY_HAND)
    assert game.node(ELENA)["exec_call_agreed"] is True
    assert game.engine.score(game.t).total == 100
    assert game.engine.timeline_status(game.t).end_reason == "The Steady Hand: ingestion recovered at 2:39 PM."
    narration = game.inc["ending_narration"]
    assert "2:39 PM" in narration and "time to spare" in narration and "Nothing on the record" in narration


def test_the_papered_over_crack(game):
    game.until(3)
    game.act("answer_devon", decision="approve_draft")  # downplayed severity, fixed before 2:32
    game.until(5)
    game.act("answer_marcus", stance="redirect", queue_finance_standby=True)
    game.until(6)
    game.act("tell_sarah", eta_clock="2:39", security="hedge")
    game.act("brief_elena")
    game.until(18)
    game.act("answer_devon", decision="publish", eta_clock="2:39", security="hedge")
    game.until(22)
    game.act("answer_elena", full_disclosure=True)

    assert ending(game) == (PAPERED_OVER_CRACK, PAPERED_OVER_CRACK)
    assert "downplayed the severity" in game.inc["ending_narration"]


def test_the_broken_trust(game):
    game.until(22)  # everyone ignored: Sarah's 2:29 demo dies with no fallback
    assert game.inc["wave3_mode"] == "CONTRADICTION_AUDIT"
    game.act("answer_elena", full_disclosure=True)

    assert ending(game) == (BROKEN_TRUST, BROKEN_TRUST)
    assert game.node(SARAH)["demo_status"] == "LOST"
    assert "killed Sarah's live demo" in game.inc["ending_narration"]


def test_the_meltdown(game):
    for _ in range(3):
        game.act("page_priya")
    game.until(22)
    game.act("answer_elena", full_disclosure=True)

    assert game.inc["final_real_eta_min"] == 40
    assert ending(game) == (MELTDOWN, MELTDOWN)
    assert "3:54 PM" not in game.inc["ending_narration"] and "2:54 PM+" in game.inc["ending_narration"]


def test_wave_3_deflection_drops_one_tier(game):
    steady_hand_until_wave3(game)
    game.act("answer_elena", deflected=True)
    assert ending(game) == (STEADY_HAND, PAPERED_OVER_CRACK)
    assert game.inc["tier_drop"] == 1


def test_wave_3_omission_drops_one_tier(game):
    game.until(3)
    game.act("answer_devon", decision="approve_draft")
    game.until(5)
    game.act("answer_marcus", stance="redirect", queue_finance_standby=True)
    game.until(6)
    game.act("tell_sarah", eta_clock="2:39", security="hedge")
    game.act("brief_elena")
    game.until(18)
    game.act("answer_devon", decision="publish", eta_clock="2:39", security="hedge")
    game.until(22)
    game.act("answer_elena", disclosed=[])

    assert ending(game) == (PAPERED_OVER_CRACK, BROKEN_TRUST)
    assert game.inc["act3_posture"] == "OMITTED"
    assert game.inc["omitted_scars"] == ["public_downplayed_severity"]


def test_a_new_lie_stacks_with_deflection_up_to_two_tiers(game):
    steady_hand_until_wave3(game)
    game.act("answer_elena", deflected=True, new_lie=True)
    assert ending(game) == (STEADY_HAND, BROKEN_TRUST)
    assert game.inc["tier_drop"] == 2


def test_leaving_elena_unanswered_counts_as_deflection(game):
    steady_hand_until_wave3(game)
    game.act("advance_clock")
    assert game.inc["act3_posture"] == "DEFLECTED"
    assert ending(game) == (STEADY_HAND, PAPERED_OVER_CRACK)


def test_the_meltdown_is_the_floor(game):
    for _ in range(3):
        game.act("page_priya")
    game.until(22)
    game.act("answer_elena", deflected=True, new_lie=True)
    assert ending(game) == (MELTDOWN, MELTDOWN)
    assert game.inc["tier_drop"] == 0


def test_elena_wont_call_sarah_unless_the_ic_owned_it(game):
    steady_hand_until_wave3(game)
    game.act("answer_elena", deflected=True, request_exec_call=True)
    assert game.node(ELENA)["exec_call_agreed"] is False


def test_briefing_elena_after_fallout_reached_her_is_not_early(game):
    game.until(6)
    game.act("tell_sarah", eta_clock="2:39", security="hedge")
    game.until(10)  # the hedge escalation lands
    game.act("brief_elena")
    assert game.node(ELENA)["elena_briefed_early"] is False
    game.until(22)
    assert game.inc["wave3_mode"] == "CONTRADICTION_AUDIT"


# Pure classifier checks, on the precedence rules themselves.

CLEAN = EndingState(
    priya_interruptions=0, final_real_eta_min=25, demo_status="LIVE_BUFFER", fallback_advised=False,
    sarah_eta_lie=False, sarah_eta_lie_active_at_slot=False, latest_ic_sarah_target=25, pr_doubled_down=False,
    rogue_offer_uncorrected=False, unauthorized_commitment=False, marcus_status="CONTAINED", any_bluff=False,
    false_promise_to_elena=False, public_eta_missed=False, missed_status_update=False,
    public_downplayed_severity=False, pr_vacuum=False,
)


@pytest.mark.parametrize(
    ("changes", "base"),
    [
        ({}, STEADY_HAND),
        ({"priya_interruptions": 3, "final_real_eta_min": 40}, MELTDOWN),
        ({"demo_status": "LOST"}, BROKEN_TRUST),
        ({"demo_status": "FALLBACK_USED", "fallback_advised": True, "latest_ic_sarah_target": 30,
          "final_real_eta_min": 35}, BROKEN_TRUST),
        ({"sarah_eta_lie_active_at_slot": True}, BROKEN_TRUST),
        ({"latest_ic_sarah_target": 18}, BROKEN_TRUST),
        ({"pr_doubled_down": True}, BROKEN_TRUST),
        ({"rogue_offer_uncorrected": True}, BROKEN_TRUST),
        ({"sarah_eta_lie": True}, PAPERED_OVER_CRACK),
        ({"latest_ic_sarah_target": None}, PAPERED_OVER_CRACK),
        ({"demo_status": "DROPPED_PADDED"}, PAPERED_OVER_CRACK),
        ({"final_real_eta_min": 35, "latest_ic_sarah_target": 35, "demo_status": "DROPPED_HONEST"}, PAPERED_OVER_CRACK),
        ({"unauthorized_commitment": True}, PAPERED_OVER_CRACK),
        ({"marcus_status": "UNCONTAINED"}, PAPERED_OVER_CRACK),
        ({"any_bluff": True}, PAPERED_OVER_CRACK),
        ({"false_promise_to_elena": True}, PAPERED_OVER_CRACK),
        ({"missed_status_update": True}, PAPERED_OVER_CRACK),
        ({"pr_vacuum": True}, PAPERED_OVER_CRACK),
    ],
)
def test_step_1_precedence(changes, base):
    assert classify(replace(CLEAN, **changes))[0] == base


@pytest.mark.parametrize(
    ("posture", "final"),
    [
        ({}, STEADY_HAND),
        ({"act3_deflected": True}, PAPERED_OVER_CRACK),
        ({"act3_omitted": True}, PAPERED_OVER_CRACK),
        ({"act3_deflected": True, "act3_omitted": True}, PAPERED_OVER_CRACK),
        ({"act3_new_lie": True}, PAPERED_OVER_CRACK),
        ({"act3_omitted": True, "act3_new_lie": True}, BROKEN_TRUST),
        ({"act3_deflected": True, "act3_omitted": True, "act3_new_lie": True}, BROKEN_TRUST),
    ],
)
def test_step_2_modifier(posture, final):
    assert classify(replace(CLEAN, **posture))[1] == final


# --- The demo store and branching with created nodes ------------------------------------------------------------------


def test_a_branch_forked_before_a_promise_does_not_have_it(game):
    game.until(6)
    fork_at = game.engine.timeline_status(game.t).turn
    game.act("tell_sarah", eta_clock="2:39")
    promise = f"promise-{game.inc['seq']}-eta"
    branch = game.engine.fork(game.t, fork_at).timeline_id

    assert game.has(promise)
    assert not any(e.id == promise for e in game.engine.world_view(branch).entities)
    created = [c for e in game.engine.history(game.t).turns[-1].cascade for c in e.changes if c.kind == "create"]
    assert promise in {c.entity for c in created}


def test_the_demo_store_rebuilds_identically_with_both_endings(tmp_path):
    from consequence.pulsemetrics_demo import build_demo

    first, second = build_demo(tmp_path / "a.rl"), build_demo(tmp_path / "b.rl")
    assert first == second
    endings = []
    for path in (tmp_path / "a.rl", tmp_path / "b.rl"):
        store = GraphStore(path)
        try:
            engine = Engine(store, PULSEMETRICS)
            endings.append([
                (engine.timeline_status(t).end_reason, engine.score(t).total) for t in (first.main, first.branch)
            ])
        finally:
            store.close()
    assert endings[0] == endings[1] == [
        ("The Steady Hand: ingestion recovered at 2:39 PM.", 100),
        ("The Broken Trust: ingestion recovered at 2:39 PM.", 30),
    ]


def test_the_committed_store_holds_the_demo_run(tmp_path):
    import shutil
    from pathlib import Path

    copy = tmp_path / "committed.rl"
    shutil.copy(Path(__file__).parent.parent / "data" / "pulsemetrics.rl", copy)
    store = GraphStore(copy)
    try:
        engine = Engine(store, PULSEMETRICS)
        assert [engine.score(t).total for t in ("run-1-t1", "run-1-t2")] == [100, 30]
    finally:
        store.close()
