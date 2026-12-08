"""The seeded opening world that the frontend's judge-mode tests read (tests/fixtures/hotel-opening-world.json)
must be the one the API serves for a fresh Run, with the technician's burst-pipe call ringing.

If the Hotel Scenario's opening world changes on purpose, regenerate the fixture from a fresh Run's
`GET /timelines/{id}/world` and `GET /timelines/{id}/calls`, entities and relationships sorted by id.
"""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from consequence.api import create_app

FIXTURE = Path(__file__).parent / "fixtures" / "hotel-opening-world.json"


def test_the_judge_fixture_is_the_seeded_opening_world(tmp_path):
    with TestClient(create_app(tmp_path / "fixture.rl")) as client:
        timeline_id = client.post("/runs", json={"seed": 1}).json()["timeline_id"]
        world = client.get(f"/timelines/{timeline_id}/world").json()
        current = client.get(f"/timelines/{timeline_id}/calls").json()["current"]

    world["entities"].sort(key=lambda e: e["id"])
    world["relationships"].sort(key=lambda r: r["id"])
    assert json.loads(FIXTURE.read_text()) == {
        "world": world,
        "opening_call": {"id": current["id"], "character": current["character"], "status": current["status"]},
    }
