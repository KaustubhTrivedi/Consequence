"""The call queue through the HTTP API: a second call rings while the trainee is on a call, the trainee switches to
it (the first goes on hold) and back, and every Turn a caller waits is a consequence in the graph. Offers keep their
protections across a hold or a switch: an offer on a held call is never confirmable, from that call or another, and
resuming never lets an offer be redeemed twice. Scripted mode (no LLM) unless a test says otherwise."""

import threading
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from consequence import commitments
from consequence.api import create_app
from consequence.engine import Engine
from consequence.scenario import CALLER_WAITING, CLOCK_ADVANCED, IMPATIENCE
from test_implicit_commitments_api import CLARIFY_MEAL, LEAD, Judged, Speech, by_read_back, meal
from test_offer_races_api import WAIT, Pause
from test_scripted_api import NoLLM, NoSpeech, confirm

TECHNICIAN, LEES = "staff-maintenance", "guest-lee"


def make_client(tmp_path):
    return TestClient(create_app(tmp_path / "q.rl", provider=NoLLM(), speech=NoSpeech()))


def calls(client, timeline):
    return client.get(f"/timelines/{timeline}/calls").json()


def queue(client, timeline):
    """(current character and status, waiting callers, held callers) as the light view reads them."""
    body = calls(client, timeline)
    current = body["current"]
    return (
        (current["character"], current["status"]) if current else None,
        [w["uid"] for w in body["waiting"]],
        [h["uid"] for h in body["held"]],
    )


def play(client, timeline, conversation):
    """Play the next scripted exchange and confirm its agreement, if it reaches one. Returns the Turn, or None."""
    step = client.post(f"/conversations/{conversation}/scripted/next")
    assert step.status_code == 200, step.text
    offer = step.json()["proposal"]
    if offer is None:
        return None
    result = confirm(client, timeline, conversation, offer)
    assert result.status_code == 200 and result.json()["status"] == "accepted", result.text
    return result.json()


def on_technician_call_with_the_lead_ringing(client):
    """Seed 11. The technician rings at Turn 0 with the Lees behind him; the trainee answers and agrees the contractor
    (Turn 1), and the lead's call rings mid-call. Returns the timeline and the three calls' ids."""
    timeline = client.post("/runs", json={"seed": 11}).json()["timeline_id"]
    assert queue(client, timeline) == ((TECHNICIAN, "ringing"), [LEES], [])
    technician = calls(client, timeline)["current"]["id"]
    assert client.post(f"/conversations/{technician}/answer").status_code == 200
    assert play(client, timeline, technician) is None
    assert play(client, timeline, technician) is not None  # Turn 1: the contractor
    body = calls(client, timeline)
    waiting = {w["uid"]: w for w in body["waiting"]}
    assert (body["current"]["id"], list(waiting)) == (technician, [LEES, LEAD])
    return timeline, technician, waiting[LEES]["conversation_id"], waiting[LEAD]["conversation_id"]


