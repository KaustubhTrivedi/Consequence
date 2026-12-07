"""Per-Character agreement limits and outdated scripted lines, through the HTTP API with fake providers.

Every conversation-linked submit (a confirmed card, an implicit commitment, a scripted agreement) reaches the engine,
which holds it to the call's Character's agreement limits: in the technician's call, the trainee can't commit the
housekeeper's work, and in the Lees' call they can't lift the overtime cap. The refusal is a Rejected Action with its
reason, linked to the call, and the Character hears it and says it back.
"""

from fastapi.testclient import TestClient

from consequence import commitments
from consequence.api import create_app
from consequence.llm import ChatReply, ToolCall
from consequence.scenario import PARTICIPANT

TECHNICIAN = "staff-maintenance"
LEES = "guest-lee"
PREPARE_501 = {"staff": "staff-housekeeper", "task": "prepare_room", "target": "room-501"}
ASK_HOUSEKEEPER = "you'd need to ask the housekeeper about that"
OVERTIME_NOT_THEIRS = "the overtime cap isn't for the Lee family to settle"


class Scripted:
    """The Character's replies and the judge's verdicts, in order."""

    available = True

    def __init__(self, replies=(), verdicts=()):
        self.replies = list(replies)
        self.verdicts = list(verdicts)
        self.chats = []

    def converse(self, system, messages, tools):
        self.chats.append((system, list(messages)))
        return self.replies.pop(0) if self.replies else ChatReply("Right.")

    def complete(self, system, user_text, tools):
        return self.verdicts.pop(0)


class NoLLM:
    available = False

    def converse(self, system, messages, tools):
        raise AssertionError("scripted mode never calls the LLM")

    def complete(self, system, user_text, tools):
        raise AssertionError("scripted mode never calls the LLM")


def offering(tool, params, reply="Let me check that."):
    return ChatReply(reply, ToolCall(tool, {**params, "paraphrase": "As agreed."}))


def answered(client, character):
    """A new Run, with `character`'s call open: the ringing calls ahead of it are declined, then it is placed."""
    timeline = client.post("/runs", json={"seed": 1}).json()["timeline_id"]
    while (call := client.get(f"/timelines/{timeline}/conversation").json()) is not None:
        if call["character"] == character:
            assert client.post(f"/conversations/{call['id']}/answer").status_code == 200
            return timeline, call["id"]
        assert client.post(f"/conversations/{call['id']}/decline").status_code == 200
    conversation = client.post(f"/timelines/{timeline}/conversations", json={"character": character}).json()
    return timeline, conversation["id"]


def say(client, conversation, text, commit="confirm"):
    response = client.post(f"/conversations/{conversation}/say", json={"text": text, "commit": commit})
    assert response.status_code == 200, response.text
    return response.json()


def confirm(client, timeline, conversation, proposal):
    return client.post(
        f"/timelines/{timeline}/actions",
        json={
            "type": proposal["type"], "params": proposal["params"], "actor": proposal["actor"],
            "conversation_id": conversation, "offer_id": proposal["offer_id"],
        },
    )


def transcript(client, conversation):
    return [(x["speaker"], x["text"]) for x in client.get(f"/conversations/{conversation}").json()["transcript"]]


def test_a_confirmed_card_for_the_housekeepers_work_in_the_technicians_call_is_refused(tmp_path, offers_gone_stale):
    provider = Scripted([offering("assign_staff", PREPARE_501)])
    with TestClient(create_app(tmp_path / "l.rl", provider=provider)) as client:
        timeline, conversation = answered(client, TECHNICIAN)
        proposal = say(client, conversation, "Get the housekeeper to make up Suite 501.")["proposal"]
        assert proposal["actor"] == PARTICIPANT

        response = confirm(client, timeline, conversation, proposal)

        assert response.status_code == 200
        assert response.json()["status"] == "rejected"
        assert response.json()["reasons"] == [ASK_HOUSEKEEPER]
        [rejected] = client.get(f"/timelines/{timeline}/history").json()["rejected_after"]
        assert rejected["conversation_id"] == conversation and rejected["reasons"] == [ASK_HOUSEKEEPER]
        speaker, note = transcript(client, conversation)[-1]
        assert speaker == "system" and ASK_HOUSEKEEPER in note


