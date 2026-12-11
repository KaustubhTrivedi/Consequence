"""Implicit commitments through the HTTP API with fake providers and temporary stores."""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from consequence import commitments
from consequence.api import create_app
from consequence.engine import TranscriptLine
from consequence.limits import LLM_CALLS, LimitSettings, UsageLimits
from consequence.llm import ChatReply, ProviderUnavailable, TextReply, ToolCall
from consequence.scenario import PARTICIPANT
from consequence.scenarios.hotel import HOTEL
from consequence.scenarios.pulsemetrics import DEVON, MARCUS, PULSEMETRICS

LEAD = "guest-vip-lead"
MEAL = {"guest": LEAD, "kind": "meal", "amount": 200}
VERDICT = commitments.VERDICT_TOOL.name
TENTATIVE = "Let me check that."
# The offer as the light view says it, and as the lead says it: the lead is "me" in its own lines.
MEAL_SAID = "give the wedding party lead a meal worth 200"
MEAL_SAID_BY_LEAD = "give me a meal worth 200"
DONE_MEAL = f"Right, you'll {MEAL_SAID_BY_LEAD}."
MEAL_LINE = "A meal is on us for you, $200."


def verdict(value, reason="Because."):
    return ToolCall(VERDICT, {"verdict": value, "reason": reason})


def meal(amount=200, reply=TENTATIVE):
    params = {**MEAL, "amount": amount}
    return ChatReply(reply, ToolCall("compensate_guest", {**params, "paraphrase": "A lovely free dinner for everyone."}))


def room(room_id="room-303", reply=TENTATIVE):
    return ChatReply(reply, ToolCall("accept_room_change", {"reservation": "res-202", "room": room_id,
                                                           "paraphrase": "We move rooms."}))


class Judged:
    """A Character's replies and the judge's verdicts from scripts, recording every request.

    `during_judge` runs inside the next judge call, as another request might while it is in flight. A verdict may be
    a function of the judge's input text."""

    available = True

    def __init__(self, replies=(), verdicts=()):
        self.replies = list(replies)
        self.verdicts = list(verdicts)
        self.chats = []
        self.judged = []
        self.during_judge = None

    def converse(self, system, messages, tools):
        self.chats.append((system, list(messages), list(tools)))
        return self.replies.pop(0) if self.replies else ChatReply(f"Reply {len(self.chats)}.")

    def complete(self, system, user_text, tools):
        self.judged.append((system, user_text, list(tools)))
        hook, self.during_judge = self.during_judge, None
        if hook is not None:
            hook()
        result = self.verdicts.pop(0)
        if callable(result):
            result = result(user_text)
        if isinstance(result, Exception):
            raise result
        return result


class Speech:
    available = True

    def __init__(self):
        self.spoken = []

    def mint_token(self):
        return "token"

    def synthesize(self, character, text, voice=None):
        self.spoken.append((character, text))
        return b"audio"


def call(client):
    timeline = client.post("/runs", json={"seed": 1}).json()["timeline_id"]
    # Decline the Turn-0 calls (the technician, then the Lee family), so the line is free for the lead.
    while (ringing := client.get(f"/timelines/{timeline}/conversation").json()) is not None:
        assert client.post(f"/conversations/{ringing['id']}/decline").status_code == 200
    conversation = client.post(f"/timelines/{timeline}/conversations", json={"character": LEAD}).json()
    return timeline, conversation["id"]


def say(client, conversation, text="Hello", commit="implicit"):
    body = {"text": text} if commit is None else {"text": text, "commit": commit}
    response = client.post(f"/conversations/{conversation}/say", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def agreed_in(client, conversation):
    return client.app.state.engine._store.run(
        lambda tx: [
            (r["id"], r["status"], r["actor"])
            for r in tx.execute(
                "MATCH (a:Action)-[:AGREED_IN]->(:Conversation {id: $c}) "
                "RETURN a.id AS id, a.status AS status, a.actor AS actor ORDER BY id",
                {"c": conversation},
            )
        ]
    )


def actions_in_graph(client):
    return client.app.state.engine._store.run(lambda tx: tx.execute("MATCH (a:Action) RETURN count(a) AS n")[0]["n"])


def say_raw(client, conversation, text, commit="implicit"):
    return client.post(f"/conversations/{conversation}/say", json={"text": text, "commit": commit})


def transcript(client, conversation):
    return [(x["speaker"], x["text"]) for x in client.get(f"/conversations/{conversation}").json()["transcript"]]


def test_clear_decision_can_use_terms_already_established_in_the_call(tmp_path):
    opening = "I can fit the wedding party in Room 303."

    def by_context(user_text):
        assert opening in user_text
        assert 'Participant said: "Go ahead and move us there."' in user_text
        assert '"room-303" (Room 303)' in user_text
        return verdict("committed", "There refers to the only room just discussed.")

    provider = Judged([ChatReply(opening), room()], [by_context])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)
        say(client, conversation, "Where can we fit the wedding party?")
        result = say(client, conversation, "Go ahead and move us there.")
        assert result["commitment"]["result"]["status"] == "accepted"
        assert result["commitment"]["sentence"]
        assert result["reply"].endswith("Room 303 for Reservation 202.")
        assert result["proposal"] is None
        assert actions_in_graph(client) == 1