def test_switching_to_a_call_that_rang_mid_call_then_resuming_the_held_one_with_impatience_in_the_graph(tmp_path):
    with make_client(tmp_path) as client:
        timeline = client.post("/runs", json={"seed": 11}).json()["timeline_id"]
        assert queue(client, timeline) == ((TECHNICIAN, "ringing"), [LEES], [])
        technician = calls(client, timeline)["current"]["id"]
        assert client.post(f"/conversations/{technician}/answer").status_code == 200
        assert play(client, timeline, technician) is None
        contractor = play(client, timeline, technician)  # Turn 1
        assert contractor["action_id"].endswith("act-1")

        # The lead rings mid-call: the trainee is still with the technician, and two callers wait.
        body = calls(client, timeline)
        waiting = {w["uid"]: w for w in body["waiting"]}
        assert (body["current"]["id"], body["current"]["status"], list(waiting)) == (technician, "open", [LEES, LEAD])
        assert waiting[LEAD]["opening_reason"].startswith("The wedding party's reserved rooms are out of service")
        assert (waiting[LEES]["impatience"], waiting[LEES]["since_turn"]) == (1, 0)
        lead = waiting[LEAD]["conversation_id"]

        # Jump straight to the lead: the technician goes on hold, still in the queue.
        switched = client.post(f"/conversations/{lead}/answer")
        assert switched.status_code == 200, switched.text
        assert queue(client, timeline) == ((LEAD, "open"), [LEES], [TECHNICIAN])
        # The held call takes no scripted step until it is resumed.
        held_step = client.post(f"/conversations/{technician}/scripted/next")
        assert (held_step.status_code, held_step.json()["code"]) == (409, "closed")

        assert play(client, timeline, lead) is None
        room_change = play(client, timeline, lead)  # Turn 2, agreed with the lead while the technician holds
        waited = {e["changes"][0]["entity"]: e for e in room_change["cascade"] if e["type"] == CALLER_WAITING}
        assert {uid: e["changes"][0]["after"] for uid, e in waited.items()} == {LEES: 2, TECHNICIAN: 1}
        assert waited[TECHNICIAN]["summary"] == "Maintenance technician kept on hold another 10 min (impatience 1)"

        # Switch back: the lead goes on hold, and the technician's script carries on where it stopped.
        resumed = client.post(f"/conversations/{technician}/resume")
        assert (resumed.status_code, resumed.json()["status"]) == (200, "open")
        assert queue(client, timeline) == ((TECHNICIAN, "open"), [LEES], [LEAD])
        repair = play(client, timeline, technician)  # Turn 3
        assert repair is not None and not repair["ended"]

        # The Lees have now waited three Turns: past a guest's patience, it costs them satisfaction.
        clock = next(e for e in repair["cascade"] if e["type"] == CLOCK_ADVANCED)
        lees_wait = next(e for e in repair["cascade"] if e["type"] == CALLER_WAITING and e["changes"][0]["entity"] == LEES)
        cost = next(e for e in repair["cascade"] if e["cause"] == lees_wait["id"])
        assert (lees_wait["cause"], lees_wait["changes"][0]["after"]) == (clock["id"], 3)
        assert (cost["type"], cost["summary"]) == (
            "satisfaction_changed", "Lee family lost 5 satisfaction: kept waiting on the phone for 30 min"
        )
        assert LEES in repair["highlight"]
        chain = client.get(f"/events/{cost['id']}/explain").json()["chain"]
        assert [e["type"] for e in chain] == [CLOCK_ADVANCED, CALLER_WAITING, "satisfaction_changed"]

        # In the world: each caller's impatience on its entity, and every wait linked to the call that waited.
        world = {e["id"]: e["props"] for e in client.get(f"/timelines/{timeline}/world").json()["entities"]}
        assert {uid: world[uid].get(IMPATIENCE) for uid in (LEES, LEAD, TECHNICIAN)} == {LEES: 3, LEAD: 1, TECHNICIAN: 1}
        engine: Engine = client.app.state.engine
        lees = waiting[LEES]["conversation_id"]
        kept = engine._store.run(lambda tx: sorted(
            (r["turn"], r["who"], r["call"]) for r in tx.execute(
                "MATCH (e:Event {type: $t})-[:KEPT_WAITING]->(c:Conversation), (e)-[:AFFECTED]->(n:Entity), "
                "(e)-[:IN_TURN]->(turn:Turn) RETURN turn.number AS turn, n.uid AS who, c.id AS call",
                {"t": CALLER_WAITING},
            )
        ))
        assert kept == [
            (1, LEES, lees),
            (2, LEES, lees), (2, TECHNICIAN, technician),
            (3, LEES, lees), (3, LEAD, lead),
        ]


