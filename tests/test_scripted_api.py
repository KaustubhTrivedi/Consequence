"""Scripted mode through the HTTP API: no LLM, no voice. The committed script plays into the Transcript and
offers its one agreement as a server-side Proposal, which is confirmed and fully validated like any other."""

from fastapi.testclient import TestClient

from consequence.api import create_app
from consequence.engine import TranscriptLine

LEAD = "guest-vip-lead"
AGREEMENT = {"reservation": "res-202", "room": "room-501"}

def quiet(client, timeline):
    """Decline the calls that ring at Turn 0 (the technician, then the Lee family), so the line is free for the lead."""
    while (call := client.get(f"/timelines/{timeline}/conversation").json()) and call["status"] == "ringing":
        assert client.post(f"/conversations/{call['id']}/decline").status_code == 200
    return timeline


class NoLLM:
    """A provider that is not configured and must never be called."""

    available = False

    def converse(self, system, messages, tools):
        raise AssertionError("scripted mode never calls the LLM")

    def complete(self, system, user_text, tools):
        raise AssertionError("scripted mode never calls the LLM")


class NoSpeech:
    available = False

    def mint_token(self):
        raise AssertionError("no voice in scripted mode")

    def synthesize(self, character, text, voice=None):
        raise AssertionError("no voice in scripted mode")


def make_client(tmp_path):
    return TestClient(create_app(tmp_path / "s.rl", provider=NoLLM(), speech=NoSpeech()))


def ringing(client):
    """A Run one Turn in, with the lead's call ringing."""
    timeline = quiet(client, client.post("/runs", json={"seed": 1}).json()["timeline_id"])
    moved = client.post(
        f"/timelines/{timeline}/actions", json={"type": "relocate_guest", "params": {"guest": "guest-lee", "room": "room-303"}}
    )
    assert moved.status_code == 200, moved.text
    call = client.get(f"/timelines/{timeline}/conversation").json()
    assert call["status"] == "ringing"
    return timeline, call["id"]


def answered(client):
    timeline, conversation = ringing(client)
    assert client.post(f"/conversations/{conversation}/answer").status_code == 200
    return timeline, conversation


def confirm(client, timeline, conversation, proposal):
    return client.post(
        f"/timelines/{timeline}/actions",
        json={
            "type": proposal["type"], "params": proposal["params"], "actor": proposal["actor"],
            "conversation_id": conversation, "offer_id": proposal["offer_id"],
        },
    )


def test_capabilities_say_the_llm_and_voice_are_off(tmp_path):
    with make_client(tmp_path) as client:
        assert client.get("/capabilities").json() == {"voice": False, "character_llm": False}


def test_say_is_503_without_an_llm_so_the_panel_falls_back_to_the_script(tmp_path):
    with TestClient(create_app(tmp_path / "s.rl", provider=_Unavailable(), speech=NoSpeech())) as client:
        _, conversation = answered(client)
        response = client.post(f"/conversations/{conversation}/say", json={"text": "Hello"})
        assert response.status_code == 503


class _Unavailable(NoLLM):
    def converse(self, system, messages, tools):
        from consequence.llm import ProviderUnavailable

        raise ProviderUnavailable("no key")


def test_next_plays_the_scripted_exchanges_into_the_transcript_and_offers_the_agreement(tmp_path):
    with make_client(tmp_path) as client:
        _, conversation = answered(client)

        first = client.post(f"/conversations/{conversation}/scripted/next")
        assert first.status_code == 200, first.text
        assert first.json()["proposal"] is None
        assert first.json()["agreement_not_offered"] is False
        assert first.json()["remaining"] == 1
        second = client.post(f"/conversations/{conversation}/scripted/next").json()

        assert second["proposal"] == {
            "type": "accept_room_change",
            "params": AGREEMENT,
            "actor": LEAD,
            "paraphrase": "The lead takes Suite 501 for Reservation 202.",
            "offer_id": second["proposal"]["offer_id"],
        }
        assert second["remaining"] == 0
        assert second["agreement_not_offered"] is False
        assert (second["ended"], second["close_reason"]) == (False, None)
        transcript = client.get(f"/conversations/{conversation}").json()["transcript"]
        assert [(x["speaker"], x["text"]) for x in transcript] == [
            ("participant", first.json()["participant"]),
            (LEAD, first.json()["reply"]),
            ("participant", second["participant"]),
            (LEAD, second["reply"]),
        ]
        # Nothing was recorded by talking.
        assert client.get(f"/timelines/{_timeline(client, conversation)}/history").json()["turns"][1:] == []


