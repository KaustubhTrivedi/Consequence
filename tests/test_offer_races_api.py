"""Races between offer publication, confirmation and close, through the HTTP API (Consequence-vxa.18).

An exchange (live `say` or scripted `next`) commits its Transcript lines, then publishes its offer. These
tests hold one request at a chosen point (before publication, after redemption takes its offer, after a close
commits, between a refusal and its record), run other requests meanwhile, then let it finish. An earlier
Proposal must never be confirmable once a newer line has committed or the call has closed, a stale
publication must never overwrite a newer one or bring a card back after the call ended, and a refusal's late
note must never make a newer offer stale.
"""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from consequence import actors
from consequence.api import create_app
from consequence.llm import ChatReply, ToolCall
from consequence.offers import Offer
from consequence.scenarios.hotel_script import LEAD_SCRIPT
from idling import IDLE_ACTIONS

LEAD = "guest-vip-lead"
WAIT = 10
FIRST, SECOND = LEAD_SCRIPT
# The script's agreement, and two others a live Character might offer.
SCRIPTED = Offer("accept_room_change", {"reservation": "res-202", "room": "room-501"}, LEAD)
LIVE = Offer("accept_room_change", {"reservation": "res-202", "room": "room-303"}, LEAD)
MEAL = Offer("compensate_guest", {"guest": LEAD, "kind": "meal", "amount": 200}, "participant")

def quiet(client, timeline):
    """Decline the calls that ring at Turn 0 (the technician, then the Lee family), so the line is free for the lead."""
    while (call := client.get(f"/timelines/{timeline}/conversation").json()) and call["status"] == "ringing":
        assert client.post(f"/conversations/{call['id']}/decline").status_code == 200
    return timeline


def proposing(text, offer):
    return ChatReply(text, ToolCall(offer.type, {**offer.params, "paraphrase": "Agreed."}))


class Chat:
    """Replies in order, and blocks while `hold` is set, as a slow LLM would."""

    available = True

    def __init__(self, *replies):
        self.replies = list(replies)
        self.hold = threading.Event()
        self.waiting = threading.Event()
        self.release = threading.Event()

    def converse(self, system, messages, tools):
        if self.hold.is_set():
            self.waiting.set()
            assert self.release.wait(WAIT)
        return self.replies.pop(0) if self.replies else ChatReply("Okay.")

    def complete(self, system, user_text, tools):
        raise AssertionError("the Translator is not used in a Conversation")


class Pause:
    """Holds the next call of `target.name` until released; later calls pass straight through."""

    def __init__(self, target, name, monkeypatch=None):
        self.reached = threading.Event()
        self.release = threading.Event()
        self._real = getattr(target, name)
        self._armed = True
        (monkeypatch.setattr if monkeypatch else setattr)(target, name, self)

    def __call__(self, *args, **kwargs):
        if self._armed:
            self._armed = False
            self.reached.set()
            assert self.release.wait(WAIT)
        return self._real(*args, **kwargs)


def between_refusal_and_record(monkeypatch):
    """Holds a refused submit after its Turn has rolled back, at the first step of recording the rejection
    (naming the Character that would have acted). Nothing else calls it on a refused Turn's way."""
    return Pause(actors, "character_entity", monkeypatch)


def before_publishing(client):
    """Holds the next publication, made once its exchange is in the Transcript, before it reaches the writer."""
    return Pause(client.app.state.engine, "while_open")


class Enqueued:
    """Set once the first unit of work submitted after this was made has been queued for the graph writer.

    A request that is blocked behind a held writer job has reached the queue by then, so a test can check
    it hasn't committed without waiting for time to pass."""

    def __init__(self, client):
        self.reached = threading.Event()
        executor = client.app.state.engine._store._executor
        real = executor.submit

        def submit(*args, **kwargs):
            future = real(*args, **kwargs)
            self.reached.set()
            return future

        executor.submit = submit


