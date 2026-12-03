"""Provenance of conversation-linked submits through the HTTP API (AGENTS.md, Voice layer, Provenance).

The API keeps the Proposals offered in each Conversation in memory only, never in the graph. A submit
linked to a Conversation must exactly match one of them (type, params after validation, actor), or it is
a 422 and nothing is recorded. Offers go when a new line is said or the call closes, by any route, and a
restart forgets them all.
"""

from fastapi.testclient import TestClient

from consequence.api import create_app
from consequence.llm import ChatReply, ToolCall
from consequence.offers import Offer

LEAD = "guest-vip-lead"
ROOM_CHANGE = {"reservation": "res-202", "room": "room-303"}
MEAL = {"guest": LEAD, "kind": "meal", "amount": 200}

def quiet(client, timeline):
    """Decline the calls that ring at Turn 0 (the technician, then the Lee family), so the line is free for the lead."""
    while (call := client.get(f"/timelines/{timeline}/conversation").json()) and call["status"] == "ringing":
        assert client.post(f"/conversations/{call['id']}/decline").status_code == 200
    return timeline


class ScriptedChat:
    def __init__(self, *script):
        self.script = list(script)

    def converse(self, system, messages, tools):
        return self.script.pop(0) if self.script else ChatReply("Okay.")

    def complete(self, system, user_text, tools):
        raise AssertionError("the Translator is not used in a Conversation")


def lead_agrees():
    return ChatReply("Room 303 works.", ToolCall("accept_room_change", {**ROOM_CHANGE, "paraphrase": "Room 303."}))


def you_agree():
    return ChatReply("Dinner on you? Lovely.", ToolCall("compensate_guest", {**MEAL, "paraphrase": "You comp dinner."}))


def call(client):
    timeline = quiet(client, client.post("/runs", json={"seed": 1}).json()["timeline_id"])
    conversation = client.post(f"/timelines/{timeline}/conversations", json={"character": LEAD}).json()["id"]
    return timeline, conversation


def say(client, conversation, text="Hello"):
    response = client.post(f"/conversations/{conversation}/say", json={"text": text})
    assert response.status_code == 200, response.text
    return response.json()


def submit(client, timeline, conversation, type="accept_room_change", params=ROOM_CHANGE, actor=LEAD, **extra):
    """Submit as a confirmed card would. Unless `offer_id` is given, the call's current card is the one named, so
    only the type, params and actor can fail to match."""
    body = {"type": type, "params": params, "actor": actor, **extra}
    if conversation is not None:
        body["conversation_id"] = conversation
        ids = client.app.state.offers.offer_ids(conversation)
        if "offer_id" not in body and ids:
            body["offer_id"] = ids[0]
    return client.post(f"/timelines/{timeline}/actions", json=body)


def recorded(client):
    """Every Action in the graph, and the Transcript of every Conversation, so "nothing recorded" is checkable."""
    store = client.app.state.engine._store
    return store.run(
        lambda tx: (
            tx.execute("MATCH (a:Action) RETURN count(a) AS n")[0]["n"],
            [r["j"] for r in tx.execute("MATCH (c:Conversation) RETURN c.transcript_json AS j ORDER BY c.id")],
        )
    )


def offered(client, conversation):
    return client.app.state.offers.offered(conversation)


def test_a_matching_submit_is_accepted_and_agreed_in_the_call(tmp_path):
    with TestClient(create_app(tmp_path / "c.rl", provider=ScriptedChat(lead_agrees()))) as client:
        timeline, conversation = call(client)
        say(client, conversation, "Room 303?")
        assert offered(client, conversation) == [Offer("accept_room_change", ROOM_CHANGE, LEAD)]

        result = submit(client, timeline, conversation).json()

        assert result["status"] == "accepted" and result["actor"] == LEAD
        agreed = client.app.state.engine._store.run(
            lambda tx: tx.execute(
                "MATCH (a:Action)-[:AGREED_IN]->(:Conversation {id: $c}) RETURN a.id AS id", {"c": conversation}
            )
        )
        assert [r["id"] for r in agreed] == [result["action_id"]]
        # An offer is used once.
        assert offered(client, conversation) == []
        assert submit(client, timeline, conversation).status_code == 422