def _timeline(client, conversation):
    return client.get(f"/conversations/{conversation}").json()["timeline_id"]


def test_confirming_the_scripted_proposal_is_an_ordinary_validated_action_linked_to_the_call(tmp_path):
    with make_client(tmp_path) as client:
        timeline, conversation = answered(client)
        client.post(f"/conversations/{conversation}/scripted/next")
        proposal = client.post(f"/conversations/{conversation}/scripted/next").json()["proposal"]

        accepted = confirm(client, timeline, conversation, proposal)

        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["status"] == "accepted"
        rows = client.app.state.engine._store.run(
            lambda tx: tx.execute(
                "MATCH (a:Action)-[:AGREED_IN]->(:Conversation {id: $c}) "
                "MATCH (a)-[:PERFORMED_BY]->(p) RETURN a.type AS type, a.actor AS actor, p.uid AS performer, a.status AS status",
                {"c": conversation},
            )
        )
        assert [dict(r) for r in rows] == [
            {"type": "accept_room_change", "actor": LEAD, "performer": LEAD, "status": "accepted"}
        ]
        # An offer is used once.
        repeat = confirm(client, timeline, conversation, proposal)
        assert repeat.status_code == 409
        assert repeat.json()["detail"] == "This offer has already been redeemed."


def test_a_scripted_concession_is_offered_as_the_participants_and_confirmed_like_any_other(tmp_path):
    """The technician rings at Turn 0. His script's agreements are concessions: the Participant performs them."""
    with make_client(tmp_path) as client:
        timeline = client.post("/runs", json={"seed": 1}).json()["timeline_id"]
        call = client.get(f"/timelines/{timeline}/conversation").json()
        assert (call["character"], call["status"]) == ("staff-maintenance", "ringing")
        client.post(f"/conversations/{call['id']}/answer")
        client.post(f"/conversations/{call['id']}/scripted/next")
        proposal = client.post(f"/conversations/{call['id']}/scripted/next").json()["proposal"]

        assert (proposal["type"], proposal["params"], proposal["actor"]) == (
            "call_contractor", {"urgency": "standard"}, "participant",
        )
        accepted = confirm(client, timeline, call["id"], proposal)

        assert accepted.status_code == 200, accepted.text
        assert (accepted.json()["status"], accepted.json()["actor"]) == ("accepted", "participant")
        rows = client.app.state.engine._store.run(
            lambda tx: tx.execute(
                "MATCH (a:Action)-[:AGREED_IN]->(:Conversation {id: $c}) RETURN a.type AS type, a.actor AS actor",
                {"c": call["id"]},
            )
        )
        assert [dict(r) for r in rows] == [{"type": "call_contractor", "actor": "participant"}]


def test_a_scripted_proposal_is_still_fully_validated(tmp_path):
    with make_client(tmp_path) as client:
        timeline, conversation = answered(client)
        client.post(f"/conversations/{conversation}/scripted/next")
        proposal = client.post(f"/conversations/{conversation}/scripted/next").json()["proposal"]
        # The world moved on mid-call: Suite 501 is taken before the agreement is confirmed.
        taken = client.post(
            f"/timelines/{timeline}/actions", json={"type": "relocate_guest", "params": {"guest": "guest-ana", "room": "room-501"}}
        )
        assert taken.json()["status"] == "accepted"

        result = confirm(client, timeline, conversation, proposal)

        assert result.status_code == 200
        assert result.json()["status"] == "rejected"
        assert any("501" in r and "occupied" in r for r in result.json()["reasons"])


