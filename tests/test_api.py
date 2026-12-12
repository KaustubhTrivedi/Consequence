"""HTTP API smoke test: a thin adapter over the Engine."""

from dataclasses import replace

from fastapi.testclient import TestClient

from consequence import api
from consequence.api import create_app
from consequence.offers import Offer
from consequence.scenario import ScriptedExchange
from consequence.scenarios.hotel import HOTEL
from consequence.scenarios.pulsemetrics import PULSEMETRICS
from idling import IDLE_ACTIONS, PATIENT_HOTEL


def test_scenario_list_describes_the_hotel_demo_and_the_pulsemetrics_flagship(tmp_path):
    with TestClient(create_app(tmp_path / "scenarios.rl")) as client:
        response = client.get("/scenarios")
        assert response.status_code == 200
        assert response.json() == [
            {
                "name": "hotel-crisis",
                "title": "Hotel Crisis",
                "description": HOTEL.description,
                "estimated_minutes": 1,
                "flagship": False,
            },
            {
                "name": "pulsemetrics",
                "title": "PulseMetrics: Tuesday, 2:14 PM",
                "description": PULSEMETRICS.description,
                "estimated_minutes": 4.5,
                "flagship": True,
            },
        ]


def test_a_pulsemetrics_run_starts_with_priya_ringing_and_the_beat_clock_at_2_14(tmp_path):
    with TestClient(create_app(tmp_path / "pulse.rl")) as client:
        started = client.post("/runs", json={"scenario": "pulsemetrics"})
        assert started.status_code == 201
        timeline = started.json()["timeline_id"]
        status = client.get(f"/timelines/{timeline}").json()
        assert (status["scenario_name"], status["clock_step"]) == ("pulsemetrics", 0)
        calls = client.get(f"/timelines/{timeline}/calls").json()
        assert calls["current"]["character"] == "priya"
        world = client.get(f"/timelines/{timeline}/world").json()
        incident = next(e for e in world["entities"] if e["id"] == "inc_pulse_01")
        assert (incident["props"]["clock"], incident["props"]["real_eta_min"]) == ("2:14 PM", 25)
        moved = client.post(f"/timelines/{timeline}/actions", json={"type": "advance_clock", "params": {}})
        assert moved.json()["status"] == "accepted"
        assert client.get(f"/timelines/{timeline}/calls").json()["current"]["character"] == "devon"


def test_selected_scenario_owns_its_runs_branches_and_calls_after_restart(tmp_path, monkeypatch):
    second = replace(
        HOTEL,
        name="alternate-scenario",
        title="Alternate Scenario",
        description="A different briefing.",
        flagship=True,
        estimated_minutes=4.5,
        clock_step=3,
        characters=tuple(
            replace(
                c,
                name=f"Alternate {c.name}",
                script=(ScriptedExchange("Go ahead.", "Alternate scenario reporting in."),),
            )
            for c in HOTEL.characters
        ),
    )
    monkeypatch.setattr(api, "registered_scenarios", lambda: (second, HOTEL))
    path = tmp_path / "multiple-scenarios.rl"

    with TestClient(create_app(path)) as client:
        assert client.get("/scenarios").json()[0] == {
            "name": second.name,
            "title": second.title,
            "description": second.description,
            "estimated_minutes": 4.5,
            "flagship": True,
        }
        assert client.post("/runs", json={"scenario": "unknown"}).status_code == 422
        assert client.get("/characters").json()[0]["name"] == HOTEL.characters[0].name
        assert client.get("/characters", params={"scenario": second.name}).json()[0]["name"] == second.characters[0].name
        default = client.post("/runs", json={}).json()
        assert client.get(f"/timelines/{default['timeline_id']}").json()["scenario_name"] == HOTEL.name
        chosen = client.post("/runs", json={"scenario": second.name}).json()
        assert default["run_id"] == "run-1"
        assert chosen["run_id"] == "run-2"

    with TestClient(create_app(path)) as client:
        hotel = client.get(f"/timelines/{default['timeline_id']}").json()
        assert (hotel["scenario_name"], hotel["clock_step"]) == (HOTEL.name, HOTEL.clock_step)
        url = f"/timelines/{chosen['timeline_id']}"
        status = client.get(url).json()
        assert (status["scenario_name"], status["scenario"], status["clock_step"]) == (second.name, second.title, 3)
        call = client.get(f"{url}/calls").json()["current"]["id"]
        assert client.post(f"/conversations/{call}/answer").status_code == 200
        step = client.post(f"/conversations/{call}/scripted/next")
        assert step.status_code == 200
        assert "Alternate scenario reporting in." in step.text
        turn = client.post(f"{url}/actions", json=IDLE_ACTIONS[0]).json()
        assert (turn["status"], turn["sim_time"]) == ("accepted", 3)
        branch = client.post(f"{url}/fork", json={"at_turn": 0}).json()["timeline_id"]
        assert client.get(f"/timelines/{branch}").json()["scenario_name"] == second.name

    # A Run whose Scenario this server no longer registers says so, rather than blaming the request.
    monkeypatch.setattr(api, "registered_scenarios", lambda: (HOTEL,))
    with TestClient(create_app(path)) as client:
        gone = client.get(f"/timelines/{chosen['timeline_id']}")
        assert gone.status_code == 409
        assert second.name in gone.json()["detail"]
        assert client.get(f"/timelines/{default['timeline_id']}").status_code == 200


