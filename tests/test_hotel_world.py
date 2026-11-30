"""Hotel Scenario, through the Engine seam: the crisis as the Participant first sees it."""

import pytest

from consequence.engine import Engine
from consequence.graph_store import GraphStore
from consequence.scenarios.hotel import HOTEL


@pytest.fixture
def world(tmp_path):
    store = GraphStore(tmp_path / "hotel.rl")
    engine = Engine(store, HOTEL)
    view = engine.world_view(engine.start_run(seed=1).timeline_id)
    store.close()
    return view


def entities(world, label):
    return {e.id: e.props for e in world.entities if e.label == label}


def links(world, rel_type):
    return {(r.source, r.target) for r in world.relationships if r.type == rel_type}


def test_floor_two_is_flooded_and_out_of_service(world):
    rooms = entities(world, "Room")
    flooded = sorted(uid for uid, p in rooms.items() if p["flooded"])
    assert flooded == ["room-201", "room-202", "room-203", "room-204"]
    assert all(not rooms[uid]["in_service"] for uid in flooded)
    assert all(p["in_service"] for uid, p in rooms.items() if uid not in flooded)


def test_guests_are_stranded_in_flooded_rooms(world):
    assert links(world, "STAYS_IN") == {
        ("guest-lee", "room-203"),
        ("guest-ana", "room-204"),
        ("guest-okafor", "room-301"),
        ("guest-duarte", "room-302"),
    }


def test_vip_party_holds_reservations_on_the_flooded_floor(world):
    guests = entities(world, "Guest")
    vips = sorted(uid for uid, p in guests.items() if p["vip"])
    assert len(vips) == 3
    held = {res for guest, res in links(world, "HOLDS") if guest in vips}
    reserved_rooms = sorted(room for res, room in links(world, "RESERVED") if res in held)
    assert reserved_rooms == ["room-202", "room-203", "room-204"]


def test_hotel_starts_with_budget_reputation_staff_and_policies(world):
    [hotel] = entities(world, "Hotel").values()
    assert (hotel["budget"], hotel["reputation"]) == (5000, 70)
    assert len(links(world, "WORKS_AT")) == 4
    policies = entities(world, "Policy")
    assert {p["name"] for p in policies.values()} == {"No refunds", "Overtime cap"}
    assert all(p["active"] for p in policies.values())


def test_world_is_small_enough_to_read_at_a_glance(world):
    assert len(world.entities) == 25