def test_only_the_offered_proposal_can_be_confirmed(tmp_path):
    with make_client(tmp_path) as client:
        timeline, conversation = answered(client)
        client.post(f"/conversations/{conversation}/scripted/next")
        proposal = {"type": "accept_room_change", "params": AGREEMENT, "actor": LEAD, "offer_id": "made-up"}
        # Not offered yet: the first exchange has no agreement.
        assert confirm(client, timeline, conversation, proposal).status_code == 422
        offered = client.post(f"/conversations/{conversation}/scripted/next").json()["proposal"]
        proposal = {**proposal, "offer_id": offered["offer_id"]}
        wrong_room = {**proposal, "params": {**AGREEMENT, "room": "room-303"}}
        assert confirm(client, timeline, conversation, wrong_room).status_code == 422
        assert confirm(client, timeline, conversation, proposal).status_code == 200


def test_next_is_refused_unless_the_call_is_open_and_has_script_left(tmp_path):
    """Each 409 carries a stable `code` for clients to switch on; `detail` stays prose for people."""
    with make_client(tmp_path) as client:
        timeline, conversation = ringing(client)
        still_ringing = client.post(f"/conversations/{conversation}/scripted/next")
        assert (still_ringing.status_code, still_ringing.json()["code"]) == (409, "closed")
        client.post(f"/conversations/{conversation}/answer")
        assert client.post("/conversations/nope/scripted/next").status_code == 404
        for _ in range(2):
            step = client.post(f"/conversations/{conversation}/scripted/next")
            assert step.status_code == 200
        # The last exchange's agreement was never confirmed: it is offered again rather than skipped.
        again = client.post(f"/conversations/{conversation}/scripted/next").json()
        assert (again["repeated"], again["proposal"]["type"]) == (True, step.json()["proposal"]["type"])
        assert confirm(client, timeline, conversation, again["proposal"]).json()["status"] == "accepted"
        exhausted = client.post(f"/conversations/{conversation}/scripted/next")
        assert (exhausted.status_code, exhausted.json()["code"]) == (409, "exhausted")
        assert "played in full" in exhausted.json()["detail"]
        client.post(f"/conversations/{conversation}/close")
        hung_up = client.post(f"/conversations/{conversation}/scripted/next")
        assert (hung_up.status_code, hung_up.json()["code"]) == (409, "closed")


def test_next_says_stale_when_another_line_got_in_first(tmp_path, monkeypatch):
    from consequence import api
    from consequence.engine import ConversationChanged

    def raced(engine, conversation_id, track_agreement=False, snapshot=None):
        raise ConversationChanged(f"conversation {conversation_id} changed while this exchange was in progress")

    monkeypatch.setattr(api, "play_next", raced)
    with make_client(tmp_path) as client:
        _, conversation = answered(client)
        stale = client.post(f"/conversations/{conversation}/scripted/next")
        assert (stale.status_code, stale.json()["code"]) == (409, "stale")


def test_hanging_up_drops_the_scripted_offer(tmp_path):
    with make_client(tmp_path) as client:
        timeline, conversation = answered(client)
        client.post(f"/conversations/{conversation}/scripted/next")
        proposal = client.post(f"/conversations/{conversation}/scripted/next").json()["proposal"]
        client.post(f"/conversations/{conversation}/close")

        assert confirm(client, timeline, conversation, proposal).status_code == 409


def test_a_call_with_a_participant_placed_conversation_also_plays_the_script(tmp_path):
    with make_client(tmp_path) as client:
        timeline = quiet(client, client.post("/runs", json={"seed": 1}).json()["timeline_id"])
        conversation = client.post(f"/timelines/{timeline}/conversations", json={"character": LEAD}).json()["id"]
        assert client.post(f"/conversations/{conversation}/scripted/next").status_code == 200