def test_start_a_run_and_fetch_its_world(tmp_path):
    with TestClient(create_app(tmp_path / "api.rl")) as client:
        started = client.post("/runs", json={"seed": 1})
        assert started.status_code == 201
        timeline_id = started.json()["timeline_id"]

        world = client.get(f"/timelines/{timeline_id}/world")
        assert world.status_code == 200
        body = world.json()
        assert body["turn"] == 0
        assert len(body["entities"]) == 25
        assert {"id": "room-203", "label": "Room"}.items() <= next(
            e for e in body["entities"] if e["id"] == "room-203"
        ).items()

        assert client.get("/timelines/run-404-t1/world").status_code == 404


def test_submit_a_suggested_action_and_see_its_cascade(tmp_path):
    with TestClient(create_app(tmp_path / "api-submit.rl")) as client:
        timeline_id = client.post("/runs", json={"seed": 1}).json()["timeline_id"]

        suggestions = client.get(f"/timelines/{timeline_id}/suggestions").json()
        lee_to_303 = next(s for s in suggestions if s["label"] == "Move Lee family to Room 303")
        assert lee_to_303["type"] == "relocate_guest"

        response = client.post(
            f"/timelines/{timeline_id}/actions",
            json={"type": lee_to_303["type"], "params": lee_to_303["params"], "input_text": "move the Lees"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "accepted"
        assert body["turn"] == 1
        assert [e["type"] for e in body["cascade"][:3]] == [
            "guest_relocated", "satisfaction_changed", "reputation_changed",
        ]
        assert body["cascade"][1]["changes"][0] | {"kind": "set"} == {
            "kind": "set", "entity": "guest-lee", "property": "satisfaction",
            "before": 70, "after": 60, "relationship_id": None,
        }
        assert "guest-lee" in body["highlight"] and "room-303" in body["highlight"]

        world = client.get(f"/timelines/{timeline_id}/world").json()
        assert world["turn"] == body["turn"]
        assert next(e for e in world["entities"] if e["id"] == "guest-lee")["props"]["satisfaction"] == 60

        missing = {"type": "relocate_guest", "params": {"guest": "guest-lee", "room": "room-501"}}
        assert client.post("/timelines/run-404-t1/actions", json=missing).status_code == 404
        assert client.get("/timelines/run-404-t1/suggestions").status_code == 404


def test_a_rejected_action_is_a_normal_result_and_changes_nothing(tmp_path):
    with TestClient(create_app(tmp_path / "api-reject.rl")) as client:
        timeline_id = client.post("/runs", json={"seed": 1}).json()["timeline_id"]
        before = client.get(f"/timelines/{timeline_id}/world").json()
        url = f"/timelines/{timeline_id}/actions"

        flooded = client.post(url, json={"type": "relocate_guest", "params": {"guest": "guest-lee", "room": "room-201"}})
        assert flooded.status_code == 200
        assert flooded.json() == {
            "status": "rejected",
            "action_id": f"{timeline_id}-rej-1",
            "reasons": ["Room 201 is out of service"],
            "actor": "participant",
        }
        unknown = client.post(url, json={"type": "nope"})
        assert (unknown.status_code, unknown.json()["status"]) == (200, "rejected")
        bad_params = client.post(url, json={"type": "relocate_guest", "params": {"guest": 1}})
        assert (bad_params.status_code, bad_params.json()["status"]) == (200, "rejected")

        assert client.get(f"/timelines/{timeline_id}/world").json() == before


def test_history_and_explain_describe_what_happened_and_why(tmp_path):
    with TestClient(create_app(tmp_path / "api-history.rl")) as client:
        timeline_id = client.post("/runs", json={"seed": 1}).json()["timeline_id"]
        url = f"/timelines/{timeline_id}/actions"
        client.post(url, json={"type": "relocate_guest", "params": {"guest": "guest-lee", "room": "room-201"}})
        client.post(
            url,
            json={"type": "relocate_guest", "params": {"guest": "guest-lee", "room": "room-303"}, "input_text": "move the Lees"},
        )

        history = client.get(f"/timelines/{timeline_id}/history")
        assert history.status_code == 200
        [turn] = history.json()["turns"]
        assert turn["number"] == 1
        assert turn["action"]["params"] == {"guest": "guest-lee", "room": "room-303"}
        assert turn["action"]["input_text"] == "move the Lees"
        assert [r["reasons"] for r in turn["rejected_before"]] == [["Room 201 is out of service"]]
        assert [e["type"] for e in turn["cascade"][:3]] == ["guest_relocated", "satisfaction_changed", "reputation_changed"]

        explained = client.get(f"/events/{turn['cascade'][2]['id']}/explain")
        assert explained.status_code == 200
        body = explained.json()
        assert body["action"]["type"] == "relocate_guest"
        assert [s["type"] for s in body["chain"]] == ["guest_relocated", "satisfaction_changed", "reputation_changed"]
        assert "guest-lee" in body["highlight"]

        assert client.get("/timelines/run-404-t1/history").status_code == 404
        assert client.get("/events/run-404-t1-ev-1/explain").status_code == 404


def test_a_timeline_reports_its_clock_and_refuses_actions_once_it_has_ended(tmp_path):
    with TestClient(create_app(tmp_path / "api-clock.rl")) as client:
        timeline_id = client.post("/runs", json={"seed": 1}).json()["timeline_id"]
        assert client.get(f"/timelines/{timeline_id}").json() == {
            "timeline_id": timeline_id, "status": "active", "sim_time": 0, "turn": 0,
            "turn_cap": 8, "turns_remaining": 8, "end_reason": None, "run_id": "run-1",
            "scenario": "Hotel Crisis", "scenario_name": "hotel-crisis", "clock_step": 10,
        }
        url = f"/timelines/{timeline_id}/actions"
        bodies = [
            client.post(url, json=action).json()
            for action in IDLE_ACTIONS
        ]

        assert [(b["sim_time"], b["ended"]) for b in bodies] == [
            (10, False), (20, False), (30, False), (40, False), (50, False), (60, True),
        ]
        assert bodies[-1]["end_reason"] == "The VIP wedding party arrived at T+60 min"
        assert client.get(f"/timelines/{timeline_id}").json() == {
            "timeline_id": timeline_id, "status": "ended", "sim_time": 60, "turn": 6,
            "turn_cap": 8, "turns_remaining": 0, "end_reason": "The VIP wedding party arrived at T+60 min", "run_id": "run-1",
            "scenario": "Hotel Crisis", "scenario_name": "hotel-crisis", "clock_step": 10,
        }
        ended = client.post(url, json={"type": "override_policy", "params": {"policy": "policy-no-refunds"}})
        assert ended.status_code == 409
        assert "ended" in ended.json()["detail"]
        assert client.get("/timelines/run-404-t1").status_code == 404


def test_chance_outcomes_are_in_the_history_json(tmp_path):
    with TestClient(create_app(tmp_path / "api-chance.rl", scenario=PATIENT_HOTEL)) as client:
        timeline_id = client.post("/runs", json={"seed": 1}).json()["timeline_id"]
        for action in IDLE_ACTIONS[:6]:
            client.post(
                f"/timelines/{timeline_id}/actions",
                json=action,
            )

        events = [e for t in client.get(f"/timelines/{timeline_id}/history").json()["turns"] for e in t["cascade"]]

        [first, _] = [e for e in events if e["type"] == "bad_review_posted"]
        assert (first["chance"][0]["label"], first["chance"][0]["probability"], first["chance"][0]["happened"]) == (
            "Wedding guest posts a bad review", 0.3, True,
        )
        assert round(first["chance"][0]["roll"], 4) == 0.2016
        assert all(e["chance"] == [] for e in events if e["type"] == "clock_advanced")


def test_fork_a_timeline_and_read_the_run_tree(tmp_path):
    with TestClient(create_app(tmp_path / "api-fork.rl")) as client:
        main = client.post("/runs", json={"seed": 1}).json()["timeline_id"]
        lee_to_303 = {"type": "relocate_guest", "params": {"guest": "guest-lee", "room": "room-303"}}
        idle = IDLE_ACTIONS[0]
        client.post(f"/timelines/{main}/actions", json=idle)
        client.post(f"/timelines/{main}/actions", json=lee_to_303)

        forked = client.post(f"/timelines/{main}/fork", json={"at_turn": 1})
        assert forked.status_code == 201
        assert forked.json() == {"run_id": "run-1", "timeline_id": "run-1-t2", "parent_id": main, "at_turn": 1}
        branch = forked.json()["timeline_id"]

        assert client.get(f"/timelines/{branch}").json()["run_id"] == "run-1"
        world = client.get(f"/timelines/{branch}/world").json()
        assert next(e for e in world["entities"] if e["id"] == "guest-lee")["props"]["satisfaction"] == 65
        played = client.post(f"/timelines/{branch}/actions", json=IDLE_ACTIONS[1]).json()
        assert (played["turn"], played["sim_time"]) == (2, 20)
        assert [t["number"] for t in client.get(f"/timelines/{branch}/history").json()["turns"]] == [1, 2]

        tree = client.get("/runs/run-1")
        assert tree.status_code == 200
        assert tree.json() == {
            "run_id": "run-1", "scenario": "hotel-crisis", "seed": 1,
            "timelines": [
                {"id": main, "name": "Main", "parent_id": None, "fork_turn": None, "status": "active", "turn": 2, "end_reason": None},
                {"id": branch, "name": "Branch 1", "parent_id": main, "fork_turn": 1, "status": "active", "turn": 2, "end_reason": None},
            ],
        }

        assert client.post(f"/timelines/{main}/fork", json={"at_turn": 9}).status_code == 422
        assert client.post("/timelines/run-404-t1/fork", json={"at_turn": 0}).status_code == 404
        assert client.get("/runs/run-404").status_code == 404


def test_score_is_provisional_while_playing_then_final_with_evidence(tmp_path):
    with TestClient(create_app(tmp_path / "api-score.rl", scenario=PATIENT_HOTEL)) as client:
        timeline_id = client.post("/runs", json={"seed": 1}).json()["timeline_id"]
        url = f"/timelines/{timeline_id}/actions"

        provisional = client.get(f"/timelines/{timeline_id}/score")
        assert provisional.status_code == 200
        assert (provisional.json()["provisional"], provisional.json()["total"], provisional.json()["max"]) == (True, 72, 100)

        for action in IDLE_ACTIONS:
            client.post(url, json=action)

        final = client.get(f"/timelines/{timeline_id}/score").json()
        assert (final["provisional"], final["total"], final["max"]) == (False, 56, 100)
        assert [line["objective"] for line in final["lines"]] == [
            "VIP experience", "Fair treatment of displaced guests", "Budget discipline", "Staff wellbeing", "Reputation",
        ]
        vip = final["lines"][0]
        assert (vip["points"], vip["max"]) == (14, 30)
        assert vip["evidence"] == ["run-1-t1-ev-33", "run-1-t1-ev-34", "run-1-t1-ev-35"]
        assert vip["highlight"] == ["guest-vip-lead", "guest-vip-2", "guest-vip-3"]
        assert client.get(f"/timelines/{timeline_id}/score").json() == final

        assert client.get("/timelines/run-404-t1/score").status_code == 404


def test_compare_two_branches_score_first_then_the_graph(tmp_path):
    with TestClient(create_app(tmp_path / "api-compare.rl", scenario=PATIENT_HOTEL)) as client:
        main = client.post("/runs", json={"seed": 1}).json()["timeline_id"]
        lee = {"type": "relocate_guest", "params": {"guest": "guest-lee", "room": "room-303"}}
        client.post(f"/timelines/{main}/actions", json=IDLE_ACTIONS[0])
        client.post(f"/timelines/{main}/actions", json=IDLE_ACTIONS[1])
        branch = client.post(f"/timelines/{main}/fork", json={"at_turn": 1}).json()["timeline_id"]
        client.post(f"/timelines/{branch}/actions", json=lee)

        response = client.get("/compare", params={"a": main, "b": branch})

        assert response.status_code == 200
        body = response.json()
        assert (body["a"], body["b"], body["run_id"], body["shared_turn"]) == (main, branch, "run-1", 1)
        assert body["score"]["provisional"] is True
        assert (body["score"]["total_a"], body["score"]["total_b"], body["score"]["delta"]) == (65, 71, 6)
        assert body["score"]["lines"][1] == {
            "objective": "Fair treatment of displaced guests", "a": 0, "b": 6, "delta": 6, "max": 25,
        }
        assert [e["id"] for e in body["entities"]] == [
            "guest-lee", "room-203", "room-303", "staff-housekeeper",
        ]
        assert body["entities"][0]["properties"] == [{"property": "satisfaction", "a": 60, "b": 55}]
        assert body["events_b"][0]["type"] == "guest_relocated"
        assert "guest-lee" in body["highlight_a"] and "guest-lee" in body["highlight_b"]

        other = client.post("/runs", json={"seed": 1}).json()["timeline_id"]
        assert client.get("/compare", params={"a": main, "b": other}).status_code == 422
        assert client.get("/compare", params={"a": main, "b": "run-404-t1"}).status_code == 404
        assert client.get("/compare", params={"a": main}).status_code == 422


def test_a_character_submits_with_an_actor_and_history_and_explain_name_it(tmp_path):
    with TestClient(create_app(tmp_path / "api-actor.rl")) as client:
        timeline_id = client.post("/runs", json={"seed": 1}).json()["timeline_id"]
        # Decline the Turn-0 calls (the technician, then the Lee family), so the line is free for the lead.
        while (ringing := client.get(f"/timelines/{timeline_id}/conversation").json()) is not None:
            assert client.post(f"/conversations/{ringing['id']}/decline").status_code == 200
        url = f"/timelines/{timeline_id}/actions"
        change = {"type": "accept_room_change", "params": {"reservation": "res-202", "room": "room-303"}}

        refused = client.post(url, json=change).json()
        assert refused["status"] == "rejected"
        assert (refused["actor"], refused["reasons"]) == ("participant", ["the Participant may not accept_room_change"])

        # A Character acts only on a Proposal offered in a call with it.
        call = client.post(f"/timelines/{timeline_id}/conversations", json={"character": "guest-vip-lead"}).json()
        [offer_id] = client.app.state.offers.publish(
            call["id"], timeline_id, [Offer(change["type"], change["params"], "guest-vip-lead")], 0
        )
        accepted = client.post(
            url, json={**change, "actor": "guest-vip-lead", "conversation_id": call["id"], "offer_id": offer_id}
        )
        assert accepted.status_code == 200
        body = accepted.json()
        assert (body["status"], body["actor"], body["turn"]) == ("accepted", "guest-vip-lead", 1)
        assert body["cascade"][0]["type"] == "room_change_accepted"
        assert {"res-202", "room-303"} <= set(body["highlight"])

        history = client.get(f"/timelines/{timeline_id}/history").json()
        [turn] = history["turns"]
        assert turn["action"]["actor"] == "guest-vip-lead"
        assert [r["actor"] for r in turn["rejected_before"]] == ["participant"]

        explained = client.get(f"/events/{body['cascade'][0]['id']}/explain").json()
        assert explained["action"]["actor"] == "guest-vip-lead"

        assert all(s["type"] != "accept_room_change" for s in client.get(f"/timelines/{timeline_id}/suggestions").json())
