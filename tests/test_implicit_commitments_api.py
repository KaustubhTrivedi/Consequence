"""Implicit commitments (ADR-0005), through the HTTP API with fake providers.

With `commit: "implicit"`, a commitment judge decides from the Participant's latest line alone whether they committed
to the Proposal the Character just offered, read as the simulation would record it (type, actor, validated params).
A committed Proposal is submitted by the server through the same provenance path as a confirmed card. The exchange is
saved only once the verdict is in: when it is committed or unsure, the Character's own reply is never said or saved,
and the server's line in the Character's voice (done, refused and why, or a read-back to confirm) takes its place.
Judging by meaning (aa8.20): the judge model alone classifies the line, so an affirmative reply to a read-back
("Yes, that's right.") commits and a refusal, change, question or hedge does not. The server runs no wording checks;
it keeps only the structural ones (a read-back was spoken, the line answers the latest one, a read-back is redeemed
once, the engine validates the Action).
"""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from consequence import commitments
from consequence.api import create_app
from consequence.engine import ConversationChanged, TranscriptLine
from consequence.limits import LLM_CALLS, LimitSettings, UsageLimits
from consequence.llm import ChatReply, ProviderUnavailable, TextReply, ToolCall
from consequence.scenario import PARTICIPANT
from consequence.scenarios.hotel import HOTEL

LEAD = "guest-vip-lead"
MEAL = {"guest": LEAD, "kind": "meal", "amount": 200}
VERDICT = commitments.VERDICT_TOOL.name
TENTATIVE = "Let me check that."
# The offer as the light view says it, and as the lead says it: the lead is "me" in its own lines.
MEAL_SAID = "give the wedding party lead a meal worth 200"
MEAL_SAID_BY_LEAD = "give me a meal worth 200"
CLARIFY_MEAL = f"Just so I have it exactly: you'll {MEAL_SAID_BY_LEAD}. Is that right?"
DONE_MEAL = f"All right, that's settled: you'll {MEAL_SAID_BY_LEAD}."
MEAL_LINE = "A meal is on us for you, $200."


def verdict(value, reason="Because."):
    return ToolCall(VERDICT, {"verdict": value, "reason": reason})


def by_read_back(user_text):
    """A judge that answers as its criteria say: an affirmative reply commits only to a read-back just spoken."""
    return verdict("committed" if commitments.READ_BACK in user_text else "unsure", "By the criteria.")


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


def read_back_meal(client, conversation, provider, amount=200):
    """Get the server's read-back of the meal at `amount` said, as the last line of the call."""
    provider.replies.insert(0, meal(amount))
    provider.verdicts.insert(0, verdict("unsure", "No terms said."))
    result = say(client, conversation, "Something about dinner.")
    assert result["reply"].startswith("Just so I have it exactly")
    return result


def say_raw(client, conversation, text, commit="implicit"):
    return client.post(f"/conversations/{conversation}/say", json={"text": text, "commit": commit})


def transcript(client, conversation):
    return [(x["speaker"], x["text"]) for x in client.get(f"/conversations/{conversation}").json()["transcript"]]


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
        assert result["reply"] == "All right, that's settled: I'll take Room 303 for Reservation 202."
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

AFFIRMATIVE = [
    "Yes, that's right.", "Yes.", "Yeah, that's right.", "Yep, go ahead!", "Absolutely, please do.", "Sure.",
    "That is correct, thank you.", "Yes, exactly, that's what I want.", "Okay, sounds good.", "Do it.",
]