def test_next_is_refused_once_the_transcript_holds_a_line_the_script_did_not_write(tmp_path):
    """A live exchange (or anything else) in the Transcript would shift the script's position, so scripted mode stops."""
    with make_client(tmp_path) as client:
        _, conversation = answered(client)
        engine = client.app.state.engine
        call = engine.conversation(conversation)
        engine.append_exchange(
            conversation,
            [TranscriptLine("participant", "A live line"), TranscriptLine(LEAD, "A live reply")],
            after=len(call.transcript),
        )

        refused = client.post(f"/conversations/{conversation}/scripted/next")

        assert refused.status_code == 409
        assert refused.json()["code"] == "diverged"
        assert "didn't write" in refused.json()["detail"]
        assert len(client.get(f"/conversations/{conversation}").json()["transcript"]) == 2


def test_next_still_plays_after_a_scripted_line_is_followed_by_an_engine_note(tmp_path):
    """Only Participant lines the script didn't write count; a system note doesn't throw it off."""
    with make_client(tmp_path) as client:
        _, conversation = answered(client)
        client.post(f"/conversations/{conversation}/scripted/next")
        engine = client.app.state.engine
        engine.append_exchange(
            conversation, [TranscriptLine("system", "A note")], after=len(engine.conversation(conversation).transcript)
        )

        assert client.post(f"/conversations/{conversation}/scripted/next").status_code == 200


def _lines(client, conversation):
    return client.get(f"/conversations/{conversation}").json()["transcript"]


def test_a_refused_scripted_agreement_is_saved_as_not_agreed_and_stays_so_on_the_next_step(tmp_path):
    """aa8.18: the affirmative scripted line is never shown as accepted once the engine refuses its agreement. The
    outcome is saved on that line in the Transcript, so it survives the next exchange (and a reload)."""
    with make_client(tmp_path) as client:
        timeline = client.post("/runs", json={"seed": 1}).json()["timeline_id"]
        call = client.get(f"/timelines/{timeline}/conversation").json()
        assert call["character"] == "staff-maintenance"
        client.post(f"/conversations/{call['id']}/answer")
        client.post(f"/conversations/{call['id']}/scripted/next")
        proposal = client.post(f"/conversations/{call['id']}/scripted/next").json()["proposal"]
        assert proposal["type"] == "call_contractor"
        # Offered, not yet confirmed: the line says so and nothing more.
        assert _lines(client, call["id"])[3]["agreement"] == "offered"
        # The contractor is called another way before the card is confirmed, so the agreement is refused.
        direct = client.post(
            f"/timelines/{timeline}/actions", json={"type": "call_contractor", "params": {"urgency": "emergency"}}
        )
        assert direct.json()["status"] == "accepted"

        refused = confirm(client, timeline, call["id"], proposal)

        assert refused.json()["status"] == "rejected"
        line = _lines(client, call["id"])[3]
        assert (line["speaker"], line["agreement"]) == ("staff-maintenance", "not_agreed")
        assert line["refusal"] == "; ".join(refused.json()["reasons"])
        # The script goes on, and the refused line still reads as not agreed.
        assert client.post(f"/conversations/{call['id']}/scripted/next").status_code == 200
        transcript = _lines(client, call["id"])
        assert transcript[3]["agreement"] == "not_agreed"
        assert all(x.get("agreement") != "agreed" for x in transcript)


def test_a_refused_scripted_agreement_still_reads_as_not_agreed_after_a_reload(tmp_path):
    with make_client(tmp_path) as client:
        timeline, conversation = answered(client)
        client.post(f"/conversations/{conversation}/scripted/next")
        proposal = client.post(f"/conversations/{conversation}/scripted/next").json()["proposal"]
        client.post(
            f"/timelines/{timeline}/actions", json={"type": "relocate_guest", "params": {"guest": "guest-ana", "room": "room-501"}}
        )
        assert confirm(client, timeline, conversation, proposal).json()["status"] == "rejected"
        # The script is played in full; asking for more changes nothing.
        assert client.post(f"/conversations/{conversation}/scripted/next").status_code == 409

    with make_client(tmp_path) as reloaded:
        line = _lines(reloaded, conversation)[3]
        assert (line["speaker"], line["agreement"]) == (LEAD, "not_agreed")
        assert "occupied" in line["refusal"]