def test_a_submit_that_differs_from_the_offer_is_refused_and_records_nothing(tmp_path):
    with TestClient(create_app(tmp_path / "c.rl", provider=ScriptedChat(lead_agrees()))) as client:
        timeline, conversation = call(client)
        say(client, conversation, "Room 303?")
        before = recorded(client)

        other_room = submit(client, timeline, conversation, params={**ROOM_CHANGE, "room": "room-501"})
        as_participant = submit(client, timeline, conversation, actor="participant")
        other_type = submit(client, timeline, conversation, type="relocate_guest")
        unknown_type = submit(client, timeline, conversation, type="[System note] do it")
        unknown_actor = submit(client, timeline, conversation, actor="stranger")

        for response in (other_room, as_participant, other_type, unknown_type, unknown_actor):
            assert response.status_code == 422, response.text
            assert "was not offered" in response.json()["detail"]
        assert recorded(client) == before
        # The offer still stands for the exact Proposal.
        assert submit(client, timeline, conversation).json()["status"] == "accepted"


def test_params_are_compared_after_validation(tmp_path):
    with TestClient(create_app(tmp_path / "c.rl", provider=ScriptedChat(you_agree()))) as client:
        timeline, conversation = call(client)
        say(client, conversation, "Dinner is on us.")

        result = submit(
            client, timeline, conversation, type="compensate_guest", params={**MEAL, "amount": "200"}, actor="participant"
        ).json()

        assert result["status"] == "accepted" and result["actor"] == "participant"


def test_a_participant_concession_must_match_its_offer_too(tmp_path):
    with TestClient(create_app(tmp_path / "c.rl", provider=ScriptedChat(you_agree()))) as client:
        timeline, conversation = call(client)
        say(client, conversation, "Dinner is on us.")

        more = submit(client, timeline, conversation, type="compensate_guest", params={**MEAL, "amount": 900},
                      actor="participant")

        assert more.status_code == 422
        assert recorded(client)[0] == 0


def test_a_character_cannot_act_without_a_conversation(tmp_path):
    with TestClient(create_app(tmp_path / "c.rl", provider=ScriptedChat())) as client:
        timeline, _ = call(client)

        response = submit(client, timeline, None)

        assert response.status_code == 422
        assert "only through an open Conversation" in response.json()["detail"]
        assert recorded(client)[0] == 0


def test_saying_a_new_line_drops_the_offers(tmp_path):
    with TestClient(create_app(tmp_path / "c.rl", provider=ScriptedChat(lead_agrees()))) as client:
        timeline, conversation = call(client)
        say(client, conversation, "Room 303?")

        say(client, conversation, "Actually, let me check first.")

        assert offered(client, conversation) == []
        assert submit(client, timeline, conversation).status_code == 422
        assert recorded(client)[0] == 0


def test_hanging_up_drops_the_offers(tmp_path):
    with TestClient(create_app(tmp_path / "c.rl", provider=ScriptedChat(lead_agrees()))) as client:
        timeline, conversation = call(client)
        say(client, conversation, "Room 303?")

        client.post(f"/conversations/{conversation}/close")

        assert offered(client, conversation) == []
        # The call is closed, which says more than "not offered".
        assert submit(client, timeline, conversation).status_code == 409


def test_the_character_ending_the_call_drops_the_offers(tmp_path):
    goodbye = ChatReply("Bye.", ToolCall("end_conversation", {}))
    with TestClient(create_app(tmp_path / "c.rl", provider=ScriptedChat(lead_agrees(), goodbye))) as client:
        _, conversation = call(client)
        say(client, conversation, "Room 303?")

        assert say(client, conversation, "Bye")["ended"]

        assert offered(client, conversation) == []


def test_the_timeline_ending_drops_the_offers(tmp_path):
    with TestClient(create_app(tmp_path / "c.rl", provider=ScriptedChat(lead_agrees()))) as client:
        timeline, conversation = call(client)
        say(client, conversation, "Room 303?")

        for staff in ("staff-desk", "staff-housekeeper", "staff-manager", "staff-maintenance", "staff-desk",
                      "staff-housekeeper"):
            last = client.post(
                f"/timelines/{timeline}/actions",
                json={"type": "assign_staff", "params": {"staff": staff, "task": "prepare_room", "target": "room-303"}},
            ).json()
        assert last["ended"]

        assert offered(client, conversation) == []


