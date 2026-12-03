"""A Scenario-opened call through the HTTP API: the Hotel's wedding party lead rings after Turn 1,
and the Participant answers or declines. A fake provider keeps it off the network."""

import pytest
from fastapi.testclient import TestClient

from consequence.api import create_app
from consequence.llm import ChatReply
from consequence.offers import Offer

LEAD = "guest-vip-lead"
CAST = [
    {"uid": "staff-maintenance", "name": "Maintenance technician"},
    {"uid": "guest-lee", "name": "Lee family"},
    {"uid": "staff-housekeeper", "name": "Housekeeper"},
    {"uid": LEAD, "name": "Wedding party lead"},
]


def quiet(client, timeline):
    """Decline the calls that ring at Turn 0 (the technician, then the Lee family), so the line is free for the lead."""
    while (call := client.get(f"/timelines/{timeline}/conversation").json()) and call["status"] == "ringing":
        assert client.post(f"/conversations/{call['id']}/decline").status_code == 200
    return timeline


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
    timeline = quiet(client, client.post("/runs", json={"seed": 1}).json()["timeline_id"])
    assert client.get(f"/timelines/{timeline}/conversation").json() is None
    turn = client.post(
        f"/timelines/{timeline}/actions", json={"type": "relocate_guest", "params": {"guest": "guest-lee", "room": "room-303"}}
    )
    assert turn.json()["status"] == "accepted"
    return timeline, client.get(f"/timelines/{timeline}/conversation").json()


def test_the_lead_rings_after_turn_1_and_the_call_is_answered(client):
    timeline, ringing = rung(client)
    assert ringing == {
        # The technician's and the Lees' Turn-0 calls, declined, came first.
        "id": f"{timeline}-conv-3",
        "timeline_id": timeline,
        "character": LEAD,
        "opened_by": "scenario",
        "opening_reason": "The wedding party's reserved rooms are out of service: "
        "Room 202 (Reservation 202), Room 203 (Reservation 203), Room 204 (Reservation 204)",
        "status": "ringing",
        "outcome": None,
        "close_reason": None,
        "recap": None,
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
    recap = (
        "Nothing was agreed.\nStill open:\n"
        "- Reservation 202 is still booked into Room 202 (flooded and out of service).\n"
        "- Reservation 203 is still booked into Room 203 (flooded and out of service).\n"
        "- Reservation 204 is still booked into Room 204 (flooded and out of service)."
    )
    expected = {**ringing, "status": "closed", "outcome": "declined", "close_reason": "declined", "recap": recap}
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


def test_closing_a_call_returns_its_recap_and_get_keeps_it(client):
    timeline, ringing = rung(client)
    url = f"/conversations/{ringing['id']}"
    client.post(f"{url}/answer")
    assert client.get(url).json()["recap"] is None
    # Offered as a Proposal in the call, as the Character service (or a script) would.
    [offer_id] = client.app.state.offers.publish(
        ringing["id"], timeline, [Offer("accept_room_change", {"reservation": "res-202", "room": "room-501"}, LEAD)], 0
    )
    agreed = client.post(
        f"/timelines/{timeline}/actions",
        json={
            "type": "accept_room_change",
            "params": {"reservation": "res-202", "room": "room-501"},
            "actor": LEAD,
            "conversation_id": ringing["id"],
            "offer_id": offer_id,
        },
    )
    assert agreed.json()["status"] == "accepted"

    closed = client.post(f"{url}/close")

    assert closed.status_code == 200
    recap = (
        "Agreed:\n- Reservation 202 moved to Suite 501.\nStill open:\n"
        "- Reservation 203 is still booked into Room 203 (flooded and out of service).\n"
        "- Reservation 204 is still booked into Room 204 (flooded and out of service)."
    )
    assert closed.json()["recap"] == recap
    assert client.get(url).json()["recap"] == recap


def test_reachable_and_waiting_lists_follow_the_call(client):
    timeline = quiet(client, client.post("/runs", json={"seed": 1}).json()["timeline_id"])
    # No call is going: anyone in the cast can be called, and nobody waits.
    assert client.get(f"/timelines/{timeline}/reachable").json() == CAST
    assert client.get(f"/timelines/{timeline}/waiting").json() == []

    _, ringing = rung_from(client, timeline)

    # The lead's call rings: no one else can be called now, and nobody else waits.
    assert ringing["status"] == "ringing"
    assert client.get(f"/timelines/{timeline}/reachable").json() == []
    assert client.get(f"/timelines/{timeline}/waiting").json() == []

    client.post(f"/conversations/{ringing['id']}/decline")

    assert client.get(f"/timelines/{timeline}/conversation").json() is None
    assert client.get(f"/timelines/{timeline}/reachable").json() == CAST
    assert client.get(f"/timelines/{timeline}/waiting").json() == []


def test_reachable_and_waiting_lists_of_an_unknown_timeline_are_404(client):
    assert client.get("/timelines/nope/reachable").status_code == 404
    assert client.get("/timelines/nope/waiting").status_code == 404


def rung_from(client, timeline):
    turn = client.post(
        f"/timelines/{timeline}/actions", json={"type": "relocate_guest", "params": {"guest": "guest-lee", "room": "room-303"}}
    )
    assert turn.json()["status"] == "accepted"
    return timeline, client.get(f"/timelines/{timeline}/conversation").json()