def test_a_confirmed_scripted_agreement_is_saved_as_agreed_on_its_line(tmp_path):
    with make_client(tmp_path) as client:
        timeline, conversation = answered(client)
        client.post(f"/conversations/{conversation}/scripted/next")
        proposal = client.post(f"/conversations/{conversation}/scripted/next").json()["proposal"]

        assert confirm(client, timeline, conversation, proposal).json()["status"] == "accepted"

        transcript = _lines(client, conversation)
        assert transcript[3]["agreement"] == "agreed"
        assert "refusal" not in transcript[3]
        # Lines that offered nothing carry no agreement at all, so the response shape is unchanged for them.
        assert all("agreement" not in x for x in transcript[:3])


def test_a_branch_forked_before_the_agreement_sees_it_only_as_offered(tmp_path):
    with make_client(tmp_path) as client:
        timeline, conversation = answered(client)
        client.post(f"/conversations/{conversation}/scripted/next")
        proposal = client.post(f"/conversations/{conversation}/scripted/next").json()["proposal"]
        # A Turn mid-call, so there is a fork point inside the call and before the agreement.
        other = client.post(
            f"/timelines/{timeline}/actions", json={"type": "call_contractor", "params": {"urgency": "standard"}}
        )
        assert other.json()["status"] == "accepted"
        before = client.get(f"/timelines/{timeline}").json()["turn"]
        assert confirm(client, timeline, conversation, proposal).json()["status"] == "accepted"

        engine = client.app.state.engine
        branch = client.post(f"/timelines/{timeline}/fork", json={"at_turn": before}).json()["timeline_id"]
        inherited = [c for c in engine.conversations(branch) if c.id == conversation]
        assert [x.agreement for x in inherited[0].transcript] == [None, None, None, "offered"]


def test_a_branch_forked_at_the_agreements_own_turn_sees_it_as_agreed(tmp_path):
    """The acceptance is part of its Turn: a Branch forked at that Turn has the Action, so the line reads as agreed."""
    with make_client(tmp_path) as client:
        timeline, conversation = answered(client)
        client.post(f"/conversations/{conversation}/scripted/next")
        proposal = client.post(f"/conversations/{conversation}/scripted/next").json()["proposal"]
        accepted = confirm(client, timeline, conversation, proposal).json()
        assert accepted["status"] == "accepted"
        turn = client.get(f"/timelines/{timeline}").json()["turn"]

        branch = client.post(f"/timelines/{timeline}/fork", json={"at_turn": turn}).json()["timeline_id"]

        history = client.get(f"/timelines/{branch}/history").json()["turns"]
        assert accepted["action_id"] in [t["action"]["id"] for t in history if t.get("action")]
        inherited = [c for c in client.app.state.engine.conversations(branch) if c.id == conversation]
        assert [x.agreement for x in inherited[0].transcript] == [None, None, None, "agreed"]


def test_a_branch_forked_at_the_turn_a_refusal_followed_sees_the_line_only_as_offered(tmp_path):
    """A refusal happens between Turns: a Branch forked at the Turn before it has no Rejected Action, nor the outcome."""
    with make_client(tmp_path) as client:
        timeline, conversation = answered(client)
        client.post(f"/conversations/{conversation}/scripted/next")
        proposal = client.post(f"/conversations/{conversation}/scripted/next").json()["proposal"]
        client.post(
            f"/timelines/{timeline}/actions", json={"type": "relocate_guest", "params": {"guest": "guest-ana", "room": "room-501"}}
        )
        assert confirm(client, timeline, conversation, proposal).json()["status"] == "rejected"
        turn = client.get(f"/timelines/{timeline}").json()["turn"]

        branch = client.post(f"/timelines/{timeline}/fork", json={"at_turn": turn}).json()["timeline_id"]

        inherited = [c for c in client.app.state.engine.conversations(branch) if c.id == conversation]
        assert [x.agreement for x in inherited[0].transcript] == [None, None, None, "offered"]