@pytest.fixture
def background():
    with ThreadPoolExecutor(max_workers=4) as pool:
        yield pool.submit


def answered(client):
    """A Run one Turn in, with the lead's call answered and its Transcript empty."""
    timeline = quiet(client, client.post("/runs", json={"seed": 1}).json()["timeline_id"])
    client.post(
        f"/timelines/{timeline}/actions", json={"type": "relocate_guest", "params": {"guest": "guest-lee", "room": "room-303"}}
    )
    conversation = client.get(f"/timelines/{timeline}/conversation").json()["id"]
    assert client.post(f"/conversations/{conversation}/answer").status_code == 200
    return timeline, conversation


def say(client, conversation, text):
    return client.post(f"/conversations/{conversation}/say", json={"text": text})


def scripted_next(client, conversation):
    return client.post(f"/conversations/{conversation}/scripted/next")


def confirm(client, timeline, conversation, offer, offer_id):
    body = {"type": offer.type, "params": offer.params, "actor": offer.actor, "conversation_id": conversation}
    if offer_id is not None:
        body["offer_id"] = offer_id
    return client.post(f"/timelines/{timeline}/actions", json=body)


def card(response):
    """The offer id of the Proposal card a say or scripted next response carries."""
    assert response.status_code == 200, response.text
    return response.json()["proposal"]["offer_id"]


def current_id(client, conversation):
    [offer_id] = client.app.state.offers.offer_ids(conversation)
    return offer_id


def offered(client, conversation):
    return client.app.state.offers.offered(conversation)


def recorded(client):
    """Every Action in the graph, and every Transcript, so "nothing recorded" is checkable."""
    return client.app.state.engine._store.run(
        lambda tx: (
            tx.execute("MATCH (a:Action) RETURN count(a) AS n")[0]["n"],
            [r["j"] for r in tx.execute("MATCH (c:Conversation) RETURN c.transcript_json AS j ORDER BY c.id")],
        )
    )


def end_the_timeline(client, timeline):
    for action in IDLE_ACTIONS[:5]:
        last = client.post(
            f"/timelines/{timeline}/actions",
            json=action,
        ).json()
    assert last["ended"], last


# Live, then scripted.


def test_a_scripted_exchange_wins_over_a_live_offer_published_late(tmp_path, background, offers_gone_stale):
    # The live line is the script's first, so scripted mode can carry on from it.
    chat = Chat(proposing(FIRST.character, LIVE))
    with TestClient(create_app(tmp_path / "r.rl", provider=chat)) as client:
        timeline, conversation = answered(client)
        pause = before_publishing(client)
        live = background(say, client, conversation, FIRST.participant)
        assert pause.reached.wait(WAIT)

        newer = scripted_next(client, conversation)

        assert newer.status_code == 200, newer.text
        assert newer.json()["proposal"]["params"] == SCRIPTED.params
        scripted_card = card(newer)
        assert offered(client, conversation) == [SCRIPTED]
        pause.release.set()
        late = live.result(WAIT)
        assert late.status_code == 200, late.text
        # Its offer came too late to stand, so it isn't shown as one either.
        assert late.json()["proposal"] is None
        assert offered(client, conversation) == [SCRIPTED]
        before = recorded(client)
        assert confirm(client, timeline, conversation, LIVE, None).status_code == 422
        assert recorded(client) == before
        assert confirm(client, timeline, conversation, SCRIPTED, scripted_card).json()["status"] == "accepted"


