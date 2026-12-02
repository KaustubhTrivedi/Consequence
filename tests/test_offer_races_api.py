"""Races between offer publication, confirmation and close, through the HTTP API (Consequence-vxa.18).

An exchange (live `say` or scripted `next`) commits its Transcript lines, then publishes its offer. These
tests hold one handler between those two steps, run other requests meanwhile, then let it finish. An earlier
Proposal must never be confirmable once a newer line has committed or the call has closed, and a stale
publication must never overwrite a newer one or bring offers back after the call ended.
"""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from consequence.api import create_app
from consequence.llm import ChatReply, ToolCall
from consequence.offers import Offer
from consequence.scenarios.hotel_script import LEAD_SCRIPT

LEAD = "guest-vip-lead"
WAIT = 10
FIRST, SECOND = LEAD_SCRIPT
# The script's agreement, and two others a live Character might offer.
SCRIPTED = Offer("accept_room_change", {"reservation": "res-202", "room": "room-501"}, LEAD)
LIVE = Offer("accept_room_change", {"reservation": "res-202", "room": "room-303"}, LEAD)
MEAL = Offer("compensate_guest", {"guest": LEAD, "kind": "meal", "amount": 200}, "participant")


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


class PauseBeforePublishing:
    """Holds the next offer publication, made once its exchange is in the Transcript, until released."""

    def __init__(self, offers):
        self.reached = threading.Event()
        self.release = threading.Event()
        self._publish = offers.publish
        self._armed = True
        offers.publish = self

    def __call__(self, *args, **kwargs):
        if self._armed:
            self._armed = False
            self.reached.set()
            assert self.release.wait(WAIT)
        return self._publish(*args, **kwargs)


@pytest.fixture
def background():
    with ThreadPoolExecutor(max_workers=2) as pool:
        yield pool.submit


def answered(client):
    """A Run one Turn in, with the lead's call answered and its Transcript empty."""
    timeline = client.post("/runs", json={"seed": 1}).json()["timeline_id"]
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


def confirm(client, timeline, conversation, offer):
    return client.post(
        f"/timelines/{timeline}/actions",
        json={"type": offer.type, "params": offer.params, "actor": offer.actor, "conversation_id": conversation},
    )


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
    for staff in ("staff-desk", "staff-housekeeper", "staff-manager", "staff-maintenance", "staff-desk"):
        last = client.post(
            f"/timelines/{timeline}/actions",
            json={"type": "assign_staff", "params": {"staff": staff, "task": "prepare_room", "target": "room-303"}},
        ).json()
    assert last["ended"], last


# Live, then scripted.


def test_a_scripted_exchange_wins_over_a_live_offer_published_late(tmp_path, background):
    # The live line is the script's first, so scripted mode can carry on from it.
    chat = Chat(proposing(FIRST.character, LIVE))
    with TestClient(create_app(tmp_path / "r.rl", provider=chat)) as client:
        timeline, conversation = answered(client)
        pause = PauseBeforePublishing(client.app.state.offers)
        live = background(say, client, conversation, FIRST.participant)
        assert pause.reached.wait(WAIT)

        newer = scripted_next(client, conversation)

        assert newer.status_code == 200, newer.text
        assert newer.json()["proposal"]["params"] == SCRIPTED.params
        assert offered(client, conversation) == [SCRIPTED]
        pause.release.set()
        late = live.result(WAIT)
        assert late.status_code == 200, late.text
        # Its offer came too late to stand, so it isn't shown as one either.
        assert late.json()["proposal"] is None
        assert offered(client, conversation) == [SCRIPTED]
        before = recorded(client)
        assert confirm(client, timeline, conversation, LIVE).status_code == 422
        assert recorded(client) == before
        assert confirm(client, timeline, conversation, SCRIPTED).json()["status"] == "accepted"


def test_an_old_offer_cant_be_confirmed_once_a_newer_live_line_is_in(tmp_path, background):
    chat = Chat(proposing("Suite 501 works.", SCRIPTED), ChatReply("Fine, I'll wait."))
    with TestClient(create_app(tmp_path / "r.rl", provider=chat)) as client:
        timeline, conversation = answered(client)
        assert say(client, conversation, "Suite 501?").json()["proposal"] is not None
        pause = PauseBeforePublishing(client.app.state.offers)
        newer = background(say, client, conversation, "Actually, hold off on that.")
        assert pause.reached.wait(WAIT)
        before = recorded(client)

        stale = confirm(client, timeline, conversation, SCRIPTED)

        assert stale.status_code == 422, stale.text
        assert "newer line" in stale.json()["detail"]
        assert recorded(client) == before
        pause.release.set()
        assert newer.result(WAIT).status_code == 200
        assert offered(client, conversation) == []
        assert confirm(client, timeline, conversation, SCRIPTED).status_code == 422
        assert recorded(client) == before


