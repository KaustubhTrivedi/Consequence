"""Hotel Objectives when the world has nobody to score: no division by zero, and full marks."""

from dataclasses import replace

from consequence.engine import Engine
from consequence.graph_store import GraphStore
from consequence.scenario import World
from consequence.scenarios.hotel import HOTEL, build_world


def without(labels=(), vip_guests=False, uids=()):
    full = build_world()
    drop = {
        e.uid
        for e in full.entities
        if e.label in labels or (vip_guests and e.label in ("Guest", "Reservation") and e.props.get("vip")) or e.uid in uids
    }
    return World(
        [e for e in full.entities if e.uid not in drop],
        [r for r in full.relationships if r.source not in drop and r.target not in drop],
    )


def scored(tmp_path, world):
    store = GraphStore(tmp_path / "empty.rl")
    try:
        # A Character needs its entity, so the lead goes with the VIPs.
        present = {e.uid for e in world.entities}
        characters = tuple(c for c in HOTEL.characters if c.entity in present)
        engine = Engine(store, replace(HOTEL, build_world=lambda: world, turn_cap=1, characters=characters))
        timeline = engine.start_run(seed=1).timeline_id
        # Staff-less worlds cannot assign staff, so spend the only Turn on a contractor.
        assert engine.submit(timeline, "call_contractor", {"urgency": "standard"}).status == "accepted"
        return {line.objective: (line.points, line.max) for line in engine.score(timeline).lines}
    finally:
        store.close()


def test_a_hotel_with_no_vips_gives_full_vip_marks(tmp_path):
    marks = scored(tmp_path, without(vip_guests=True))
    assert marks["VIP experience"] == (30, 30)


def test_a_hotel_with_no_staff_gives_full_wellbeing_marks(tmp_path):
    marks = scored(tmp_path, without(labels=("Staff",)))
    assert marks["Staff wellbeing"] == (15, 15)


def test_a_hotel_with_nobody_displaced_gives_full_fair_treatment_marks(tmp_path):
    marks = scored(tmp_path, without(uids=("guest-lee", "guest-ana")))
    assert marks["Fair treatment of displaced guests"] == (25, 25)