@pytest.mark.parametrize("answer", AFFIRMATIVE)
def test_an_affirmative_reply_to_the_read_back_commits_when_the_judge_says_commit(tmp_path, answer):
    provider = Judged([meal()], [verdict("committed", "An affirmative reply to the read-back.")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)
        read_back_meal(client, conversation, provider)

        result = say(client, conversation, answer)

        assert result["commitment"]["verdict"] == "committed"
        assert result["commitment"]["result"]["status"] == "accepted"
        assert result["reply"] == DONE_MEAL
        assert actions_in_graph(client) == 1
    _, user_text, _ = provider.judged[-1]
    assert commitments.READ_BACK in user_text
    # Before answering a read-back, the Character is told one is pending, in words no model wrote.
    _, messages, _ = provider.chats[-1]
    assert messages[-1].text.startswith(f"[System note] {commitments.READ_BACK_NOTE}")


@pytest.mark.parametrize(
    "line",
    [
        "Yes?", "Do I have to?", "Yes, but make it 100.", "No, don't do that.", "Not that one.", "Could we do a cake?",
        "Maybe, let me think.", "Never mind.",
    ],
)
def test_the_judge_alone_decides_so_any_wording_commits_on_its_verdict(tmp_path, line):
    """The server drops its wording checks: no question mark, change word or number is read from the line. Whatever
    the judge says committed commits, so the criteria in its prompt are what keep a refusal or a hedge from it."""
    provider = Judged([meal()], [verdict("committed", "The judge's meaning.")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)
        read_back_meal(client, conversation, provider)

        result = say(client, conversation, line)

        assert result["commitment"]["verdict"] == "committed"
        assert result["commitment"]["result"]["status"] == "accepted"


def test_the_prompt_tells_the_judge_what_commits_and_what_does_not():
    prompt = commitments.JUDGE_PROMPT.lower()
    assert "affirmative reply commits" in prompt and "that's right" in prompt
    for does_not_commit in ("refusal does not commit", "change does not commit", "question or a hedge does not commit"):
        assert does_not_commit in prompt
    assert "by what the line means" in prompt


@pytest.mark.parametrize("answer", AFFIRMATIVE[:3])
def test_an_unsure_judge_reads_the_offer_back_again_and_commits_nothing(tmp_path, answer):
    provider = Judged([meal()], [verdict("unsure", "Not clearly a yes.")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)
        read_back_meal(client, conversation, provider)

        result = say(client, conversation, answer)

        assert result["commitment"]["verdict"] == "unsure"
        assert result["reply"] == CLARIFY_MEAL
        assert result["commitment"]["result"] is None
        assert actions_in_graph(client) == 0
        assert client.app.state.offers.attached(conversation) is not None


@pytest.mark.parametrize("answer", ["No, don't.", "Yes, that's right.", "What does that cost?"])
def test_a_declining_judge_leaves_the_characters_own_reply_and_commits_nothing(tmp_path, answer):
    provider = Judged([meal(reply="Of course, no problem.")], [verdict("not_committed", "A refusal.")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)
        read_back_meal(client, conversation, provider)

        result = say(client, conversation, answer)

        assert result["commitment"]["verdict"] == "not_committed"
        assert result["reply"] == "Of course, no problem."
        assert result["commitment"]["result"] is None
        assert actions_in_graph(client) == 0
        assert transcript(client, conversation)[-2:] == [(PARTICIPANT, answer), (LEAD, "Of course, no problem.")]


def test_an_explicit_commitment_without_a_read_back_is_judged_with_no_read_back(tmp_path):
    provider = Judged([meal()], [by_read_back])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)

        result = say(client, conversation, "Yes, that's right.")

        # The judge is told no read-back came before, so by its criteria a bare yes is not a commitment: the server
        # reads the offer back instead of committing.
        assert result["commitment"]["verdict"] == "unsure"
        assert result["reply"] == CLARIFY_MEAL
        assert actions_in_graph(client) == 0
    _, user_text, _ = provider.judged[0]
    assert commitments.NO_READ_BACK in user_text and commitments.READ_BACK not in user_text


def test_the_read_back_then_a_yes_commits_when_the_judge_follows_its_criteria(tmp_path):
    provider = Judged([meal(), meal()], [by_read_back, by_read_back])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)
        say(client, conversation, "Something about dinner.")

        say(client, conversation, "Yes, that's right.")
        result = client.get(f"/conversations/{conversation}").json()

        # First line read back, the second ("Yes, that's right.") answered it and committed.
        assert actions_in_graph(client) == 1
        assert [x["text"] for x in result["transcript"]][-1] == DONE_MEAL


# Structural checks: what the judge is told a line answers. The judge here answers as its criteria say.


def test_a_read_back_is_only_answered_by_the_very_next_line(tmp_path):
    provider = Judged([meal()], [by_read_back])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)
        read_back_meal(client, conversation, provider)
        # A line lands after the read-back: the read-back is no longer what "Yes" answers.
        client.app.state.engine.append_exchange(conversation, [TranscriptLine("system", "Something happened.")])

        result = say(client, conversation, "Yes, that's right.")

        assert result["commitment"]["verdict"] == "unsure"
        assert actions_in_graph(client) == 0
    _, user_text, _ = provider.judged[-1]
    assert commitments.NO_READ_BACK in user_text
    _, messages, _ = provider.chats[-1]
    assert commitments.READ_BACK_NOTE not in messages[-1].text


def test_a_change_to_a_read_back_is_judged_against_it_and_the_new_terms_are_offered_as_the_characters_card(tmp_path):
    changed = meal(200, reply="$200 then, is that right?")
    provider = Judged([changed], [verdict("not_committed", "A change of amount, not a yes.")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)
        read_back_meal(client, conversation, provider, amount=500)

        # The read-back was for $500; the trainee changes it, and the Character offers $200 in reply.
        result = say(client, conversation, "Actually, make it $200.")

        # The line is judged against the $500 read-back it answers, never against the newer $200 Proposal.
        assert result["commitment"]["verdict"] == "not_committed"
        assert result["commitment"]["params"]["amount"] == 500
        assert actions_in_graph(client) == 0
        # Not committed, the read-back is resolved: the Character's own reply stands, and its $200 card is the fresh
        # offer, so the newer Proposal is not lost.
        assert result["reply"] == "$200 then, is that right?"
        assert result["proposal"]["params"]["amount"] == 200 and result["proposal"]["offer_id"]
        assert client.app.state.offers.attached(conversation) is None
    _, user_text, _ = provider.judged[-1]
    assert commitments.READ_BACK in user_text and "amount: 500" in user_text


# A pending read-back is judged against the very next line even when the Character's reply carries no tool call
# (aa8.20, owner decision 2026-12-05): "Yes, that's right." then "Great, I'll call them." must still commit.

NO_TOOL = "Great, I'll call them."


def test_a_yes_to_a_pending_read_back_commits_even_when_the_reply_has_no_tool_call(tmp_path):
    provider = Judged([], [verdict("committed", "An affirmative reply to the read-back.")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)
        read_back_meal(client, conversation, provider)
        provider.replies.append(ChatReply(NO_TOOL))

        result = say(client, conversation, "Yes, that's right.")

        commitment = result["commitment"]
        assert commitment["verdict"] == "committed"
        assert (commitment["type"], commitment["params"], commitment["actor"]) == ("compensate_guest", MEAL, PARTICIPANT)
        assert commitment["result"]["status"] == "accepted"
        assert commitment["sentence"] == f"Agreed: you'll {MEAL_SAID}."
        # The Character's own words are never said: the outcome, in its voice, is.
        assert result["reply"] == DONE_MEAL
        assert result["proposal"] is None
        assert actions_in_graph(client) == 1
        assert agreed_in(client, conversation) == [(commitment["result"]["action_id"], "accepted", PARTICIPANT)]
        assert transcript(client, conversation)[-2:] == [(PARTICIPANT, "Yes, that's right."), (LEAD, DONE_MEAL)]
        assert NO_TOOL not in [text for _, text in transcript(client, conversation)]
        assert client.app.state.offers.attached(conversation) is None
    # The judge saw the pending read-back's own offer, told it was read back.
    _, user_text, _ = provider.judged[-1]
    assert commitments.READ_BACK in user_text and "amount: 200" in user_text


@pytest.mark.parametrize("answer", ["unsure", "not_committed"])
def test_a_pending_read_back_is_not_committed_unless_the_judge_commits(tmp_path, answer):
    provider = Judged([], [verdict(answer, "Not clearly a yes.")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)
        read_back_meal(client, conversation, provider)
        provider.replies.append(ChatReply(NO_TOOL))

        result = say(client, conversation, "Yes, that's right.")

        assert result["commitment"]["verdict"] == answer
        assert result["commitment"]["result"] is None
        assert actions_in_graph(client) == 0
        if answer == "unsure":
            # The offer is read back again, still pending.
            assert result["reply"] == CLARIFY_MEAL
            assert client.app.state.offers.attached(conversation) is not None
        else:
            assert result["reply"] == NO_TOOL
            assert transcript(client, conversation)[-2:] == [(PARTICIPANT, "Yes, that's right."), (LEAD, NO_TOOL)]


def test_a_second_yes_after_the_read_back_was_redeemed_commits_nothing_more(tmp_path):
    provider = Judged([], [verdict("committed", "Yes.")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)
        read_back_meal(client, conversation, provider)
        provider.replies.extend([ChatReply(NO_TOOL), ChatReply("Anything else?")])
        say(client, conversation, "Yes, that's right.")

        again = say(client, conversation, "Yes, that's right.")

        # Nothing is pending any more: no second judgement (the script has none left) and no second Action.
        assert "commitment" not in again
        assert again["reply"] == "Anything else?"
        assert actions_in_graph(client) == 1
    assert len(provider.judged) == 2  # the read-back's own, then the first yes: never the second


def test_a_line_that_does_not_answer_the_read_back_is_not_judged_against_it(tmp_path):
    provider = Judged([], [verdict("committed", "Would commit.")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)
        read_back_meal(client, conversation, provider)
        client.app.state.engine.append_exchange(conversation, [TranscriptLine("system", "Something happened.")])
        provider.replies.append(ChatReply(NO_TOOL))

        result = say(client, conversation, "Yes, that's right.")

        assert "commitment" not in result
        assert result["reply"] == NO_TOOL
        assert actions_in_graph(client) == 0
    assert len(provider.judged) == 1  # only the read-back's own judgement
    _, messages, _ = provider.chats[-1]
    assert commitments.READ_BACK_NOTE not in messages[-1].text


def test_a_newer_character_proposal_does_not_displace_the_read_back_a_yes_confirms(tmp_path):
    provider = Judged([meal(200)], [by_read_back, verdict("committed", "Would commit.")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        timeline, conversation = call(client)
        card = {**read_back_meal(client, conversation, provider, amount=500)["proposal"], "conversation_id": conversation}
        provider.replies.append(ChatReply("Anything else?"))

        # The read-back was for $500; the Character's reply to the yes carries a $200 Proposal.
        result = say(client, conversation, "Yes, that's right.")

        # The yes is judged against the $500 read-back it answers, and commits exactly that.
        commitment = result["commitment"]
        assert commitment["verdict"] == "committed"
        assert (commitment["type"], commitment["params"], commitment["actor"]) == (
            "compensate_guest", {**MEAL, "amount": 500}, PARTICIPANT
        )
        assert commitment["result"]["status"] == "accepted"
        assert result["reply"] == "All right, that's settled: you'll give me a meal worth 500."
        # The $200 Proposal neither commits nor is offered: the Character's reply is never said, card and all.
        assert result["proposal"] is None
        assert agreed_in(client, conversation) == [(commitment["result"]["action_id"], "accepted", PARTICIPANT)]
        amounts = client.app.state.engine._store.run(
            lambda tx: [r["a"] for r in tx.execute("MATCH (x:Action) RETURN x.params_json AS a")]
        )
        assert len(amounts) == 1 and "500" in amounts[0] and "200" not in amounts[0]
        # The read-back is redeemed once: its card is used up, and nothing is pending for a second yes.
        assert client.app.state.offers.attached(conversation) is None
        assert confirm_card(client, timeline, card).status_code == 409
        again = say(client, conversation, "Yes, that's right.")
        assert "commitment" not in again
        assert actions_in_graph(client) == 1
    assert len(provider.judged) == 2  # the read-back's own, then the yes: never the second yes
    _, user_text, _ = provider.judged[-1]
    assert commitments.READ_BACK in user_text and "amount: 500" in user_text


def test_a_stale_read_back_is_dropped_not_judged_or_read_back_again(tmp_path):
    provider = Judged([room("room-303")], [verdict("unsure", "No terms said.")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        timeline, conversation = call(client)
        read_back = say(client, conversation, "Something about a room.")
        assert read_back["reply"].startswith("Just so I have it exactly")
        assert client.app.state.offers.attached(conversation) is not None
        # Outside the call, the Lee family are moved into Room 303, so the read-back's room is taken.
        moved = client.post(
            f"/timelines/{timeline}/actions",
            json={"type": "relocate_guest", "params": {"guest": "guest-lee", "room": "room-303"}},
        )
        assert moved.json()["status"] == "accepted"
        provider.replies.append(ChatReply(NO_TOOL))

        result = say(client, conversation, "Hmm, maybe?")

        # Never judged (the script has no verdict left), never read back again, and nothing recorded.
        assert "commitment" not in result
        assert result["reply"] == NO_TOOL and result["proposal"] is None
        assert client.app.state.offers.attached(conversation) is None
        assert agreed_in(client, conversation) == []
    assert len(provider.judged) == 1  # only the read-back's own judgement
    _, messages, _ = provider.chats[-1]
    assert commitments.READ_BACK_NOTE not in messages[-1].text


def test_a_read_back_whose_card_is_confirmed_while_the_judge_is_unsure_is_not_read_back_again(tmp_path):
    provider = Judged([], [verdict("unsure", "Not clearly a yes.")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        timeline, conversation = call(client)
        card = {**read_back_meal(client, conversation, provider)["proposal"], "conversation_id": conversation}
        before = transcript(client, conversation)
        provider.replies.extend([ChatReply(NO_TOOL), ChatReply("Anything else?")])
        confirmed = {}

        def confirm_meanwhile():
            worker = threading.Thread(target=lambda: confirmed.update(response=confirm_card(client, timeline, card)))
            worker.start()
            worker.join(10)

        provider.during_judge = confirm_meanwhile
        result = say_raw(client, conversation, "Hmm, maybe?")

        assert confirmed["response"].json()["status"] == "accepted"
        # The used read-back is not read back again under a fresh id: no card, nothing attached, nothing offered.
        assert result.status_code == 409
        assert result.json()["detail"] == "This offer has already been redeemed."
        assert client.app.state.offers.attached(conversation) is None
        assert client.app.state.offers.offer_ids(conversation) == []
        assert transcript(client, conversation) == before
        # So a later yes has nothing to redeem: the meal is recorded once.
        again = say(client, conversation, "Yes, that's right.")
        assert "commitment" not in again
        assert actions_in_graph(client) == 1


def test_an_offer_gone_stale_while_the_judge_is_unsure_is_not_read_back(tmp_path):
    provider = Judged([room("room-303")], [verdict("unsure", "No terms said.")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        timeline, conversation = call(client)
        moved = {}

        def move_the_lees_meanwhile():
            # Outside the call, the Lee family are moved into Room 303 while the judge runs.
            moved["response"] = client.post(
                f"/timelines/{timeline}/actions",
                json={"type": "relocate_guest", "params": {"guest": "guest-lee", "room": "room-303"}},
            )

        provider.during_judge = move_the_lees_meanwhile
        result = say(client, conversation, "Something about a room.")

        assert moved["response"].json()["status"] == "accepted"
        # Room 303 is not read back or offered: the Character's own reply stands, offering no card.
        assert result["commitment"]["verdict"] == "unsure" and result["commitment"]["result"] is None
        assert result["reply"] == TENTATIVE and result["proposal"] is None
        assert client.app.state.offers.attached(conversation) is None
        assert client.app.state.offers.offer_ids(conversation) == []
        assert transcript(client, conversation)[-2:] == [(PARTICIPANT, "Something about a room."), (LEAD, TENTATIVE)]
        assert agreed_in(client, conversation) == []


def test_a_pending_read_back_used_by_its_card_meanwhile_is_not_redeemed_again_by_a_yes(tmp_path):
    provider = Judged([], [verdict("committed", "Yes to the read-back.")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        timeline, conversation = call(client)
        card = {**read_back_meal(client, conversation, provider)["proposal"], "conversation_id": conversation}
        before = transcript(client, conversation)
        provider.replies.append(ChatReply(NO_TOOL))
        confirmed = {}

        def confirm_meanwhile():
            worker = threading.Thread(target=lambda: confirmed.update(response=confirm_card(client, timeline, card)))
            worker.start()
            worker.join(10)

        provider.during_judge = confirm_meanwhile
        result = say_raw(client, conversation, "Yes.")

        assert confirmed["response"].json()["status"] == "accepted"
        assert actions_in_graph(client) == 1
        assert result.status_code == 409
        assert result.json()["detail"] == "This offer has already been redeemed."
        assert transcript(client, conversation) == before



def test_a_hung_up_call_drops_the_read_back_so_a_new_one_is_not_answered_by_it(tmp_path):
    provider = Judged([meal()], [by_read_back])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)
        read_back_meal(client, conversation, provider)
        client.post(f"/conversations/{conversation}/close")

        assert client.app.state.offers.attached(conversation) is None
        assert say_raw(client, conversation, "Yes, that's right.").status_code == 409
        assert actions_in_graph(client) == 0


def confirm_card(client, timeline, card):
    return client.post(f"/timelines/{timeline}/actions", json={
        "type": card["type"], "params": card["params"], "actor": card["actor"],
        "conversation_id": card.get("conversation_id"), "offer_id": card["offer_id"],
    })


@pytest.mark.parametrize("card_finished", [False, True])
@pytest.mark.parametrize("read_back", [False, True])
def test_spoken_reply_cannot_replace_the_card_being_confirmed(tmp_path, monkeypatch, card_finished, read_back):
    verdicts = ["unsure", "unsure"] if read_back else ["not_committed", "committed"]
    provider = Judged([meal(), meal()], [verdict(answer) for answer in verdicts])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        timeline, conversation = call(client)
        card = {**say(client, conversation, "What about dinner?")["proposal"], "conversation_id": conversation}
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


def test_the_card_conflicts_while_an_unsure_exchange_saves_its_read_back(tmp_path, monkeypatch):
    provider = Judged([], [verdict("unsure")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        timeline, conversation = call(client)
        card = {**read_back_meal(client, conversation, provider)["proposal"], "conversation_id": conversation}
        engine = client.app.state.engine
        append = engine.append_then
        judging = threading.Event()
        resume_judge = threading.Event()
        saving = threading.Event()
        resume = threading.Event()

        def pause_judge():
            judging.set()
            assert resume_judge.wait(10)

        def pause_append(*args, **kwargs):
            saving.set()
            assert resume.wait(10)
            return append(*args, **kwargs)

        provider.during_judge = pause_judge
        monkeypatch.setattr(engine, "append_then", pause_append)
        with ThreadPoolExecutor(max_workers=1) as workers:
            spoken = workers.submit(say_raw, client, conversation, "Hmm, maybe?")
            try:
                assert judging.wait(10)
                resume_judge.set()
                assert saving.wait(10)
                clicked = confirm_card(client, timeline, card)
            finally:
                resume_judge.set()
                resume.set()
            response = spoken.result(timeout=10)

        assert clicked.status_code == 409, clicked.text
        assert clicked.json()["detail"] == "This offer is being redeemed."
        assert response.status_code == 200, response.text
        assert response.json()["proposal"]["offer_id"] != card["offer_id"]
        assert transcript(client, conversation)[-2:] == [(PARTICIPANT, "Hmm, maybe?"), (LEAD, CLARIFY_MEAL)]
        assert confirm_card(client, timeline, card).status_code == 422
        assert actions_in_graph(client) == 0


@pytest.mark.parametrize("first,second", [("card", "spoken"), ("card", "card"), ("spoken", "spoken")])
@pytest.mark.parametrize("failure", [None, "refused", "exception"])
def test_concurrent_redemptions_of_the_same_read_back(tmp_path, monkeypatch, first, second, failure):
    provider = Judged([], [verdict("committed")] * 3)
    app = create_app(tmp_path / "c.rl", provider=provider)
    with TestClient(app, raise_server_exceptions=False) as client:
        timeline, conversation = call(client)
        card = {**read_back_meal(client, conversation, provider)["proposal"], "conversation_id": conversation}
        before = transcript(client, conversation)
        engine = app.state.engine
        submit = engine.submit
        started = threading.Event()
        proceed = threading.Event()

        def held_submit(*args, **kwargs):
            started.set()
            assert proceed.wait(10)
            if failure == "refused":
                raise ConversationChanged("submission refused before recording")
            if failure == "exception":
                raise RuntimeError("submission failed before recording")
            return submit(*args, **kwargs)

        def redeem(method):
            if method == "card":
                return confirm_card(client, timeline, card)
            return say_raw(client, conversation, "Yes, that's right.")

        monkeypatch.setattr(engine, "submit", held_submit)
        with ThreadPoolExecutor(max_workers=2) as workers:
            winning = workers.submit(redeem, first)
            try:
                assert started.wait(10)
                losing = workers.submit(redeem, second).result(timeout=10)
                during = transcript(client, conversation)
            finally:
                proceed.set()
            winner = winning.result(timeout=10)

        assert losing.status_code == 409, losing.text
        assert losing.json()["detail"] == "This offer is being redeemed."
        assert during == before
        if failure is not None:
            expected = 500 if failure == "exception" else (422 if first == "card" else 409)
            assert winner.status_code == expected, winner.text
            assert transcript(client, conversation) == before
            assert actions_in_graph(client) == 0
            monkeypatch.setattr(engine, "submit", submit)
            winner = redeem(first)
        assert winner.status_code == 200, winner.text
        result = winner.json() if first == "card" else winner.json()["commitment"]["result"]
        assert result["status"] == "accepted"
        assert actions_in_graph(client) == 1
        assert agreed_in(client, conversation) == [(result["action_id"], "accepted", PARTICIPANT)]
        lines = [(PARTICIPANT, "Yes, that's right."), (LEAD, DONE_MEAL)] if first == "spoken" else []
        assert transcript(client, conversation) == before + lines
        late = confirm_card(client, timeline, card)
        assert late.status_code == 409, late.text
        assert late.json()["detail"] == "This offer has already been redeemed."


def test_implicit_say_reads_the_scenario_and_offer_snapshot_in_one_writer_job(tmp_path, monkeypatch):
    provider = Judged([meal()], [verdict("unsure"), verdict("committed")])
    app = create_app(tmp_path / "c.rl", provider=provider)
    with TestClient(app) as client:
        _, conversation = call(client)
        assert say(client, conversation, MEAL_LINE)["proposal"]
        store = app.state.store
        offers = app.state.offers
        order = []
        run = store.run
        attached = offers.attached

        def count_job(work):
            order.append("writer job")
            return run(work)

        def note_offer_read(*args, **kwargs):
            order.append("offer check")
            return attached(*args, **kwargs)

        monkeypatch.setattr(store, "run", count_job)
        monkeypatch.setattr(offers, "attached", note_offer_read)
        response = say(client, conversation, "Yes.")
        assert response["commitment"]["result"]["status"] == "accepted"
        assert order[:3] == ["offer check", "writer job", "offer check"]


def test_a_failure_after_recording_does_not_make_an_offer_retryable(tmp_path, monkeypatch):
    provider = Judged()
    app = create_app(tmp_path / "c.rl", provider=provider)
    with TestClient(app, raise_server_exceptions=False) as client:
        timeline, conversation = call(client)
        card = {**read_back_meal(client, conversation, provider)["proposal"], "conversation_id": conversation}
        before = transcript(client, conversation)
        engine = app.state.engine
        started = threading.Event()
        proceed = threading.Event()

        def fail_on_writer(tx):
            started.set()
            assert proceed.wait(10)
            raise RuntimeError("call update failed after recording")

        monkeypatch.setattr(engine, "_update_calls", lambda _: engine._store.run(fail_on_writer))
        with ThreadPoolExecutor(max_workers=2) as workers:
            winning = workers.submit(confirm_card, client, timeline, card)
            try:
                assert started.wait(10)
                losing = workers.submit(say_raw, client, conversation, "Yes.").result(timeout=5)
            finally:
                proceed.set()
            assert winning.result(timeout=10).status_code == 500

        assert losing.status_code == 409, losing.text
        assert losing.json()["detail"] == "This offer is being redeemed."
        assert transcript(client, conversation) == before
        assert actions_in_graph(client) == 1
        retry = confirm_card(client, timeline, card)
        assert retry.status_code == 409, retry.text
        assert retry.json()["detail"] == "This offer has already been redeemed."
        assert actions_in_graph(client) == 1


@pytest.mark.parametrize("answer", ["committed", "not_committed"])
def test_a_card_confirmed_while_a_spoken_yes_is_judged_is_redeemed_once(tmp_path, answer):
    provider = Judged([meal()], [verdict(answer)])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        timeline, conversation = call(client)
        card = {**read_back_meal(client, conversation, provider)["proposal"], "conversation_id": conversation}
        before = transcript(client, conversation)
        confirmed = {}

        def confirm_meanwhile():
            # The judge is paused here: the card is confirmed on another thread, as a click would be.
            worker = threading.Thread(target=lambda: confirmed.update(response=confirm_card(client, timeline, card)))
            worker.start()
            worker.join(10)

        provider.during_judge = confirm_meanwhile
        result = say_raw(client, conversation, "Yes.")

        assert confirmed["response"].json()["status"] == "accepted"
        # The spoken yes rode on the same read-back, which is used up: it records nothing more.
        assert actions_in_graph(client) == 1
        assert result.status_code == 409
        assert result.json()["detail"] == "This offer has already been redeemed."
        assert transcript(client, conversation) == before


def test_a_spoken_yes_redeems_the_read_backs_own_offer_so_its_card_is_used_up(tmp_path):
    provider = Judged([meal()], [verdict("committed", "Yes to the read-back.")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        timeline, conversation = call(client)
        card = {**read_back_meal(client, conversation, provider)["proposal"], "conversation_id": conversation}

        result = say(client, conversation, "Yes.")
        late = confirm_card(client, timeline, card)

        assert result["commitment"]["result"]["status"] == "accepted"
        assert late.status_code == 409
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
def test_a_failed_or_malformed_judgement_is_unjudged_and_the_reply_stands(tmp_path, bad):
    provider = Judged([meal()], [bad])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)

        result = say(client, conversation, "A meal is on us for you, $200.")

        assert result["reply"] == TENTATIVE
        commitment = result["commitment"]
        assert commitment["verdict"] == "unjudged"
        assert (commitment["result"], commitment["sentence"]) == (None, None)
        # The card stands, so the client can fall back to a confirmation.
        assert result["proposal"]["offer_id"]
        assert actions_in_graph(client) == 0
        assert transcript(client, conversation) == [(PARTICIPANT, "A meal is on us for you, $200."),
                                                    (LEAD, TENTATIVE)]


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
        assert result["proposal"]["offer_id"]
    # Nothing is pending: the Character's next prompt has no read-back note.
    _, messages, _ = provider.chats[1]
    assert "[System note]" not in messages[-1].text


@pytest.mark.parametrize("answer", ["No, don't give them dinner.", "Yes, but make it 100."])
def test_after_not_committed_a_refusal_or_change_never_commits(tmp_path, answer):
    """aa8.13 regression: its plain question after not committed was attached like a read-back, so a mocked judge's
    committed went through. Nothing is pending after not committed now, and the line is refused."""
    provider = Judged(
        [meal(reply="What would you like?"), meal()],
        [verdict("not_committed", "A question."), by_read_back],
    )
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)
        say(client, conversation, "What about dinner?")
        assert client.app.state.offers.attached(conversation) is None

        result = say(client, conversation, answer)

        assert result["commitment"]["verdict"] == "unsure"
        assert actions_in_graph(client) == 0
    _, user_text, _ = provider.judged[-1]
    assert commitments.NO_READ_BACK in user_text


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


def test_a_rate_limited_judge_leaves_the_reply_standing(tmp_path):
    limits = UsageLimits(LimitSettings(rate_per_minute=1))
    provider = Judged([meal()], [verdict("committed", "x")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider, limits=limits)) as client:
        _, conversation = call(client)

        result = say(client, conversation, "Dinner is on us.")

        assert result["commitment"]["verdict"] == "unjudged"
        assert result["reply"] == TENTATIVE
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


def test_an_older_unsure_judgement_finishing_late_leaves_the_newer_read_back_alone(tmp_path):
    provider = Judged([meal(500), meal(200)], [verdict("unsure", "Older."), verdict("unsure", "Newer.")])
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

        assert newer["reply"] == CLARIFY_MEAL
        # The older exchange is never saved: it was overtaken.
        assert older.status_code == 409
        assert transcript(client, conversation) == [(PARTICIPANT, "Dinner, $200."), (LEAD, CLARIFY_MEAL)]
        pending = offers.attached(conversation)
        assert pending is not None and pending.offer.params["amount"] == 200


def test_hanging_up_drops_the_pending_read_back(tmp_path):
    provider = Judged([meal()], [verdict("unsure", "No terms.")])
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)
        say(client, conversation, "Maybe dinner.")
        assert client.app.state.offers.attached(conversation) is not None

        client.post(f"/conversations/{conversation}/close")

        assert client.app.state.offers.attached(conversation) is None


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
    assert "never" in implicit_system and "settled" in implicit_system


def test_the_judge_and_its_lines_are_domain_free():
    text = " ".join(
        [commitments.JUDGE_PROMPT, commitments.VERDICT_TOOL.description, commitments.READ_BACK,
         commitments.NO_READ_BACK, commitments.READ_BACK_NOTE, commitments.CLARIFY, commitments.DONE,
         commitments.REFUSED]
    ).lower()
    for word in ("hotel", "guest", "room", "wedding", "trainee", *(a.name for a in HOTEL.action_types)):
        assert word not in text


def test_an_unknown_commit_mode_is_refused(tmp_path):
    with TestClient(create_app(tmp_path / "c.rl", provider=Judged())) as client:
        _, conversation = call(client)
        response = client.post(f"/conversations/{conversation}/say", json={"text": "Hi", "commit": "auto"})
        assert response.status_code == 422
