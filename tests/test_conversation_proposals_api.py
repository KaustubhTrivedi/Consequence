"""Agreements in a Conversation become actor-labelled Proposals, through the HTTP API with a fake provider.

Nothing a Character proposes changes the world until the Participant confirms it, and a confirmed
Proposal is an ordinary, fully validated Action linked to the Conversation with AGREED_IN.
"""

from fastapi.testclient import TestClient

from consequence.api import create_app
from consequence.llm import ChatReply, ToolCall

LEAD = "guest-vip-lead"
ROOM_CHANGE = {"reservation": "res-202", "room": "room-303"}

def quiet(client, timeline):
    """Decline the calls that ring at Turn 0 (the technician, then the Lee family), so the line is free for the lead."""
    while (call := client.get(f"/timelines/{timeline}/conversation").json()) and call["status"] == "ringing":
        assert client.post(f"/conversations/{call['id']}/decline").status_code == 200
    return timeline


class ScriptedChat:
    """Replies from a script, one per exchange (then plain text), and records every request."""

    def __init__(self, *script):
        self.script = list(script)
        self.calls = []

    def converse(self, system, messages, tools):
        self.calls.append((system, list(messages), list(tools)))
        return self.script.pop(0) if self.script else ChatReply(f"Reply {len(self.calls)}.")

    def complete(self, system, user_text, tools):
        raise AssertionError("the Translator is not used in a Conversation")


def call(client):
    timeline = quiet(client, client.post("/runs", json={"seed": 1}).json()["timeline_id"])
    conversation = client.post(f"/timelines/{timeline}/conversations", json={"character": LEAD}).json()
    return timeline, conversation["id"]


def say(client, conversation, text="Hello"):
    response = client.post(f"/conversations/{conversation}/say", json={"text": text})
    assert response.status_code == 200, response.text
    return response.json()


def actions_in_graph(client):
    return client.app.state.engine._store.run(
        lambda tx: tx.execute("MATCH (a:Action) RETURN count(a) AS n")[0]["n"]
    )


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


def test_the_character_is_offered_its_own_and_the_participants_action_types_and_end_conversation(tmp_path):
    provider = ScriptedChat()
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)
        say(client, conversation)

    system, _, tools = provider.calls[0]
    # The lead's concession scope is compensation only.
    assert [t.name for t in tools] == ["accept_room_change", "compensate_guest", "end_conversation"]
    by_name = {t.name: t for t in tools}
    # Tool schemas come from the Action types' params, with a paraphrase, as for the Translator.
    accept = by_name["accept_room_change"].input_schema
    assert set(accept["required"]) == {"reservation", "room", "paraphrase"}
    # Each Action tool says who commits and that only something actually agreed may be proposed.
    assert "you" in by_name["accept_room_change"].description.lower()
    assert "agreed" in by_name["accept_room_change"].description.lower()
    assert "participant" in by_name["compensate_guest"].description.lower()
    assert "agreed" in by_name["compensate_guest"].description.lower() or (
        "committed" in by_name["compensate_guest"].description.lower()
    )
    assert "agreed" in system.lower()


def test_a_characters_tool_call_is_a_proposal_performed_by_the_character(tmp_path):
    reply = ChatReply(
        "Floor 3 works for us.",
        ToolCall("accept_room_change", {**ROOM_CHANGE, "paraphrase": "The lead takes Room 303 for Reservation 202."}),
    )
    with TestClient(create_app(tmp_path / "c.rl", provider=ScriptedChat(reply))) as client:
        _, conversation = call(client)

        result = say(client, conversation, "Would Room 303 work?")

        assert result == {
            "reply": "Floor 3 works for us.",
            "proposal": {
                "type": "accept_room_change",
                "params": ROOM_CHANGE,
                "actor": LEAD,
                "paraphrase": "The lead takes Room 303 for Reservation 202.",
                "offer_id": result["proposal"]["offer_id"],
            },
            "ended": False,
            "close_reason": None,
        }