def test_a_confirmed_card_lifting_the_overtime_cap_in_the_lees_call_is_refused(tmp_path, offers_gone_stale):
    provider = Scripted([offering("override_policy", {"policy": "policy-overtime"})])
    with TestClient(create_app(tmp_path / "l.rl", provider=provider)) as client:
        timeline, conversation = answered(client, LEES)
        proposal = say(client, conversation, "I'll lift the overtime cap.")["proposal"]

        response = confirm(client, timeline, conversation, proposal)

        assert response.json()["status"] == "rejected"
        assert response.json()["reasons"] == [OVERTIME_NOT_THEIRS]
        assert client.get(f"/timelines/{timeline}/history").json()["turns"] == []


def test_an_implicit_commitment_outside_the_limits_is_refused_and_the_character_says_whom_to_ask(tmp_path, offers_gone_stale):
    # Each string term quoted by its canonical words (aa8.16): "prepare ... room" for prepare_room.
    evidence = {"staff": "the housekeeper", "task": "prepare the room", "target": "Suite 501"}
    committed = ToolCall(
        commitments.VERDICT_TOOL.name,
        {"verdict": "committed", "reason": "All said.", "evidence": [{"term": t, "quote": q} for t, q in evidence.items()]},
    )
    provider = Scripted([offering("assign_staff", PREPARE_501)], [committed])
    with TestClient(create_app(tmp_path / "l.rl", provider=provider)) as client:
        timeline, conversation = answered(client, TECHNICIAN)

        result = say(client, conversation, "I'll have the housekeeper prepare the room, Suite 501.", "implicit")
        commitment = result["commitment"]

        assert commitment["result"]["status"] == "rejected"
        assert commitment["result"]["reasons"] == [ASK_HOUSEKEEPER]
        # Said instead of the Character's own reply, which never reaches the Transcript.
        assert result["reply"] == f"I'm sorry, that can't be done: {ASK_HOUSEKEEPER}."
        assert commitment["sentence"] == (
            f"Not possible: you can't have the housekeeper prepare Suite 501 ({ASK_HOUSEKEEPER})."
        )
        assert transcript(client, conversation)[-1] == (TECHNICIAN, result["reply"])
        assert client.get(f"/timelines/{timeline}/history").json()["turns"] == []


def test_a_scripted_callback_after_the_lees_were_moved_is_not_played(tmp_path):
    with TestClient(create_app(tmp_path / "l.rl", provider=NoLLM())) as client:
        timeline = client.post("/runs", json={"seed": 1}).json()["timeline_id"]
        while (call := client.get(f"/timelines/{timeline}/conversation").json()) is not None:
            client.post(f"/conversations/{call['id']}/decline")
        moved = client.post(
            f"/timelines/{timeline}/actions", json={"type": "relocate_guest", "params": {"guest": LEES, "room": "room-303"}}
        )
        assert moved.json()["status"] == "accepted"
        while (call := client.get(f"/timelines/{timeline}/conversation").json()) is not None:
            client.post(f"/conversations/{call['id']}/decline")
        conversation = client.post(f"/timelines/{timeline}/conversations", json={"character": LEES}).json()["id"]

        response = client.post(f"/conversations/{conversation}/scripted/next")

        assert response.status_code == 409
        assert response.json()["code"] == "outdated"
        assert "The Lee family are no longer in a flooded room" in response.json()["detail"]
        assert transcript(client, conversation) == []


def test_scripted_next_is_409_and_plays_nothing_once_no_refunds_is_waived_between_the_lees_exchanges(tmp_path):
    with TestClient(create_app(tmp_path / "l.rl", provider=NoLLM())) as client:
        timeline, conversation = answered(client, LEES)
        assert client.post(f"/conversations/{conversation}/scripted/next").status_code == 200
        waived = client.post(
            f"/timelines/{timeline}/actions", json={"type": "override_policy", "params": {"policy": "policy-no-refunds"}}
        )
        assert waived.json()["status"] == "accepted"
        before = transcript(client, conversation)

        response = client.post(f"/conversations/{conversation}/scripted/next")

        assert response.status_code == 409
        assert "no-refunds policy has been waived" in response.json()["detail"]
        assert transcript(client, conversation) == before
