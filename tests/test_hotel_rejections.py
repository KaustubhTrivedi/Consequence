"""Hotel Scenario, through the Engine seam: the world refuses impossible relocations."""

import pytest

from consequence.engine import Accepted, Engine, Rejected
from consequence.graph_store import GraphStore
from consequence.scenarios.hotel import HOTEL


@pytest.fixture
def game(tmp_path):
    store = GraphStore(tmp_path / "hotel-reject.rl")
    engine = Engine(store, HOTEL)
    yield engine, engine.start_run(seed=1).timeline_id
    store.close()


@pytest.mark.parametrize(
    ("guest", "room", "reasons"),
    [
        ("guest-lee", "room-201", ["Room 201 is out of service"]),
        ("guest-lee", "room-301", ["Room 301 is occupied"]),
        ("guest-lee", "room-202", ["Room 202 is out of service", "Room 202 is reserved for another guest"]),
        ("guest-okafor", "room-203", ["Room 203 is out of service", "Room 203 is occupied",
                                       "Room 203 is reserved for another guest"]),
        ("guest-lee", "room-999", ["there is no room room-999"]),
        ("guest-nobody", "room-303", ["there is no guest guest-nobody"]),
        ("guest-nobody", "room-999", ["there is no guest guest-nobody", "there is no room room-999"]),
        ("room-303", "room-303", ["there is no guest room-303"]),
        ("guest-vip-lead", "room-303", ["Wedding party lead is not staying in any room"]),
    ],
)
def test_impossible_relocations_are_rejected_with_every_reason_and_change_nothing(game, guest, room, reasons):
    engine, timeline = game
    before = engine.world_view(timeline)

    result = engine.submit(timeline, "relocate_guest", {"guest": guest, "room": room})

    assert isinstance(result, Rejected)
    assert result.reasons == reasons
    assert engine.world_view(timeline) == before


def test_a_possible_relocation_is_still_accepted_after_a_rejection(game):
    engine, timeline = game
    assert isinstance(engine.submit(timeline, "relocate_guest", {"guest": "guest-lee", "room": "room-201"}), Rejected)

    result = engine.submit(timeline, "relocate_guest", {"guest": "guest-lee", "room": "room-303"})

    assert isinstance(result, Accepted) and result.turn == 1