def test_a_participant_tool_call_is_a_proposal_performed_by_the_participant(tmp_path):
    params = {"guest": LEAD, "kind": "meal", "amount": 200}
    reply = ChatReply("Dinner on you? Lovely.", ToolCall("compensate_guest", {**params, "paraphrase": "You comp dinner."}))
    with TestClient(create_app(tmp_path / "c.rl", provider=ScriptedChat(reply))) as client:
        _, conversation = call(client)

        result = say(client, conversation, "Dinner is on us.")

        assert result["proposal"] == {
            "type": "compensate_guest", "params": params, "actor": "participant", "paraphrase": "You comp dinner.",
            "offer_id": result["proposal"]["offer_id"],
        }


def test_invalid_or_unknown_tool_calls_give_no_proposal_but_the_reply_stands(tmp_path):
    provider = ScriptedChat(
        ChatReply("Sure.", ToolCall("accept_room_change", {"reservation": "res-202"})),
        ChatReply("Okay.", ToolCall("delete_hotel", {})),
        ChatReply("", ToolCall("compensate_guest", {"guest": LEAD, "kind": "cash", "amount": 1})),
    )
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)

        first, second, third = (say(client, conversation, f"Line {n}") for n in range(3))

        assert (first["reply"], first["proposal"]) == ("Sure.", None)
        assert (second["reply"], second["proposal"]) == ("Okay.", None)
        assert (third["reply"], third["proposal"]) == ("…", None)
        assert not any(r["ended"] for r in (first, second, third))


def test_unconfirmed_proposals_leave_no_trace(tmp_path):
    reply = ChatReply("Agreed.", ToolCall("accept_room_change", {**ROOM_CHANGE, "paraphrase": "Room 303."}))
    with TestClient(create_app(tmp_path / "c.rl", provider=ScriptedChat(reply))) as client:
        timeline, conversation = call(client)
        world = client.get(f"/timelines/{timeline}/world").json()

        assert say(client, conversation, "Room 303?")["proposal"] is not None
        say(client, conversation, "Actually, never mind.")
        client.post(f"/conversations/{conversation}/close")

        assert actions_in_graph(client) == 0
        assert client.get(f"/timelines/{timeline}/world").json() == world
        assert client.get(f"/timelines/{timeline}/history").json() == {
            "timeline_id": timeline, "turns": [], "rejected_after": [],
        }
        # The Transcript holds what was said, never the Proposal.
        transcript = client.get(f"/conversations/{conversation}").json()["transcript"]
        assert [line["text"] for line in transcript] == ["Room 303?", "Agreed.", "Actually, never mind.", "Reply 2."]


def test_confirming_a_proposal_submits_it_linked_to_the_conversation(tmp_path):
    reply = ChatReply("Room 303 works.", ToolCall("accept_room_change", {**ROOM_CHANGE, "paraphrase": "Room 303."}))
    with TestClient(create_app(tmp_path / "c.rl", provider=ScriptedChat(reply))) as client:
        timeline, conversation = call(client)
        offer_id = say(client, conversation, "Room 303?")["proposal"]["offer_id"]

        result = client.post(
            f"/timelines/{timeline}/actions",
            json={"type": "accept_room_change", "params": ROOM_CHANGE, "actor": LEAD, "conversation_id": conversation,
                  "offer_id": offer_id},
        ).json()

        assert result["status"] == "accepted" and result["actor"] == LEAD
        assert agreed_in(client, conversation) == [(result["action_id"], "accepted", LEAD)]
        [turn] = client.get(f"/timelines/{timeline}/history").json()["turns"]
        assert turn["action"]["conversation_id"] == conversation
        assert turn["action"]["actor"] == LEAD
        explained = client.get(f"/events/{turn['cascade'][0]['id']}/explain").json()
        assert explained["action"]["conversation_id"] == conversation
        # The call stays open: confirming an agreement is a Turn, not the end of the call.
        assert client.get(f"/conversations/{conversation}").json()["status"] == "open"


