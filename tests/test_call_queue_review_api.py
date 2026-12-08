"""Regressions from the call-queue review (grok/call-queue), through the HTTP API.

- A switch between a scripted exchange and its confirmation never loses the agreement: it is offered again on resume,
  once, whichever gap the switch landed in.
- A stale Decline of a call answered meanwhile leaves that call's offers alone.
- A ringing call whose trigger changed while it rang says the reason that holds now, and its new key is spent.
- A spoken yes in flight across a switch away and back is refused; a fresh yes after resuming commits it once.
"""

from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from consequence.api import create_app
from consequence.engine import Engine
from idling import IDLE_ACTIONS
from test_call_queue_api import LEES, TECHNICIAN, calls, make_client, on_technician_call_with_the_lead_ringing, queue
from test_implicit_commitments_api import LEAD, Judged, Speech, by_read_back, meal
from test_offer_races_api import WAIT, Pause
from test_scripted_api import _shift_at_housekeeping, confirm

ROOM_CHANGE = "accept_room_change"


def turns(client, timeline):
    return [t["action"]["type"] for t in client.get(f"/timelines/{timeline}/history").json()["turns"]]


def lead_offer_line(client, conversation):
    return client.get(f"/conversations/{conversation}").json()["transcript"][-1].get("agreement")


def resume_and_recover(client, timeline, lead):
    """Resume the lead, press Next: the unconfirmed room change is offered again, and confirming it books the suite."""
    assert client.post(f"/conversations/{lead}/resume").status_code == 200
    again = client.post(f"/conversations/{lead}/scripted/next")
    assert again.status_code == 200, again.text
    body = again.json()
    assert (body["repeated"], body["proposal"]["type"], body["remaining"]) == (True, ROOM_CHANGE, 0)
    accepted = confirm(client, timeline, lead, body["proposal"])
    assert (accepted.status_code, accepted.json()["status"]) == (200, "accepted"), accepted.text
    assert lead_offer_line(client, lead) == "agreed"
    # Carried out once: the script is now done, and the room change is one Turn.
    done = client.post(f"/conversations/{lead}/scripted/next")
    assert (done.status_code, done.json()["code"]) == (409, "exhausted")
    assert turns(client, timeline).count(ROOM_CHANGE) == 1


def test_a_switch_between_the_scripted_exchange_and_its_offer_keeps_the_agreement_for_resume(tmp_path, monkeypatch):
    """Gap 1: the exchange is saved, then the trainee switches away before its offer is published."""
    with make_client(tmp_path) as client:
        timeline, technician, lees, lead = on_technician_call_with_the_lead_ringing(client)
        client.post(f"/conversations/{lead}/answer")
        assert client.post(f"/conversations/{lead}/scripted/next").json()["proposal"] is None
        engine: Engine = client.app.state.engine
        pause = Pause(engine, "while_open", monkeypatch)
        with ThreadPoolExecutor(1) as pool:
            playing = pool.submit(client.post, f"/conversations/{lead}/scripted/next")
            assert pause.reached.wait(WAIT)
            assert client.post(f"/conversations/{lees}/answer").status_code == 200  # the lead goes on hold
            pause.release.set()
            step = playing.result(WAIT)
        assert step.status_code == 200
        assert (step.json()["proposal"], step.json()["agreement_not_offered"]) == (None, True)
        assert lead_offer_line(client, lead) == "offered"

        resume_and_recover(client, timeline, lead)


def test_a_switch_between_the_offer_and_its_confirmation_keeps_the_agreement_for_resume(tmp_path):
    """Gap 2: the offer is published, the trainee switches away, and the confirmation sent for it is refused."""
    with make_client(tmp_path) as client:
        timeline, technician, lees, lead = on_technician_call_with_the_lead_ringing(client)
        client.post(f"/conversations/{lead}/answer")
        client.post(f"/conversations/{lead}/scripted/next")
        offer = client.post(f"/conversations/{lead}/scripted/next").json()["proposal"]
        assert client.post(f"/conversations/{lees}/answer").status_code == 200
        assert confirm(client, timeline, lead, offer).status_code == 409

        resume_and_recover(client, timeline, lead)
        # The card from before the switch is spent too: its offer was replaced when the agreement was offered again.
        assert confirm(client, timeline, lead, offer).status_code in (409, 422)
        assert turns(client, timeline).count(ROOM_CHANGE) == 1