def test_an_exchange_a_newer_one_has_overtaken_gets_no_card_even_before_the_newer_one_publishes(tmp_path, background, offers_gone_stale):
    chat = Chat(proposing("Suite 501 works.", SCRIPTED), proposing("Room 303, then.", LIVE))
    with TestClient(create_app(tmp_path / "r.rl", provider=chat)) as client:
        timeline, conversation = answered(client)
        older_pause = before_publishing(client)
        older = background(say, client, conversation, "Suite 501?")
        assert older_pause.reached.wait(WAIT)
        # The newer exchange saves its lines, then waits to publish: both are in the Transcript, none published.
        newer_pause = before_publishing(client)
        newer = background(say, client, conversation, "Room 303 instead?")
        assert newer_pause.reached.wait(WAIT)

        older_pause.release.set()
        late = older.result(WAIT)

        assert late.status_code == 200, late.text
        assert late.json()["proposal"] is None
        assert offered(client, conversation) == []
        newer_pause.release.set()
        new = card(newer.result(WAIT))
        assert offered(client, conversation) == [LIVE]
        assert confirm(client, timeline, conversation, LIVE, new).status_code == 200


def test_an_old_offer_cant_be_confirmed_once_a_newer_live_line_is_in(tmp_path, background):
    chat = Chat(proposing("Suite 501 works.", SCRIPTED), ChatReply("Fine, I'll wait."))
    with TestClient(create_app(tmp_path / "r.rl", provider=chat)) as client:
        timeline, conversation = answered(client)
        old = card(say(client, conversation, "Suite 501?"))
        pause = before_publishing(client)
        newer = background(say, client, conversation, "Actually, hold off on that.")
        assert pause.reached.wait(WAIT)
        before = recorded(client)

        stale = confirm(client, timeline, conversation, SCRIPTED, old)

        assert stale.status_code == 422, stale.text
        assert "newer line" in stale.json()["detail"]
        assert recorded(client) == before
        pause.release.set()
        assert newer.result(WAIT).status_code == 200
        assert offered(client, conversation) == []
        assert confirm(client, timeline, conversation, SCRIPTED, old).status_code == 422
        assert recorded(client) == before


def test_a_live_offer_published_after_hang_up_is_refused(tmp_path, background):
    chat = Chat(proposing("Suite 501 works.", SCRIPTED))
    with TestClient(create_app(tmp_path / "r.rl", provider=chat)) as client:
        timeline, conversation = answered(client)
        pause = before_publishing(client)
        live = background(say, client, conversation, "Suite 501?")
        assert pause.reached.wait(WAIT)

        assert client.post(f"/conversations/{conversation}/close").status_code == 200
        pause.release.set()
        late = live.result(WAIT)

        assert late.status_code == 200, late.text
        assert late.json()["proposal"] is None
        assert offered(client, conversation) == []
        before = recorded(client)
        assert confirm(client, timeline, conversation, SCRIPTED, None).status_code == 409
        assert recorded(client) == before


def test_a_live_offer_published_after_the_timeline_ended_is_refused(tmp_path, background):
    chat = Chat(proposing("Suite 501 works.", SCRIPTED))
    with TestClient(create_app(tmp_path / "r.rl", provider=chat)) as client:
        timeline, conversation = answered(client)
        pause = before_publishing(client)
        live = background(say, client, conversation, "Suite 501?")
        assert pause.reached.wait(WAIT)

        end_the_timeline(client, timeline)
        pause.release.set()

        assert live.result(WAIT).json()["proposal"] is None
        assert offered(client, conversation) == []


# Scripted, then live.


def test_a_live_exchange_wins_over_a_scripted_offer_published_late(tmp_path, background):
    chat = Chat(proposing("Dinner on you? Lovely.", MEAL))
    with TestClient(create_app(tmp_path / "r.rl", provider=chat)) as client:
        timeline, conversation = answered(client)
        assert scripted_next(client, conversation).status_code == 200
        pause = before_publishing(client)
        scripted = background(scripted_next, client, conversation)
        assert pause.reached.wait(WAIT)

        newer = say(client, conversation, "Dinner is on us tonight.")

        meal_card = card(newer)
        assert offered(client, conversation) == [MEAL]
        pause.release.set()
        late = scripted.result(WAIT)
        assert late.status_code == 200, late.text
        assert late.json()["proposal"] is None
        # The reply states an agreement that was never offered, so the client mustn't treat it as agreed.
        assert late.json()["agreement_not_offered"] is True
        assert offered(client, conversation) == [MEAL]
        before = recorded(client)
        assert confirm(client, timeline, conversation, SCRIPTED, None).status_code == 422
        assert recorded(client) == before
        assert confirm(client, timeline, conversation, MEAL, meal_card).json()["status"] == "accepted"