def test_a_rejection_reason_reaches_the_characters_next_prompt(tmp_path):
    provider = ScriptedChat(
        ChatReply("Room 201 then.", ToolCall("accept_room_change", {"reservation": "res-202", "room": "room-201",
                                                                       "paraphrase": "Room 201."})),
    )
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        timeline, conversation = call(client)
        proposal = say(client, conversation, "How about Room 201?")["proposal"]

        rejected = client.post(
            f"/timelines/{timeline}/actions",
            json={"type": proposal["type"], "params": proposal["params"], "actor": proposal["actor"],
                  "conversation_id": conversation, "offer_id": proposal["offer_id"]},
        ).json()
        assert rejected["status"] == "rejected"
        assert rejected["reasons"] == ["Room 201 is flooded"]
        assert agreed_in(client, conversation) == [(rejected["action_id"], "rejected", LEAD)]
        [record] = client.get(f"/timelines/{timeline}/history").json()["rejected_after"]
        assert record["conversation_id"] == conversation

        say(client, conversation, "Sorry about that.")

    _, messages, _ = provider.calls[1]
    # Roles still alternate, starting with the Participant, so the Messages API accepts them.
    assert [m.role for m in messages] == ["user", "assistant", "user"]
    assert messages[1].text == "Room 201 then."
    note, line = messages[2].text.split("\n\n")
    assert note.startswith("[System note]") and "Room 201 is flooded" in note
    # The Action reads as words, as the panel shows the note too.
    assert "The simulation refused accept room change by Wedding party lead" in note
    assert line == 'Participant said: "Sorry about that."'


def test_submitting_through_a_conversation_is_refused_when_it_does_not_fit(tmp_path):
    with TestClient(create_app(tmp_path / "c.rl", provider=ScriptedChat())) as client:
        timeline, conversation = call(client)
        branch = client.post(f"/timelines/{timeline}/fork", json={"at_turn": 0}).json()["timeline_id"]
        body = {"type": "accept_room_change", "params": ROOM_CHANGE, "actor": LEAD}

        unknown = client.post(f"/timelines/{timeline}/actions", json={**body, "conversation_id": "nope"})
        elsewhere = client.post(f"/timelines/{branch}/actions", json={**body, "conversation_id": conversation})
        client.post(f"/conversations/{conversation}/close")
        closed = client.post(f"/timelines/{timeline}/actions", json={**body, "conversation_id": conversation})

        assert unknown.status_code == 422
        assert elsewhere.status_code == 422
        assert closed.status_code == 409
        assert actions_in_graph(client) == 0


def test_end_conversation_closes_the_call(tmp_path):
    provider = ScriptedChat(ChatReply("Thanks, goodbye.", ToolCall("end_conversation", {})))
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        timeline, conversation = call(client)

        result = say(client, conversation, "That's all.")

        assert result == {"reply": "Thanks, goodbye.", "proposal": None, "ended": True, "close_reason": "Character ended"}
        closed = client.get(f"/conversations/{conversation}").json()
        assert closed["status"] == "closed" and closed["close_reason"] == "Character ended"
        assert [line["text"] for line in closed["transcript"]] == ["That's all.", "Thanks, goodbye."]
        assert closed["recap"].startswith("Nothing was agreed.\nStill open:")
        assert client.get(f"/timelines/{timeline}/conversation").json() is None
        assert client.post(f"/conversations/{conversation}/say", json={"text": "Wait"}).status_code == 409
        assert len(provider.calls) == 1


def test_the_call_closes_after_twenty_exchanges_and_the_character_wraps_up(tmp_path):
    provider = ScriptedChat()
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)

        results = [say(client, conversation, f"Line {n}") for n in range(20)]

        assert not any(r["ended"] for r in results[:19])
        assert results[19]["ended"] and results[19]["close_reason"] == "exchange cap"
        closed = client.get(f"/conversations/{conversation}").json()
        assert closed["status"] == "closed" and closed["close_reason"] == "exchange cap"
        assert len(closed["transcript"]) == 40
        assert closed["recap"].startswith("Nothing was agreed.")
        assert client.post(f"/conversations/{conversation}/say", json={"text": "More"}).status_code == 409
        assert len(provider.calls) == 20

    # Only the last exchange asks the Character to wrap up, and it offers nothing to agree to.
    assert "last" in provider.calls[19][0].lower() and "last" not in provider.calls[18][0].lower()
    assert provider.calls[19][2] == [] and provider.calls[18][2] != []