def test_a_live_offer_published_after_hang_up_is_refused(tmp_path, background):
    chat = Chat(proposing("Suite 501 works.", SCRIPTED))
    with TestClient(create_app(tmp_path / "r.rl", provider=chat)) as client:
        timeline, conversation = answered(client)
        pause = PauseBeforePublishing(client.app.state.offers)
        live = background(say, client, conversation, "Suite 501?")
        assert pause.reached.wait(WAIT)

        assert client.post(f"/conversations/{conversation}/close").status_code == 200
        pause.release.set()
        late = live.result(WAIT)

        assert late.status_code == 200, late.text
        assert late.json()["proposal"] is None
        assert offered(client, conversation) == []
        before = recorded(client)
        assert confirm(client, timeline, conversation, SCRIPTED).status_code == 409
        assert recorded(client) == before


def test_a_live_offer_published_after_the_timeline_ended_is_refused(tmp_path, background):
    chat = Chat(proposing("Suite 501 works.", SCRIPTED))
    with TestClient(create_app(tmp_path / "r.rl", provider=chat)) as client:
        timeline, conversation = answered(client)
        pause = PauseBeforePublishing(client.app.state.offers)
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
        pause = PauseBeforePublishing(client.app.state.offers)
        scripted = background(scripted_next, client, conversation)
        assert pause.reached.wait(WAIT)

        newer = say(client, conversation, "Dinner is on us tonight.")

        assert newer.status_code == 200, newer.text
        assert offered(client, conversation) == [MEAL]
        pause.release.set()
        late = scripted.result(WAIT)
        assert late.status_code == 200, late.text
        assert late.json()["proposal"] is None
        assert offered(client, conversation) == [MEAL]
        before = recorded(client)
        assert confirm(client, timeline, conversation, SCRIPTED).status_code == 422
        assert recorded(client) == before
        assert confirm(client, timeline, conversation, MEAL).json()["status"] == "accepted"


def test_an_old_offer_cant_be_confirmed_once_a_newer_scripted_line_is_in(tmp_path, background):
    # The live line is the script's first, with a concession offered; the script then plays its second.
    chat = Chat(proposing(FIRST.character, MEAL))
    with TestClient(create_app(tmp_path / "r.rl", provider=chat)) as client:
        timeline, conversation = answered(client)
        assert say(client, conversation, FIRST.participant).json()["proposal"] is not None
        pause = PauseBeforePublishing(client.app.state.offers)
        scripted = background(scripted_next, client, conversation)
        assert pause.reached.wait(WAIT)
        before = recorded(client)

        stale = confirm(client, timeline, conversation, MEAL)

        assert stale.status_code == 422, stale.text
        assert recorded(client) == before
        pause.release.set()
        assert scripted.result(WAIT).status_code == 200
        assert offered(client, conversation) == [SCRIPTED]
        assert confirm(client, timeline, conversation, SCRIPTED).json()["status"] == "accepted"


def test_a_scripted_offer_published_after_hang_up_is_refused(tmp_path, background):
    with TestClient(create_app(tmp_path / "r.rl", provider=Chat())) as client:
        timeline, conversation = answered(client)
        assert scripted_next(client, conversation).status_code == 200
        pause = PauseBeforePublishing(client.app.state.offers)
        scripted = background(scripted_next, client, conversation)
        assert pause.reached.wait(WAIT)

        assert client.post(f"/conversations/{conversation}/close").status_code == 200
        pause.release.set()
        late = scripted.result(WAIT)

        assert late.status_code == 200, late.text
        assert late.json()["proposal"] is None
        assert offered(client, conversation) == []
        before = recorded(client)
        assert confirm(client, timeline, conversation, SCRIPTED).status_code == 409
        assert recorded(client) == before


# No lock is held across the LLM call.


def test_hanging_up_never_waits_for_a_slow_reply(tmp_path, background):
    chat = Chat(proposing("Suite 501 works.", SCRIPTED))
    with TestClient(create_app(tmp_path / "r.rl", provider=chat)) as client:
        timeline, conversation = answered(client)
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
        say(client, conversation, "Suite 501?")
        chat.hold.set()
        live = background(say, client, conversation, "Thanks.")
        assert chat.waiting.wait(WAIT)

        assert confirm(client, timeline, conversation, SCRIPTED).json()["status"] == "accepted"
        chat.release.set()

        assert live.result(WAIT).status_code == 200