def test_offering_a_scripted_agreement_again_never_races_a_confirmation_in_flight(tmp_path, monkeypatch):
    with make_client(tmp_path) as client:
        timeline, technician, lees, lead = on_technician_call_with_the_lead_ringing(client)
        client.post(f"/conversations/{lead}/answer")
        client.post(f"/conversations/{lead}/scripted/next")
        offer = client.post(f"/conversations/{lead}/scripted/next").json()["proposal"]
        pause = Pause(client.app.state.engine, "submit", monkeypatch)
        with ThreadPoolExecutor(1) as pool:
            confirming = pool.submit(confirm, client, timeline, lead, offer)
            assert pause.reached.wait(WAIT)
            racing = client.post(f"/conversations/{lead}/scripted/next")
            assert (racing.status_code, racing.json()["detail"]) == (409, "This offer is being redeemed.")
            pause.release.set()
            assert confirming.result(WAIT).json()["status"] == "accepted"
        # Settled as agreed: nothing is offered again, and the script has ended.
        done = client.post(f"/conversations/{lead}/scripted/next")
        assert (done.status_code, done.json()["code"]) == (409, "exhausted")
        assert turns(client, timeline).count(ROOM_CHANGE) == 1


def test_a_stale_decline_leaves_the_offers_of_a_call_answered_meanwhile(tmp_path):
    with make_client(tmp_path) as client:
        timeline, technician, lees, lead = on_technician_call_with_the_lead_ringing(client)
        assert client.post(f"/conversations/{lead}/answer").status_code == 200
        # A view that still showed the lead ringing declines it: refused, the call is open.
        stale = client.post(f"/conversations/{lead}/decline")
        assert stale.status_code == 409

        client.post(f"/conversations/{lead}/scripted/next")
        step = client.post(f"/conversations/{lead}/scripted/next").json()
        assert step["agreement_not_offered"] is False
        assert step["proposal"]["type"] == ROOM_CHANGE
        assert confirm(client, timeline, lead, step["proposal"]).json()["status"] == "accepted"


def test_a_decline_that_commits_still_retires_the_calls_offers(tmp_path):
    with make_client(tmp_path) as client:
        timeline, technician, lees, lead = on_technician_call_with_the_lead_ringing(client)
        assert client.post(f"/conversations/{lees}/decline").status_code == 200
        assert client.app.state.offers.publish(lees, timeline, [], 99) is None  # retired: nothing lands late


def test_a_ringing_housekeeper_says_the_desk_wait_once_check_in_starts_and_does_not_ring_twice(tmp_path):
    with make_client(tmp_path) as client:
        timeline, housekeeper = _shift_at_housekeeping(client)
        rang = client.get(f"/conversations/{housekeeper}").json()
        assert "due in ten minutes" in rang["opening_reason"]

        # Nobody answers; a Turn passes and the party arrives to an unprepared suite.
        meal = IDLE_ACTIONS[-1]
        assert client.post(f"/timelines/{timeline}/actions", json=meal).json()["status"] == "accepted"

        now = calls(client, timeline)["current"]
        assert (now["id"], now["status"]) == (housekeeper, "ringing")
        assert "waiting at the desk" in now["opening_reason"]
        assert "due in ten minutes" not in now["opening_reason"]
        # Declining it doesn't ring the same housekeeper again at once with the reason she already gave.
        assert client.post(f"/conversations/{housekeeper}/decline").status_code == 200
        body = calls(client, timeline)
        assert all(c["uid"] != "staff-housekeeper" for c in body["waiting"])
        assert body["current"] is None or body["current"]["character"] != "staff-housekeeper"


def test_a_spoken_yes_in_flight_across_a_switch_away_and_back_is_refused_and_a_fresh_yes_commits_once(tmp_path):
    provider = Judged(verdicts=[by_read_back, by_read_back, by_read_back])
    with TestClient(create_app(tmp_path / "live.rl", provider=provider, speech=Speech())) as client:
        timeline = client.post("/runs", json={"seed": 1}).json()["timeline_id"]
        lead = client.post(f"/timelines/{timeline}/conversations", json={"character": LEAD}).json()["id"]
        provider.replies.insert(0, meal())
        say = lambda text: client.post(f"/conversations/{lead}/say", json={"text": text, "commit": "implicit"})  # noqa: E731
        assert say("Dinner's on us.").json()["commitment"]["verdict"] == "unsure"
        technician = calls(client, timeline)["waiting"][0]["conversation_id"]
        engine: Engine = client.app.state.engine

        def away_and_back():
            # While the judge weighs the yes, the trainee switches to the technician and back to the lead.
            engine.answer_conversation(technician)
            engine.resume_conversation(lead)

        provider.during_judge = away_and_back
        refused = say("Yes, that's right.")
        assert refused.status_code == 409, refused.text
        assert turns(client, timeline) == []
        assert queue(client, timeline) == ((LEAD, "open"), [LEES], [TECHNICIAN])

        fresh = say("Yes, that's right.")
        assert fresh.status_code == 200, fresh.text
        assert fresh.json()["commitment"]["result"]["status"] == "accepted"
        assert turns(client, timeline) == ["compensate_guest"]