def test_a_proposal_on_the_last_exchange_is_not_offered(tmp_path):
    # The call closes with the exchange, so a Proposal could never be confirmed.
    script = [ChatReply(f"Reply {n}.") for n in range(19)]
    script.append(ChatReply("Fine.", ToolCall("accept_room_change", {**ROOM_CHANGE, "paraphrase": "Room 303."})))
    with TestClient(create_app(tmp_path / "c.rl", provider=ScriptedChat(*script))) as client:
        _, conversation = call(client)
        last = [say(client, conversation, f"Line {n}") for n in range(20)][-1]
        assert last["ended"] and last["proposal"] is None


def test_the_leads_room_change_agreed_in_a_call_is_honoured_at_t_plus_60(tmp_path):
    reply = ChatReply(
        "Room 303 on floor 3 is fine.",
        ToolCall("accept_room_change", {**ROOM_CHANGE, "paraphrase": "The lead accepts Room 303."}),
    )
    with TestClient(create_app(tmp_path / "c.rl", provider=ScriptedChat(reply))) as client:
        timeline, conversation = call(client)
        proposal = say(client, conversation, "Your room is flooded. Would Room 303 suit you?")["proposal"]
        assert proposal["actor"] == LEAD

        confirmed = client.post(
            f"/timelines/{timeline}/actions",
            json={"type": proposal["type"], "params": proposal["params"], "actor": proposal["actor"],
                  "conversation_id": conversation, "offer_id": proposal["offer_id"]},
        ).json()
        assert confirmed["status"] == "accepted"
        client.post(f"/conversations/{conversation}/close")

        for staff in ("staff-desk", "staff-housekeeper", "staff-manager", "staff-maintenance", "staff-desk"):
            last = client.post(
                f"/timelines/{timeline}/actions",
                json={"type": "assign_staff", "params": {"staff": staff, "task": "prepare_room", "target": "room-303"}},
            ).json()
            assert last["status"] == "accepted"
        assert last["ended"] and last["sim_time"] == 60

        resolved = next(
            e for e in last["cascade"]
            if e["type"] == "vip_reservation_resolved" and e["changes"][0]["entity"] == "res-202"
        )
        assert resolved["summary"] == "Reservation 202 honoured: Wedding party lead checked in to Room 303"
        assert agreed_in(client, conversation) == [(confirmed["action_id"], "accepted", LEAD)]


def test_the_character_is_told_who_placed_the_call(tmp_path):
    provider = ScriptedChat()
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        _, conversation = call(client)
        say(client, conversation)
        client.post(f"/conversations/{conversation}/close")

        # The lead rings after Turn 1 because the party's rooms are flooded.
        timeline = quiet(client, client.post("/runs", json={"seed": 1}).json()["timeline_id"])
        client.post(f"/timelines/{timeline}/actions",
                    json={"type": "relocate_guest", "params": {"guest": "guest-lee", "room": "room-303"}})
        ringing = client.get(f"/timelines/{timeline}/conversation").json()
        assert ringing["status"] == "ringing"
        # A ringing call takes no lines and no agreements until it is answered.
        assert client.post(f"/conversations/{ringing['id']}/say", json={"text": "Hello?"}).status_code == 409
        body = {"type": "accept_room_change", "params": ROOM_CHANGE, "actor": LEAD, "conversation_id": ringing["id"]}
        assert client.post(f"/timelines/{timeline}/actions", json=body).status_code == 409
        client.post(f"/conversations/{ringing['id']}/answer")
        say(client, ringing["id"])

    participant_opened, scenario_opened = provider.calls[0][0], provider.calls[1][0]
    assert "The participant called you." in participant_opened
    assert "You placed this call" not in participant_opened
    assert f"You placed this call because: {ringing['opening_reason']}" in scenario_opened
    assert "The participant called you." not in scenario_opened