def test_the_suite_resolves_to_the_single_suite_in_the_hotel_briefing(tmp_path):
    line = "Move them to the suite."
    lee = "guest-lee"
    proposal = ToolCall("relocate_guest", {"guest": lee, "room": "room-501"})

    def by_briefing(user_text):
        assert "The hotel lists these suites: Suite 501 [id room-501]" in user_text
        assert f'Participant said: "{line}"' in user_text
        return verdict("committed")

    provider = Judged([ChatReply("We need somewhere dry.", proposal)], [by_briefing])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        timeline = client.post("/runs", json={"seed": 1}).json()["timeline_id"]
        calls = client.get(f"/timelines/{timeline}/calls").json()
        conversation = next(call["conversation_id"] for call in calls["waiting"] if call["uid"] == lee)
        assert client.post(f"/conversations/{conversation}/answer").status_code == 200
        result = say(client, conversation, line)
        assert result["commitment"]["result"]["status"] == "accepted"
        assert result["commitment"]["params"]["room"] == "room-501"
        assert result["reply"] == "Right, you'll move us to Suite 501."
        assert result["proposal"] is None


def test_judge_asks_for_missing_detail_without_publishing_guessed_terms(tmp_path):
    question = "Which room should we take?"
    judgment = ToolCall(VERDICT, {
        "verdict": "unsure", "reason": "Two rooms could fit.", "clarification": question,
    })
    provider = Judged([room(reply="So that's Room 303, then?"), room()], [judgment, verdict("committed")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)
        result = say(client, conversation, "Move the wedding party to another room.")
        assert result["commitment"]["verdict"] == "unsure"
        assert result["reply"] == question
        assert result["proposal"] is None
        assert client.app.state.offers.offer_ids(conversation) == []
        assert actions_in_graph(client) == 0
        resolved = say(client, conversation, "Room 303.")
        assert resolved["commitment"]["result"]["status"] == "accepted"
        assert actions_in_graph(client) == 1


@pytest.mark.parametrize(
    "character,ticks,line,tool,params,event",
    [
        (DEVON, 1, "Yeah, post the honest update.", "answer_devon", {"decision": "publish"}, "public_post_published"),
        (MARCUS, 2, "Fine, give Marcus the standard credit.", "answer_marcus", {"stance": "redirect"},
         "marcus_answered"),
    ],
)
def test_pulsemetrics_short_decisions_take_effect_without_a_confirmation(
    tmp_path, character, ticks, line, tool, params, event
):
    provider = Judged([ChatReply("Understood.", ToolCall(tool, params))], [verdict("committed")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider, scenario=PULSEMETRICS)) as client:
        timeline = client.post("/runs", json={"seed": 1}).json()["timeline_id"]
        for _ in range(ticks):
            assert client.post(f"/timelines/{timeline}/actions", json={"type": "advance_clock"}).status_code == 200
        calls = client.get(f"/timelines/{timeline}/calls").json()
        current = calls["current"]
        conversation = (
            current["id"] if current and current["character"] == character
            else next(call["conversation_id"] for call in calls["waiting"] if call["uid"] == character)
        )
        assert client.post(f"/conversations/{conversation}/answer").status_code == 200
        result = say(client, conversation, line)
        assert result["commitment"]["result"]["status"] == "accepted"
        assert event in [entry["type"] for entry in result["commitment"]["result"]["cascade"]]
        assert result["reply"].endswith(".")
        assert result["proposal"] is None


# Committed: the server submits, and the Character says the outcome instead of its own reply.


def test_a_committed_concession_is_submitted_and_its_outcome_said_instead_of_the_reply(tmp_path):
    provider = Judged([meal(reply="Wonderful, dinner is settled!")],
                      [verdict("committed", "Dinner, the lead and $200 are all said.")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        timeline, conversation = call(client)

        result = say(client, conversation, "A meal is on us for you, $200.")

        # The Character's own reply is never said: the outcome, in its voice, is.
        assert result["reply"] == DONE_MEAL
        commitment = result["commitment"]
        assert commitment["verdict"] == "committed"
        assert (commitment["type"], commitment["params"], commitment["actor"]) == ("compensate_guest", MEAL, PARTICIPANT)
        assert commitment["result"]["status"] == "accepted" and commitment["result"]["actor"] == PARTICIPANT
        assert commitment["sentence"] == f"Agreed: you'll {MEAL_SAID}."
        assert "line" not in commitment
        assert result["proposal"] is None
        assert agreed_in(client, conversation) == [(commitment["result"]["action_id"], "accepted", PARTICIPANT)]
        [turn] = client.get(f"/timelines/{timeline}/history").json()["turns"]
        assert turn["action"]["conversation_id"] == conversation
        assert turn["action"]["input_text"] is None
        assert transcript(client, conversation) == [
            (PARTICIPANT, "A meal is on us for you, $200."), (LEAD, DONE_MEAL),
        ]


def test_a_committed_character_action_carries_the_character(tmp_path):
    provider = Judged([room()], [verdict("committed", "Both named.")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)

        result = say(client, conversation, "Please take Room 303 for Reservation 202.")

        commitment = result["commitment"]
        assert commitment["actor"] == LEAD
        assert commitment["result"]["status"] == "accepted" and commitment["result"]["actor"] == LEAD
        assert result["reply"] == "Right, I'll take Room 303 for Reservation 202."
        assert commitment["sentence"] == "Agreed: Wedding party lead will take Room 303 for Reservation 202."
        assert agreed_in(client, conversation) == [(commitment["result"]["action_id"], "accepted", LEAD)]


def test_a_refused_commitment_is_said_with_its_reason_and_can_be_spoken(tmp_path, offers_gone_stale):
    provider = Judged([room("room-201", "Room 201, perfect, see you there!")], [verdict("committed", "Both.")])
    speech = Speech()
    with TestClient(create_app(tmp_path / "c.rl", provider=provider, speech=speech)) as client:
        timeline, conversation = call(client)

        result = say(client, conversation, "You'll have Room 201 for Reservation 202.")

        commitment = result["commitment"]
        assert commitment["result"]["status"] == "rejected"
        assert commitment["result"]["reasons"] == ["Room 201 is flooded"]
        assert result["reply"] == "I'm sorry, that can't be done: Room 201 is flooded."
        assert commitment["sentence"] == (
            "Not possible: Wedding party lead can't take Room 201 for Reservation 202 (Room 201 is flooded)."
        )
        assert agreed_in(client, conversation) == [(commitment["result"]["action_id"], "rejected", LEAD)]
        [record] = client.get(f"/timelines/{timeline}/history").json()["rejected_after"]
        assert record["conversation_id"] == conversation
        # The trainee's line, the refusal note for the Character, then the refusal said aloud: never "perfect".
        lines = transcript(client, conversation)
        assert [speaker for speaker, _ in lines] == [PARTICIPANT, "system", LEAD]
        assert lines[-1] == (LEAD, result["reply"])
        spoken = client.post("/speech/synthesize", json={"conversation_id": conversation, "text": result["reply"]})
        assert spoken.status_code == 200
        assert speech.spoken == [(LEAD, result["reply"])]


def test_a_turn_that_ends_the_timeline_keeps_its_acknowledgment(tmp_path):
    provider = Judged([meal()], [verdict("committed", "All said.")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        timeline, conversation = call(client)
        # Five ordinary Turns: the next one reaches the hotel's turn cap and ends the Timeline.
        for _ in range(5):
            submitted = client.post(f"/timelines/{timeline}/actions", json={
                "type": "compensate_guest", "params": {"guest": "guest-ana", "kind": "meal", "amount": 10}})
            assert submitted.json()["status"] == "accepted" and not submitted.json()["ended"]

        result = say(client, conversation, "A meal is on us for you, $200.")

        assert result["commitment"]["result"]["ended"] is True
        assert result["reply"] == DONE_MEAL
        # The real close state: the ending Turn closed the call, with the acknowledgment in it.
        assert (result["ended"], result["close_reason"]) == (True, "Timeline ended")
        call_now = client.get(f"/conversations/{conversation}").json()
        assert (call_now["status"], call_now["close_reason"]) == ("closed", "Timeline ended")
        assert [(x["speaker"], x["text"]) for x in call_now["transcript"]][-1] == (LEAD, DONE_MEAL)


# Judging by meaning: the judge's verdict is final. Nothing on the line is checked for wording.

@pytest.mark.parametrize("line", [
    "No, don't give them dinner.", "What would dinner cost?", "Maybe we can give them dinner.",
])
def test_discussion_does_not_record_an_action_even_if_the_character_calls_a_tool(tmp_path, line):
    provider = Judged([meal(reply="I can tell you what we offer for dinner.")], [verdict("not_committed")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)
        result = say(client, conversation, line)
        assert result["commitment"]["verdict"] == "not_committed"
        assert result["proposal"] is None
        assert actions_in_graph(client) == 0


def confirm_card(client, timeline, card):
    return client.post(f"/timelines/{timeline}/actions", json={
        "type": card["type"], "params": card["params"], "actor": card["actor"],
        "conversation_id": card.get("conversation_id"), "offer_id": card["offer_id"],
    })


@pytest.mark.parametrize("card_finished", [False, True])
def test_spoken_reply_cannot_replace_the_card_being_confirmed(tmp_path, monkeypatch, card_finished):
    provider = Judged([meal(), meal()], [verdict("committed")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        timeline, conversation = call(client)
        card = {**say(client, conversation, MEAL_LINE, commit="confirm")["proposal"], "conversation_id": conversation}
        before = transcript(client, conversation)
        engine = client.app.state.engine
        submit = engine.submit
        judging = threading.Event()
        resume_judge = threading.Event()
        confirming = threading.Event()
        resume_card = threading.Event()

        def pause_judge():
            judging.set()
            assert resume_judge.wait(10)

        def pause_card(*args, **kwargs):
            if args[7] is None:  # no SpokenOutcome on card submissions
                confirming.set()
                assert resume_card.wait(10)
            return submit(*args, **kwargs)

        provider.during_judge = pause_judge
        monkeypatch.setattr(engine, "submit", pause_card)
        with ThreadPoolExecutor(max_workers=2) as workers:
            spoken = workers.submit(say_raw, client, conversation, "Go ahead and comp their meal.")
            try:
                assert judging.wait(10)
                clicked = workers.submit(confirm_card, client, timeline, card)
                assert confirming.wait(10)
                if card_finished:
                    resume_card.set()
                    assert clicked.result(timeout=10).json()["status"] == "accepted"
                resume_judge.set()
                response = spoken.result(timeout=10)
                if not card_finished:
                    assert client.app.state.offers.offer_ids(conversation) == [card["offer_id"]]
            finally:
                resume_judge.set()
                resume_card.set()
            assert clicked.result(timeout=10).json()["status"] == "accepted"

        assert response.status_code == 409, response.text
        assert response.json()["detail"] == (
            "This offer has already been redeemed." if card_finished else "This offer is being redeemed."
        )
        assert actions_in_graph(client) == 1
        assert transcript(client, conversation) == before


def test_overlapping_clear_decisions_from_the_same_snapshot_record_once(tmp_path):
    provider = Judged([meal(), meal()], [verdict("committed"), verdict("committed")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)
        judging = threading.Event()
        resume = threading.Event()

        def pause_judge():
            judging.set()
            assert resume.wait(10)

        provider.during_judge = pause_judge
        with ThreadPoolExecutor(max_workers=1) as workers:
            older = workers.submit(say_raw, client, conversation, MEAL_LINE)
            try:
                assert judging.wait(10)
                assert say(client, conversation, MEAL_LINE)["commitment"]["result"]["status"] == "accepted"
            finally:
                resume.set()
            assert older.result(timeout=10).status_code == 409
        assert actions_in_graph(client) == 1
        assert transcript(client, conversation) == [(PARTICIPANT, MEAL_LINE), (LEAD, DONE_MEAL)]


def test_a_failure_after_recording_does_not_make_an_offer_retryable(tmp_path, monkeypatch):
    provider = Judged([meal()])
    app = create_app(tmp_path / "c.rl", provider=provider)
    with TestClient(app, raise_server_exceptions=False) as client:
        timeline, conversation = call(client)
        card = {**say(client, conversation, MEAL_LINE, commit="confirm")["proposal"], "conversation_id": conversation}
        engine = app.state.engine

        def fail_after_recording(_):
            raise RuntimeError("call update failed after recording")

        monkeypatch.setattr(engine, "_update_calls", fail_after_recording)
        assert confirm_card(client, timeline, card).status_code == 500
        retry = confirm_card(client, timeline, card)
        assert (retry.status_code, retry.json()["detail"]) == (409, "This offer has already been redeemed.")
        assert actions_in_graph(client) == 1


def test_a_judged_commitment_the_engine_refuses_is_recorded_as_rejected(tmp_path, offers_gone_stale):
    provider = Judged([room("room-201")], [verdict("committed", "A clear yes.")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        timeline, conversation = call(client)

        result = say(client, conversation, "Yes, move them to Room 201 for Reservation 202.")

        assert result["commitment"]["verdict"] == "committed"
        assert result["commitment"]["result"]["status"] == "rejected"
        assert result["reply"] == "I'm sorry, that can't be done: Room 201 is flooded."
        assert [r[1] for r in agreed_in(client, conversation)] == ["rejected"]


# Not committed, unjudged: the Character's own reply stands, and nothing is submitted.


@pytest.mark.parametrize(
    "bad",
    [
        ProviderUnavailable("down"),
        TextReply("I think so?"),
        ToolCall(VERDICT, {"verdict": "yes", "reason": "x"}),
        ToolCall(VERDICT, {"verdict": "committed"}),
        ToolCall(VERDICT, {"verdict": "committed", "reason": "  "}),
        ToolCall(VERDICT, {"verdict": ["committed"], "reason": "x"}),
        ToolCall("compensate_guest", {}),
    ],
)
def test_a_failed_or_malformed_judgement_does_not_sound_like_acceptance(tmp_path, bad):
    provider = Judged([meal()], [bad])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)

        result = say(client, conversation, "A meal is on us for you, $200.")

        assert result["reply"] == commitments.UNJUDGED_LINE
        commitment = result["commitment"]
        assert commitment["verdict"] == "unjudged"
        assert (commitment["result"], commitment["sentence"]) == (None, None)
        # The card stands, so the client can fall back to a confirmation.
        assert result["proposal"] is None
        assert actions_in_graph(client) == 0
        assert transcript(client, conversation) == [(PARTICIPANT, "A meal is on us for you, $200."),
                                                    (LEAD, commitments.UNJUDGED_LINE)]


def test_not_committed_leaves_the_characters_own_reply_as_the_one_follow_up(tmp_path):
    """The Character's own reply is its follow-up: the server asks nothing more (aa8.14, replacing aa8.13's plain
    question), so there is never more than one."""
    provider = Judged([meal(reply="What would you like, then?")], [verdict("not_committed", "A question.")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)

        result = say(client, conversation, "What would you like for dinner?")
        say(client, conversation, "Hm.")

        assert result["commitment"]["verdict"] == "not_committed"
        assert result["reply"] == "What would you like, then?"
        assert (result["commitment"]["result"], result["commitment"]["sentence"]) == (None, None)
        assert actions_in_graph(client) == 0
        assert transcript(client, conversation)[:2] == [
            (PARTICIPANT, "What would you like for dinner?"), (LEAD, "What would you like, then?"),
        ]
        assert result["proposal"] is None
    # Nothing is pending: the Character's next prompt has no read-back note.
    _, messages, _ = provider.chats[1]
    assert "[System note]" not in messages[-1].text


# Usage limits: at most two LLM calls per exchange, the judge counted.


def test_the_judge_counts_against_the_usage_limits(tmp_path):
    limits = UsageLimits(LimitSettings(daily_llm_calls=3))
    provider = Judged([meal(), meal()], [verdict("not_committed", "A question.")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider, limits=limits)) as client:
        _, conversation = call(client)

        say(client, conversation, "Dinner?")
        assert limits._used[LLM_CALLS] == 2

        result = say(client, conversation, "Dinner is on us.")

        assert result["commitment"]["verdict"] == "unjudged"
        assert actions_in_graph(client) == 0
        assert len(provider.judged) == 1
        assert client.get("/capabilities").json()["character_llm"] is False


def test_a_rate_limited_judge_reports_the_decision_did_not_go_through(tmp_path):
    limits = UsageLimits(LimitSettings(rate_per_minute=1))
    provider = Judged([meal()], [verdict("committed", "x")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider, limits=limits)) as client:
        _, conversation = call(client)

        result = say(client, conversation, "Dinner is on us.")

        assert result["commitment"]["verdict"] == "unjudged"
        assert result["reply"] == commitments.UNJUDGED_LINE
        assert provider.judged == []
        assert actions_in_graph(client) == 0


def test_the_judge_runs_only_on_an_offered_proposal_in_implicit_mode(tmp_path):
    provider = Judged([ChatReply("Hello."), meal(), ChatReply("Bye.", ToolCall("end_conversation", {}))])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)

        plain = say(client, conversation, "Hi.")
        confirm = say(client, conversation, "Dinner is on us.", commit=None)
        ended = say(client, conversation, "Bye.")

        assert "commitment" not in plain
        assert "commitment" not in confirm and confirm["proposal"]["offer_id"]
        assert "commitment" not in ended and ended["ended"]
    assert provider.judged == []


# Races: no lock is held across the judge, and an overtaken exchange leaves no trace.


def test_a_commitment_overtaken_while_it_is_judged_is_not_saved_or_submitted(tmp_path):
    provider = Judged([meal()], [verdict("committed", "x")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)
        engine = client.app.state.engine
        provider.during_judge = lambda: engine.append_exchange(
            conversation, [TranscriptLine(PARTICIPANT, "Wait."), TranscriptLine(LEAD, "Yes?")]
        )

        response = say_raw(client, conversation, "A meal is on us for you, $200.")

        # As for any exchange another got in ahead of: a conflict, and nothing recorded.
        assert response.status_code == 409
        assert actions_in_graph(client) == 0
        assert transcript(client, conversation) == [(PARTICIPANT, "Wait."), (LEAD, "Yes?")]


def test_an_older_unsure_judgement_finishing_late_leaves_the_newer_clarification_alone(tmp_path):
    older_judgement = ToolCall(VERDICT, {
        "verdict": "unsure", "reason": "Older.", "clarification": "How much can you offer?",
    })
    question = "Which part of the wedding party is it for?"
    newer_judgement = ToolCall(VERDICT, {
        "verdict": "unsure", "reason": "Newer.", "clarification": question,
    })
    provider = Judged([meal(500), meal(200)], [newer_judgement, older_judgement])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)
        offers = client.app.state.offers
        newer = {}

        def newer_exchange():
            # Runs on another thread, as a second request would, while the first exchange's judge is in flight.
            worker = threading.Thread(target=lambda: newer.update(say(client, conversation, "Dinner, $200.")))
            worker.start()
            worker.join(10)

        provider.during_judge = newer_exchange
        older = say_raw(client, conversation, "Dinner is on us.")

        assert newer["reply"] == question
        assert older.status_code == 409
        assert transcript(client, conversation) == [(PARTICIPANT, "Dinner, $200."), (LEAD, question)]
        assert offers.offer_ids(conversation) == []


# The Character's side, and staying domain-free.


def test_implicit_mode_tells_the_character_its_reply_never_settles_anything(tmp_path):
    provider = Judged([ChatReply("Hi."), ChatReply("Hi.")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)
        say(client, conversation, "Hello.", commit="confirm")
        say(client, conversation, "Hello.", commit="implicit")

    confirm_system, implicit_system = provider.chats[0][0], provider.chats[1][0]
    assert "must confirm" in confirm_system
    assert "must confirm" not in implicit_system
    assert "ask the participant to confirm a clear decision" in implicit_system
    assert "the outcome will be spoken for you after validation" in implicit_system


def test_the_judge_and_its_lines_are_domain_free():
    text = " ".join(
        [commitments.JUDGE_PROMPT, commitments.VERDICT_TOOL.description, commitments.DONE, commitments.REFUSED]
    ).lower()
    for word in ("hotel", "guest", "room", "wedding", "trainee", *(a.name for a in HOTEL.action_types)):
        assert word not in text


def test_an_unknown_commit_mode_is_refused(tmp_path):
    with TestClient(create_app(tmp_path / "c.rl", provider=Judged())) as client:
        _, conversation = call(client)
        response = client.post(f"/conversations/{conversation}/say", json={"text": "Hi", "commit": "auto"})
        assert response.status_code == 422