def test_an_old_offer_cant_be_confirmed_once_a_newer_scripted_line_is_in(tmp_path, background):
    # The live line is the script's first, with a concession offered; the script then plays its second.
    chat = Chat(proposing(FIRST.character, MEAL))
    with TestClient(create_app(tmp_path / "r.rl", provider=chat)) as client:
        timeline, conversation = answered(client)
        old = card(say(client, conversation, FIRST.participant))
        pause = before_publishing(client)
        scripted = background(scripted_next, client, conversation)
        assert pause.reached.wait(WAIT)
        before = recorded(client)

        stale = confirm(client, timeline, conversation, MEAL, old)

        assert stale.status_code == 422, stale.text
        assert recorded(client) == before
        pause.release.set()
        scripted_card = card(scripted.result(WAIT))
        assert offered(client, conversation) == [SCRIPTED]
        assert confirm(client, timeline, conversation, SCRIPTED, scripted_card).json()["status"] == "accepted"


def test_a_scripted_offer_published_after_hang_up_is_refused(tmp_path, background):
    with TestClient(create_app(tmp_path / "r.rl", provider=Chat())) as client:
        timeline, conversation = answered(client)
        assert scripted_next(client, conversation).status_code == 200
        pause = before_publishing(client)
        scripted = background(scripted_next, client, conversation)
        assert pause.reached.wait(WAIT)

        assert client.post(f"/conversations/{conversation}/close").status_code == 200
        pause.release.set()
        late = scripted.result(WAIT)

        assert late.status_code == 200, late.text
        assert late.json()["proposal"] is None
        assert late.json()["agreement_not_offered"] is True
        # The saved affirmative line is still only "offered": it never reads as agreed.
        transcript = client.get(f"/conversations/{conversation}").json()["transcript"]
        assert transcript[3]["agreement"] == "offered"
        assert offered(client, conversation) == []
        before = recorded(client)
        assert confirm(client, timeline, conversation, SCRIPTED, None).status_code == 409
        assert recorded(client) == before


# No lock is held across the LLM call.


def test_hanging_up_never_waits_for_a_slow_reply(tmp_path, background):
    chat = Chat(proposing("Suite 501 works.", SCRIPTED))
    with TestClient(create_app(tmp_path / "r.rl", provider=chat)) as client:
        _, conversation = answered(client)
        chat.hold.set()
        live = background(say, client, conversation, "Suite 501?")
        assert chat.waiting.wait(WAIT)

        assert client.post(f"/conversations/{conversation}/close").status_code == 200
        chat.release.set()

        # The reply was built on an open call, which has closed since: it isn't saved.
        assert live.result(WAIT).status_code == 409
        assert offered(client, conversation) == []


def test_an_offer_can_be_confirmed_while_the_next_reply_is_slow(tmp_path, background):
    chat = Chat(proposing("Suite 501 works.", SCRIPTED), ChatReply("Anything else?"))
    with TestClient(create_app(tmp_path / "r.rl", provider=chat)) as client:
        timeline, conversation = answered(client)
        offer_id = card(say(client, conversation, "Suite 501?"))
        chat.hold.set()
        live = background(say, client, conversation, "Thanks.")
        assert chat.waiting.wait(WAIT)

        assert confirm(client, timeline, conversation, SCRIPTED, offer_id).json()["status"] == "accepted"
        chat.release.set()

        assert live.result(WAIT).status_code == 200


# An offer is confirmed by its own card (offer_id), never by an identical one made later.


