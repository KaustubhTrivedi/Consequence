"""HTTP API smoke test: a thin adapter over the Engine."""

from fastapi.testclient import TestClient

from consequence.api import create_app


def test_start_a_run_and_fetch_its_world(tmp_path):
    with TestClient(create_app(tmp_path / "api.rl")) as client:
        started = client.post("/runs", json={"seed": 1})
        assert started.status_code == 201
        timeline_id = started.json()["timeline_id"]

        world = client.get(f"/timelines/{timeline_id}/world")
        assert world.status_code == 200
        body = world.json()
        assert len(body["entities"]) == 25
        assert {"id": "room-203", "label": "Room"}.items() <= next(
            e for e in body["entities"] if e["id"] == "room-203"
        ).items()

        assert client.get("/timelines/run-404-t1/world").status_code == 404