def test_an_offer_on_a_held_call_cannot_be_confirmed_from_it_or_another_call_until_it_is_resumed(tmp_path):
    with make_client(tmp_path) as client:
        timeline, technician, lees, lead = on_technician_call_with_the_lead_ringing(client)
        client.post(f"/conversations/{lead}/answer")
        client.post(f"/conversations/{lead}/scripted/next")
        offer = client.post(f"/conversations/{lead}/scripted/next").json()["proposal"]
        assert offer["type"] == "accept_room_change"

        # Switch to the Lees: the lead's call, and its offer, go on hold.
        assert client.post(f"/conversations/{lees}/answer").status_code == 200
        assert queue(client, timeline) == ((LEES, "open"), [], [TECHNICIAN, LEAD])

        from_held = confirm(client, timeline, lead, offer)
        assert from_held.status_code == 409, from_held.text
        assert "held" in from_held.json()["detail"]
        from_other = confirm(client, timeline, lees, offer)
        assert from_other.status_code == 422, from_other.text
        history = client.get(f"/timelines/{timeline}/history").json()
        assert [t["action"]["type"] for t in history["turns"]] == ["call_contractor"]
        assert history["rejected_after"] == []

        # Resumed, the offer stands again and is redeemed exactly once.
        assert client.post(f"/conversations/{lead}/resume").status_code == 200
        accepted = confirm(client, timeline, lead, offer)
        assert (accepted.status_code, accepted.json()["status"]) == (200, "accepted")
        again = confirm(client, timeline, lead, offer)
        assert (again.status_code, again.json()["detail"]) == (409, "This offer has already been redeemed.")


def test_a_switch_during_a_confirmation_in_flight_refuses_it_and_resuming_never_redeems_twice(tmp_path, monkeypatch):
    with make_client(tmp_path) as client:
        timeline, technician, lees, lead = on_technician_call_with_the_lead_ringing(client)
        client.post(f"/conversations/{lead}/answer")
        client.post(f"/conversations/{lead}/scripted/next")
        offer = client.post(f"/conversations/{lead}/scripted/next").json()["proposal"]
        # Hold the confirmation once it has reserved the offer, before its Turn runs.
        pause = Pause(client.app.state.engine, "submit", monkeypatch)
        with ThreadPoolExecutor(1) as pool:
            confirming = pool.submit(confirm, client, timeline, lead, offer)
            assert pause.reached.wait(WAIT)
            # Meanwhile the same card can't be redeemed twice, and the trainee switches to the Lees.
            twice = confirm(client, timeline, lead, offer)
            assert (twice.status_code, twice.json()["detail"]) == (409, "This offer is being redeemed.")
            assert client.post(f"/conversations/{lees}/answer").status_code == 200
            pause.release.set()
            refused = confirming.result(WAIT)
        # The Turn found the call on hold: a request error, nothing recorded, the reservation released unredeemed.
        assert refused.status_code == 409 and "held" in refused.json()["detail"], refused.text
        assert len(client.get(f"/timelines/{timeline}/history").json()["turns"]) == 1

        assert client.post(f"/conversations/{lead}/resume").status_code == 200
        assert confirm(client, timeline, lead, offer).json()["status"] == "accepted"
        assert confirm(client, timeline, lead, offer).status_code == 409
        assert len(client.get(f"/timelines/{timeline}/history").json()["turns"]) == 2


def test_a_held_call_takes_no_lines_and_a_closed_queue_call_cannot_be_held_or_resumed(tmp_path):
    with make_client(tmp_path) as client:
        timeline, technician, lees, lead = on_technician_call_with_the_lead_ringing(client)
        assert client.post(f"/conversations/{technician}/hold").status_code == 200
        assert queue(client, timeline) == ((LEES, "ringing"), [LEAD], [TECHNICIAN])
        said = client.post(f"/conversations/{technician}/say", json={"text": "Hello?"})
        assert said.status_code == 409
        assert client.post(f"/conversations/{technician}/hold").status_code == 409  # already on hold
        assert client.post(f"/conversations/{lees}/resume").status_code == 409  # ringing, not held
        assert client.post("/conversations/nope/resume").status_code == 404
        # A held call can be hung up from the queue; its offers go with it.
        closed = client.post(f"/conversations/{technician}/close")
        assert (closed.status_code, closed.json()["status"]) == (200, "closed")
        assert client.post(f"/conversations/{technician}/resume").status_code == 409
        assert queue(client, timeline) == ((LEES, "ringing"), [LEAD], [])


