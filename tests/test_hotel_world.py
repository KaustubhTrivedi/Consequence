"""Hotel Scenario, through the Engine seam: the crisis as the Participant first sees it."""

import pytest

from consequence.engine import Engine
from consequence.graph_store import GraphStore
from consequence.scenarios.hotel import HOTEL
from idling import PATIENT_HOTEL


@pytest.fixture
def world(tmp_path):
    store = GraphStore(tmp_path / "hotel.rl")
    engine = Engine(store, PATIENT_HOTEL)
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


@pytest.fixture
def played(tmp_path):
    store = GraphStore(tmp_path / "hotel-play.rl")
    engine = Engine(store, PATIENT_HOTEL)
    timeline = engine.start_run(seed=1).timeline_id
    yield engine, timeline
    store.close()


def test_suggestions_move_each_stranded_guest_into_one_free_room_in_service(played):
    engine, timeline = played

    relocations = [s for s in engine.suggested_actions(timeline) if s.type == "relocate_guest"]

    assert [(s.params["guest"], s.params["room"]) for s in relocations] == [
        ("guest-lee", "room-303"),
        ("guest-ana", "room-501"),
    ]
    assert "Move Lee family to Room 303" in {s.label for s in relocations}


def test_relocating_a_stranded_guest_cascades_to_satisfaction_and_reputation(played):
    engine, timeline = played

    result = engine.submit(timeline, "relocate_guest", {"guest": "guest-lee", "room": "room-303"})

    assert [(e.type, e.cause == result.action_id) for e in result.cascade[:3]] == [
        ("guest_relocated", True),
        ("satisfaction_changed", False),
        ("reputation_changed", False),
    ]
    assert result.cascade[0].summary == "Lee family moved from Room 203 to Room 303"
    moved, upset, reputation = result.cascade[:3]
    assert [e.type for e in result.cascade[3:]] == ["clock_advanced", "satisfaction_changed"]  # Ana, still stranded
    assert upset.cause == moved.id and reputation.cause == upset.id
    assert [(c.entity, c.before, c.after) for c in upset.changes] == [("guest-lee", 70, 60)]
    assert [(c.entity, c.before, c.after) for c in reputation.changes] == [("hotel", 70, 69)]

    view = engine.world_view(timeline)
    assert ("guest-lee", "room-303") in {(r.source, r.target) for r in view.relationships if r.type == "STAYS_IN"}
    assert ("guest-lee", "room-203") not in {(r.source, r.target) for r in view.relationships if r.type == "STAYS_IN"}
    new_link = next(r for r in view.relationships if (r.source, r.target) == ("guest-lee", "room-303"))
    assert result.highlight == ["guest-lee", "room-203", new_link.id, "room-303", "hotel", "guest-ana"]
    assert [s.params["guest"] for s in engine.suggested_actions(timeline) if s.type == "relocate_guest"] == [
        "guest-ana"
    ]


def test_the_world_view_tells_which_rooms_are_free(world):
    """The light view lists each room's state from this view: in service, no one staying, none reserved."""
    rooms = entities(world, "Room")
    occupied = {room for _, room in links(world, "STAYS_IN")}
    reserved = {room for _, room in links(world, "RESERVED")}
    free = sorted(uid for uid, p in rooms.items() if p["in_service"] and uid not in occupied | reserved)
    assert free == ["room-303", "room-501"]
    assert {uid: rooms[uid]["name"] for uid in free} == {"room-303": "Room 303", "room-501": "Suite 501"}
