"""A Proposal the engine would refuse never reaches the Participant, through the HTTP API with fake providers.

When a Character's tool call would fail validation (a room that doesn't exist, a flooded room), the engine finds out
before anything is offered or read back: no card, no read-back, no commitment judge, no Rejected Action. The Character
is told why and its next line explains that it can't be done.
"""

import pytest
from fastapi.testclient import TestClient

from consequence import commitments
from consequence.api import create_app
from consequence.llm import ChatReply, ToolCall

LEAD = "guest-vip-lead"
NO_SUCH_ROOM = {"reservation": "res-202", "room": "room-205"}
FLOODED_ROOM = {"reservation": "res-202", "room": "room-201"}
OK_ROOM = {"reservation": "res-202", "room": "room-303"}


class Provider:
    """The Character's replies from a script, recording every request; any judge call is an error."""

    available = True

    def __init__(self, *replies):
        self.replies = list(replies)
        self.chats = []

    def converse(self, system, messages, tools):
        self.chats.append((system, list(messages), list(tools)))
        return self.replies.pop(0) if self.replies else ChatReply("Okay.")

    def complete(self, system, user_text, tools):
        raise AssertionError("an Action the engine would refuse must not reach the commitment judge")


def offering(params, reply="Room it is!"):
    return ChatReply(reply, ToolCall("accept_room_change", {**params, "paraphrase": "A room change."}))


def call(client):
    timeline = client.post("/runs", json={"seed": 1}).json()["timeline_id"]
    while (ringing := client.get(f"/timelines/{timeline}/conversation").json()) is not None:
        assert client.post(f"/conversations/{ringing['id']}/decline").status_code == 200
    conversation = client.post(f"/timelines/{timeline}/conversations", json={"character": LEAD}).json()
    return timeline, conversation["id"]


def say(client, conversation, text, commit):
    response = client.post(f"/conversations/{conversation}/say", json={"text": text, "commit": commit})
    assert response.status_code == 200, response.text
    return response.json()


def history(client, timeline):
    return client.get(f"/timelines/{timeline}/history").json()


@pytest.mark.parametrize("params,why", [(NO_SUCH_ROOM, "there is no room room-205"), (FLOODED_ROOM, "is flooded")])
def test_an_implicit_proposal_the_engine_would_refuse_is_never_judged_read_back_or_recorded(tmp_path, params, why):
    provider = Provider(offering(params), ChatReply("I'm afraid that room isn't available, sorry."))
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        timeline, conversation = call(client)

        result = say(client, conversation, "Move us to that room, please.", "implicit")

        assert result["reply"] == "I'm afraid that room isn't available, sorry."
        assert result["proposal"] is None and result.get("commitment") is None
        assert client.app.state.offers.offer_ids(conversation) == []
        # The Character was told the engine's reason, in a second request with no tools.
        [_, (_, messages, tools)] = provider.chats
        assert tools == [] and why in messages[-1].text
        assert history(client, timeline)["turns"] == [] and history(client, timeline)["rejected_after"] == []
        lines = client.get(f"/conversations/{conversation}").json()["transcript"]
        assert [(x["speaker"], x["text"]) for x in lines] == [
            ("participant", "Move us to that room, please."), (LEAD, "I'm afraid that room isn't available, sorry."),
        ]


def test_a_confirm_mode_proposal_the_engine_would_refuse_gets_no_card(tmp_path):
    provider = Provider(offering(NO_SUCH_ROOM), ChatReply("There's no room 205, I'm afraid."))
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        timeline, conversation = call(client)

        result = say(client, conversation, "Room 205 would be lovely.", "confirm")

        assert result["proposal"] is None and result["reply"] == "There's no room 205, I'm afraid."
        assert history(client, timeline)["rejected_after"] == []


def test_a_proposal_the_engine_would_accept_is_offered_and_read_back_as_before(tmp_path):
    provider = Provider(offering(OK_ROOM, "Let me see."))
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)

        result = say(client, conversation, "Maybe room 303?", "confirm")

        assert len(provider.chats) == 1
        assert result["proposal"]["params"] == OK_ROOM and result["reply"] == "Let me see."