def test_a_pending_read_back_survives_a_hold_and_a_spoken_yes_after_resuming_commits_it_once(tmp_path):
    """Live mode: the lead's read-back is pending when the trainee switches away. A reply sent to the held call is
    refused; after resuming, the trainee's yes commits the read-back's own offer, once, and its card is then spent."""
    provider = Judged(verdicts=[by_read_back, by_read_back])
    app = create_app(tmp_path / "live.rl", provider=provider, speech=Speech())
    with TestClient(app) as client:
        timeline = client.post("/runs", json={"seed": 1}).json()["timeline_id"]
        lead = client.post(f"/timelines/{timeline}/conversations", json={"character": LEAD})
        assert lead.status_code == 201, lead.text  # nothing is open: the Turn-0 callers ring and wait meanwhile
        lead = lead.json()["id"]
        provider.replies.insert(0, meal())
        unsure = client.post(f"/conversations/{lead}/say", json={"text": "Dinner's on us.", "commit": "implicit"}).json()
        assert (unsure["reply"], unsure["commitment"]["verdict"]) == (CLARIFY_MEAL, "unsure")
        card = unsure["proposal"]

        technician = calls(client, timeline)["waiting"][0]
        assert technician["uid"] == TECHNICIAN
        assert client.post(f"/conversations/{technician['conversation_id']}/answer").status_code == 200
        refused = client.post(f"/conversations/{lead}/say", json={"text": "Yes, that's right.", "commit": "implicit"})
        assert refused.status_code == 409
        assert confirm(client, timeline, lead, card).status_code == 409

        assert client.post(f"/conversations/{lead}/resume").status_code == 200
        yes = client.post(f"/conversations/{lead}/say", json={"text": "Yes, that's right.", "commit": "implicit"})
        assert yes.status_code == 200, yes.text
        assert (yes.json()["commitment"]["verdict"], yes.json()["commitment"]["result"]["status"]) == (
            "committed", "accepted",
        )
        assert commitments.READ_BACK in provider.judged[-1][1]
        spent = confirm(client, timeline, lead, card)
        assert (spent.status_code, spent.json()["detail"]) == (409, "This offer has already been redeemed.")
        turns = client.get(f"/timelines/{timeline}/history").json()["turns"]
        assert [t["action"]["type"] for t in turns] == ["compensate_guest"]
        # The technician waited on hold through that Turn.
        assert any(e["type"] == CALLER_WAITING and e["changes"][0]["entity"] == TECHNICIAN for e in turns[0]["cascade"])


def test_two_switches_racing_leave_exactly_one_call_open(tmp_path):
    with make_client(tmp_path) as client:
        timeline, technician, lees, lead = on_technician_call_with_the_lead_ringing(client)
        start = threading.Barrier(2)

        def answer(conversation):
            start.wait(WAIT)
            return client.post(f"/conversations/{conversation}/answer").status_code

        with ThreadPoolExecutor(2) as pool:
            codes = list(pool.map(answer, [lees, lead]))

        assert codes == [200, 200]
        body = calls(client, timeline)
        # Whichever landed last is open; the other two (the technician among them) are on hold.
        assert body["current"]["status"] == "open" and body["current"]["character"] in (LEES, LEAD)
        assert sorted(h["uid"] for h in body["held"]) == sorted({TECHNICIAN, LEES, LEAD} - {body["current"]["character"]})
        assert body["waiting"] == []