def test_scripted_shift_follows_the_promised_suite_from_booking_to_late_checkin(tmp_path):
    with make_client(tmp_path) as client:
        timeline = client.post("/runs", json={"seed": 11}).json()["timeline_id"]
        turns = []
        stages = []
        # Take whoever is presented next, until the shift ends or nobody rings: no fixed call order or count.
        while turns == [] or not turns[-1]["ended"]:
            call = client.get(f"/timelines/{timeline}/calls").json()["current"]
            assert call is not None and call["status"] == "ringing", call
            stages.append((call["character"], call["after_turn"]))
            if call["character"] == "staff-housekeeper":
                assert "Suite 501" in call["opening_reason"]
            url = f"/conversations/{call['id']}"
            assert client.post(f"{url}/answer").status_code == 200
            while True:
                step, result = _play_exchange(client, timeline, call["id"])
                if result is not None:
                    turns.append(result)
                if step["remaining"] == 0:
                    break
            if not turns[-1]["ended"]:
                assert client.post(f"{url}/close").status_code == 200

        # Each rang when its trigger became ready and waited in the queue: the Lees with the technician at Turn 0, the
        # lead after Turn 1. Presented in priority order as the line freed.
        assert stages == [("staff-maintenance", 0), ("guest-lee", 0), (LEAD, 1), ("staff-housekeeper", 5)]
        assert len(turns) == 8
        assert [turn["ended"] for turn in turns] == [False] * 7 + [True]
        promise = next(e for e in turns[4]["cascade"] if e["type"] == "room_change_accepted")
        assert {e["type"] for e in turns[5]["cascade"]} >= {"vip_party_arrived", "vip_checkin_waiting"}
        delayed = next(e for e in turns[6]["cascade"] if e["type"] == "vip_checkin_delayed")
        clock = next(e for e in turns[6]["cascade"] if e["type"] == "clock_advanced")
        loss = next(e for e in turns[6]["cascade"] if e["cause"] == delayed["id"])
        assert clock["cause"] == turns[6]["action_id"]
        assert delayed["cause"] == clock["id"]
        assert delayed["origin"] == {"id": promise["id"], "summary": promise["summary"]}
        explanation = client.get(f"/events/{loss['id']}/explain").json()
        assert [event["id"] for event in explanation["chain"]] == [clock["id"], delayed["id"], loss["id"]]
        assert explanation["chain"][1]["origin"] == delayed["origin"]
        assert loss["changes"][0]["after"] - loss["changes"][0]["before"] == -15
        assert "res-202" in turns[6]["highlight"]
        assert {e["type"] for e in turns[7]["cascade"]} >= {"overtime_incurred", "staff_fatigued", "vip_reservation_resolved"}
        assert turns[7]["end_reason"] == "Wedding party check-in finished at T+80 min"

        engine = client.app.state.engine
        rows = engine._store.run(lambda tx: tx.execute(
            "MATCH (:Event {id: $delayed})-[:ORIGINATED_IN]->(promise:Event {id: $promise}) "
            "MATCH (promise)-[:AFFECTED]->(res:Reservation)"
            "<-[:AFFECTED]-(delayed:Event {id: $delayed}) "
            "RETURN DISTINCT res.uid AS reservation, res.waiting_minutes AS minutes, res.status AS status",
            {"promise": promise["id"], "delayed": delayed["id"]},
        ))
        assert [dict(row) for row in rows] == [{"reservation": "res-202", "minutes": 10, "status": "honoured"}]