def test_an_old_card_cant_confirm_the_same_offer_made_again(tmp_path):
    chat = Chat(proposing("Suite 501 works.", SCRIPTED), proposing("Suite 501, as I said.", SCRIPTED))
    with TestClient(create_app(tmp_path / "r.rl", provider=chat)) as client:
        timeline, conversation = answered(client)
        old = card(say(client, conversation, "Suite 501?"))
        new = card(say(client, conversation, "Suite 501, then?"))
        assert old != new
        before = recorded(client)

        stale = confirm(client, timeline, conversation, SCRIPTED, old)
        missing = confirm(client, timeline, conversation, SCRIPTED, None)

        for refused in (stale, missing):
            assert refused.status_code == 422, refused.text
            assert "offer_id" in refused.json()["detail"]
        assert recorded(client) == before
        assert confirm(client, timeline, conversation, SCRIPTED, new).json()["status"] == "accepted"


def test_an_offer_id_needs_its_conversation(tmp_path):
    with TestClient(create_app(tmp_path / "r.rl", provider=Chat())) as client:
        timeline, _ = answered(client)
        before = recorded(client)

        response = client.post(
            f"/timelines/{timeline}/actions",
            json={"type": "relocate_guest", "params": {"guest": "guest-lee", "room": "room-501"}, "offer_id": "x"},
        )

        assert response.status_code == 422
        assert recorded(client) == before


def test_a_card_held_after_its_offer_was_taken_is_refused_once_a_newer_line_is_in(tmp_path, background):
    # Redemption has taken the old card's offer when it is held. A newer exchange then makes the same offer,
    # which its own card confirms; the old card, let go, is out of date.
    chat = Chat(proposing("Suite 501 works.", SCRIPTED), proposing("Suite 501, as I said.", SCRIPTED))
    with TestClient(create_app(tmp_path / "r.rl", provider=chat)) as client:
        timeline, conversation = answered(client)
        old = card(say(client, conversation, "Suite 501?"))
        taken = Pause(client.app.state.engine, "submit")
        first = background(confirm, client, timeline, conversation, SCRIPTED, old)
        assert taken.reached.wait(WAIT)

        new = card(say(client, conversation, "Suite 501, then?"))
        assert confirm(client, timeline, conversation, SCRIPTED, new).json()["status"] == "accepted"
        after = recorded(client)
        taken.release.set()
        late = first.result(WAIT)

        assert late.status_code == 422, late.text
        assert "newer line" in late.json()["detail"]
        assert recorded(client) == after


# Publication is ordered after every close that has committed, by any route, before its offers are retired.


def test_no_card_is_published_once_a_hang_up_has_committed(tmp_path, background):
    chat = Chat(proposing("Suite 501 works.", SCRIPTED))
    with TestClient(create_app(tmp_path / "r.rl", provider=chat)) as client:
        _, conversation = answered(client)
        publishing = before_publishing(client)
        live = background(say, client, conversation, "Suite 501?")
        assert publishing.reached.wait(WAIT)
        retiring = Pause(client.app.state.offers, "retire")
        closing = background(client.post, f"/conversations/{conversation}/close")
        # The close has committed; the handler has yet to retire the call's offers.
        assert retiring.reached.wait(WAIT)

        publishing.release.set()
        late = live.result(WAIT)

        assert late.status_code == 200, late.text
        assert late.json()["proposal"] is None
        assert offered(client, conversation) == []
        retiring.release.set()
        assert closing.result(WAIT).status_code == 200


