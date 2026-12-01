"""A Scenario-opened call through the HTTP API: the Hotel's wedding party lead rings after Turn 1,
and the Participant answers or declines. A fake provider keeps it off the network."""

import pytest
from fastapi.testclient import TestClient

from consequence.api import create_app
from consequence.llm import ChatReply

LEAD = "guest-vip-lead"


class FakeChat:
    def converse(self, system, messages, tools):
        return ChatReply("We need those rooms.")

    def complete(self, system, user_text, tools):
        raise AssertionError("the Translator is not used in a Conversation")


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "ringing.rl", provider=FakeChat())) as c:
        yield c


def rung(client):
    """Start a Run and take Turn 1; returns (timeline, the ringing call)."""
    timeline = client.post("/runs", json={"seed": 1}).json()["timeline_id"]
    assert client.get(f"/timelines/{timeline}/conversation").json() is None
    turn = client.post(
        f"/timelines/{timeline}/actions", json={"type": "relocate_guest", "params": {"guest": "guest-lee", "room": "room-303"}}
    )
    assert turn.json()["status"] == "accepted"
    return timeline, client.get(f"/timelines/{timeline}/conversation").json()


def test_the_lead_rings_after_turn_1_and_the_call_is_answered(client):
    timeline, ringing = rung(client)
    assert ringing == {
        "id": f"{timeline}-conv-1",
        "timeline_id": timeline,
        "character": LEAD,
        "opened_by": "scenario",
        "opening_reason": "The wedding party's reserved rooms are out of service: "
        "Room 202 (Reservation 202), Room 203 (Reservation 203), Room 204 (Reservation 204)",
        "status": "ringing",
        "outcome": None,
        "close_reason": None,
        "after_turn": 1,
        "transcript": [],
    }
    url = f"/conversations/{ringing['id']}"
    # Nothing can be said before the call is answered, and the Participant can't place another call.
    assert client.post(f"{url}/say", json={"text": "Hello?"}).status_code == 409
    assert client.post(f"/timelines/{timeline}/conversations", json={"character": LEAD}).status_code == 409

    answered = client.post(f"{url}/answer")

    assert answered.status_code == 200
    assert answered.json() == {**ringing, "status": "open", "outcome": "answered"}
    assert client.get(f"/timelines/{timeline}/conversation").json() == answered.json()
    assert client.post(f"{url}/say", json={"text": "Hello, this is the duty manager."}).json()["reply"] == (
        "We need those rooms."
    )
    assert client.post(f"{url}/answer").status_code == 409
    assert client.post(f"{url}/decline").status_code == 409


def test_a_declined_call_is_recorded_and_the_lead_does_not_ring_again(client):
    timeline, ringing = rung(client)
    url = f"/conversations/{ringing['id']}"

    declined = client.post(f"{url}/decline")

    assert declined.status_code == 200
    expected = {**ringing, "status": "closed", "outcome": "declined", "close_reason": "declined"}
    assert declined.json() == expected
    assert client.get(url).json() == expected
    assert client.get(f"/timelines/{timeline}/conversation").json() is None
    assert client.post(f"{url}/answer").status_code == 409

    client.post(f"/timelines/{timeline}/actions", json={"type": "call_contractor", "params": {"urgency": "standard"}})
    assert client.get(f"/timelines/{timeline}/conversation").json() is None


def test_a_call_left_ringing_on_an_ended_timeline_cannot_be_answered_or_declined(client):
    timeline, ringing = rung(client)
    # An ended Timeline that kept a ringing call, as a store from before calls closed inside the ending Turn could.
    client.app.state.engine._store.run(
        lambda tx: tx.execute("MATCH (t:Timeline {id: $t}) SET t.status = 'ended'", {"t": timeline})
    )
    url = f"/conversations/{ringing['id']}"

    for verb in ("answer", "decline"):
        refused = client.post(f"{url}/{verb}")
        assert refused.status_code == 409
        assert "has ended" in refused.json()["detail"]
    assert client.get(url).json()["status"] == "ringing"


def test_answering_or_declining_an_unknown_call_is_404(client):
    assert client.post("/conversations/nope/answer").status_code == 404
    assert client.post("/conversations/nope/decline").status_code == 404