def _shift_at_housekeeping(client):
    timeline = client.post("/runs", json={"seed": 11}).json()["timeline_id"]
    for _ in range(3):
        call = client.get(f"/timelines/{timeline}/conversation").json()
        url = f"/conversations/{call['id']}"
        assert client.post(f"{url}/answer").status_code == 200
        while True:
            step, _ = _play_exchange(client, timeline, call["id"])
            if step["remaining"] == 0:
                break
        assert client.post(f"{url}/close").status_code == 200
    current = client.get(f"/timelines/{timeline}/conversation").json()
    assert (current["character"], current["after_turn"], current["status"]) == ("staff-housekeeper", 5, "ringing")
    return timeline, current["id"]


def _play_exchange(client, timeline, conversation):
    response = client.post(f"/conversations/{conversation}/scripted/next")
    assert response.status_code == 200, response.text
    step = response.json()
    if offer := step["proposal"]:
        result = confirm(client, timeline, conversation, offer)
        assert result.status_code == 200, result.text
        assert result.json()["status"] == "accepted", result.text
        return step, result.json()
    return step, None


def test_a_housekeeping_callback_can_resume_after_the_lees_used_the_regular_hours(tmp_path):
    with make_client(tmp_path) as client:
        timeline, incoming = _shift_at_housekeeping(client)
        assert client.post(f"/conversations/{incoming}/answer").status_code == 200
        _play_exchange(client, timeline, incoming)
        service, result = _play_exchange(client, timeline, incoming)
        assert service["proposal"]["params"]["task"] == "guest_services"
        assert (result["sim_time"], result["ended"]) == (60, False)
        assert client.post(f"/conversations/{incoming}/close").status_code == 200

        redial = client.post(f"/timelines/{timeline}/conversations", json={"character": "staff-housekeeper"})
        assert redial.status_code == 201, redial.text
        callback = redial.json()["id"]
        step, _ = _play_exchange(client, timeline, callback)
        assert (step["proposal"]["type"], step["remaining"]) == ("override_policy", 1)
        assert len(_lines(client, callback)) == 2
        assert "script_index" not in _lines(client, callback)[0]

    # The skipped prefix survives a process restart. The callback continues from the agreed cap lift.
    with make_client(tmp_path) as client:
        step, result = _play_exchange(client, timeline, callback)
        assert step["proposal"]["params"]["task"] == "prepare_room"
        assert (result["sim_time"], result["ended"]) == (80, True)
        assert client.get(f"/timelines/{timeline}/score").json()["provisional"] is False


def test_declining_housekeeping_before_arrival_leaves_the_checkin_hold_trigger_ready(tmp_path):
    with make_client(tmp_path) as client:
        timeline, first = _shift_at_housekeeping(client)
        assert client.post(f"/conversations/{first}/decline").status_code == 200
        url = f"/timelines/{timeline}"
        assert client.get(f"{url}/calls").json()["current"] is None
        opened = client.post(f"{url}/conversations", json={"character": "guest-lee"}).json()
        result = client.post(f"{url}/actions", json={
            "type": "compensate_guest", "params": {"guest": "guest-lee", "kind": "meal", "amount": 10},
        }).json()
        assert (result["sim_time"], result["ended"]) == (60, False)
        waiting = client.get(f"{url}/calls").json()["waiting"]
        assert [(caller["uid"], caller["opening_reason"]) for caller in waiting] == [
            ("staff-housekeeper", "The wedding party is waiting at the desk for Suite 501. Check-in closes in 20 minutes"),
        ]
        assert client.post(f"/conversations/{opened['id']}/close").status_code == 200
        second = client.get(f"{url}/calls").json()["current"]
        assert (second["character"], second["status"], second["after_turn"]) == ("staff-housekeeper", "ringing", 6)
        assert second["id"] != first
        assert client.post(f"/conversations/{second['id']}/decline").status_code == 200
        assert client.get(f"{url}/calls").json()["current"] is None