def test_no_card_is_published_once_the_character_ending_the_call_has_committed(tmp_path, background):
    goodbye = ChatReply("Goodbye.", ToolCall("end_conversation", {}))
    with TestClient(create_app(tmp_path / "r.rl", provider=Chat(goodbye))) as client:
        _, conversation = answered(client)
        assert scripted_next(client, conversation).status_code == 200
        publishing = before_publishing(client)
        scripted = background(scripted_next, client, conversation)
        assert publishing.reached.wait(WAIT)
        retiring = Pause(client.app.state.offers, "retire")
        ending = background(say, client, conversation, "That's all, thanks.")
        assert retiring.reached.wait(WAIT)

        publishing.release.set()
        late = scripted.result(WAIT)

        assert late.status_code == 200, late.text
        assert late.json()["proposal"] is None
        assert late.json()["agreement_not_offered"] is True
        # The saved affirmative line is still only "offered": it never reads as agreed.
        transcript = client.get(f"/conversations/{conversation}").json()["transcript"]
        assert transcript[3]["agreement"] == "offered"
        assert offered(client, conversation) == []
        retiring.release.set()
        assert ending.result(WAIT).json()["ended"]


def test_no_card_is_published_once_the_timelines_ending_turn_has_committed(tmp_path, background):
    chat = Chat(proposing("Suite 501 works.", SCRIPTED))
    with TestClient(create_app(tmp_path / "r.rl", provider=chat)) as client:
        timeline, conversation = answered(client)
        publishing = before_publishing(client)
        live = background(say, client, conversation, "Suite 501?")
        assert publishing.reached.wait(WAIT)
        retiring = Pause(client.app.state.offers, "retire_timeline")
        ending = background(end_the_timeline, client, timeline)
        assert retiring.reached.wait(WAIT)

        publishing.release.set()

        assert live.result(WAIT).json()["proposal"] is None
        assert offered(client, conversation) == []
        retiring.release.set()
        ending.result(WAIT)


# A refusal is recorded, with its note in the call, before any other write: no exchange or close gets between.


def test_a_late_refusal_note_cant_make_a_newer_offer_stale(tmp_path, background, monkeypatch, offers_gone_stale):
    # Room 303 is the Lees' after Turn 1, so accepting it is refused.
    chat = Chat(proposing("Room 303 it is.", LIVE), proposing("Suite 501, then.", SCRIPTED))
    with TestClient(create_app(tmp_path / "r.rl", provider=chat)) as client:
        timeline, conversation = answered(client)
        doomed = card(say(client, conversation, "Room 303?"))
        recording = between_refusal_and_record(monkeypatch)
        refused = background(confirm, client, timeline, conversation, LIVE, doomed)
        # The Turn has been refused and rolled back; its rejection is not recorded yet.
        assert recording.reached.wait(WAIT)

        queued = Enqueued(client)
        newer = background(say, client, conversation, "Suite 501, then?")
        assert queued.reached.wait(WAIT)

        assert not newer.done(), "an exchange committed between a refusal and its record"
        recording.release.set()
        assert refused.result(WAIT).json()["status"] == "rejected"
        new = card(newer.result(WAIT))
        assert confirm(client, timeline, conversation, SCRIPTED, new).json()["status"] == "accepted"


def test_a_hang_up_waits_for_a_refusal_to_be_recorded_so_the_call_keeps_its_note(tmp_path, background, monkeypatch, offers_gone_stale):
    chat = Chat(proposing("Room 303 it is.", LIVE))
    with TestClient(create_app(tmp_path / "r.rl", provider=chat)) as client:
        timeline, conversation = answered(client)
        doomed = card(say(client, conversation, "Room 303?"))
        recording = between_refusal_and_record(monkeypatch)
        refused = background(confirm, client, timeline, conversation, LIVE, doomed)
        assert recording.reached.wait(WAIT)

        queued = Enqueued(client)
        closing = background(client.post, f"/conversations/{conversation}/close")
        assert queued.reached.wait(WAIT)

        assert not closing.done(), "a close committed between a refusal and its record"
        recording.release.set()
        assert refused.result(WAIT).json()["status"] == "rejected"
        closed = closing.result(WAIT).json()
        assert closed["transcript"][-1]["speaker"] == "system"
        assert "refused" in closed["transcript"][-1]["text"]