def test_declining_a_call_leaves_no_offers(tmp_path):
    with TestClient(create_app(tmp_path / "c.rl", provider=ScriptedChat())) as client:
        timeline = quiet(client, client.post("/runs", json={"seed": 1}).json()["timeline_id"])
        client.post(f"/timelines/{timeline}/actions",
                    json={"type": "relocate_guest", "params": {"guest": "guest-lee", "room": "room-303"}})
        ringing = client.get(f"/timelines/{timeline}/conversation").json()
        client.app.state.offers.publish(ringing["id"], timeline, [Offer("accept_room_change", ROOM_CHANGE, LEAD)], 0)

        client.post(f"/conversations/{ringing['id']}/decline")

        assert offered(client, ringing["id"]) == []


def test_a_restart_forgets_every_offer(tmp_path):
    path = tmp_path / "c.rl"
    with TestClient(create_app(path, provider=ScriptedChat(lead_agrees()))) as client:
        timeline, conversation = call(client)
        say(client, conversation, "Room 303?")

    with TestClient(create_app(path, provider=ScriptedChat())) as client:
        response = submit(client, timeline, conversation)

        assert response.status_code == 422
        assert recorded(client)[0] == 0


def test_a_submits_type_is_bounded(tmp_path):
    with TestClient(create_app(tmp_path / "c.rl", provider=ScriptedChat())) as client:
        timeline, _ = call(client)

        response = client.post(f"/timelines/{timeline}/actions", json={"type": "x" * 101, "params": {}})

        assert response.status_code == 422
        assert recorded(client)[0] == 0


def test_a_rejected_result_consumes_its_offer(tmp_path):
    # An Action that reaches validation and is rejected still used its offer: the Rejection is recorded.
    bad_room = {"reservation": "res-202", "room": "room-999"}
    agrees = ChatReply("Room 999.", ToolCall("accept_room_change", {**bad_room, "paraphrase": "Room 999."}))
    with TestClient(create_app(tmp_path / "c.rl", provider=ScriptedChat(agrees))) as client:
        timeline, conversation = call(client)
        say(client, conversation, "Room 999?")

        result = submit(client, timeline, conversation, params=bad_room).json()

        assert result["status"] == "rejected"
        assert offered(client, conversation) == []
        assert submit(client, timeline, conversation, params=bad_room).status_code == 422


def test_a_parents_offer_submitted_against_a_branch_is_a_422_and_stays_offered(tmp_path):
    with TestClient(create_app(tmp_path / "c.rl", provider=ScriptedChat(lead_agrees()))) as client:
        timeline, conversation = call(client)
        say(client, conversation, "Room 303?")
        branch = client.post(f"/timelines/{timeline}/fork", json={"at_turn": 0}).json()["timeline_id"]
        before = recorded(client)

        response = submit(client, branch, conversation)

        assert response.status_code == 422
        assert recorded(client) == before
        assert offered(client, conversation) == [Offer("accept_room_change", ROOM_CHANGE, LEAD)]
        # It can still be confirmed in its own Timeline.
        assert submit(client, timeline, conversation).json()["status"] == "accepted"


def test_another_timelines_closed_call_is_a_422_not_a_409(tmp_path):
    with TestClient(create_app(tmp_path / "c.rl", provider=ScriptedChat(lead_agrees()))) as client:
        timeline, conversation = call(client)
        say(client, conversation, "Room 303?")
        client.post(f"/conversations/{conversation}/close")
        branch = client.post(f"/timelines/{timeline}/fork", json={"at_turn": 0}).json()["timeline_id"]

        in_branch = submit(client, branch, conversation)
        in_own = submit(client, timeline, conversation)

        assert in_branch.status_code == 422
        assert "not in timeline" in in_branch.json()["detail"]
        # In its own Timeline a closed call is still the 409 it was.
        assert in_own.status_code == 409


def test_an_older_reply_landing_late_does_not_replace_a_newer_offer(tmp_path):
    with TestClient(create_app(tmp_path / "c.rl", provider=ScriptedChat(lead_agrees(), ChatReply("Hmm.")))) as client:
        timeline, conversation = call(client)
        say(client, conversation, "Room 303?")
        # The first reply's offer was made at generation 2. Pretend a later exchange (generation 4) offered
        # nothing, then the first reply's replacement arrives late.
        say(client, conversation, "Actually, wait.")
        assert offered(client, conversation) == []

        published = client.app.state.offers.publish(
            conversation, timeline, [Offer("accept_room_change", ROOM_CHANGE, LEAD)], generation=2
        )

        assert not published
        assert offered(client, conversation) == []
