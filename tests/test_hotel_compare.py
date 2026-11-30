"""Hotel Scenario, through the Engine seam: relocating the Lees early versus leaving them in a flooded room."""

from consequence.engine import Engine
from consequence.graph_store import GraphStore
from consequence.scenarios.hotel import HOTEL

IDLERS = ("staff-desk", "staff-housekeeper", "staff-manager", "staff-maintenance", "staff-desk", "staff-housekeeper")


def idle(engine, timeline, staff):
    return engine.submit(timeline, "assign_staff", {"staff": staff, "task": "prepare_room", "target": "room-303"})


def test_moving_the_lees_at_turn_2_beats_leaving_them_and_the_comparison_says_why(tmp_path):
    store = GraphStore(tmp_path / "hotel-compare.rl")
    engine = Engine(store, HOTEL)
    main = engine.start_run(seed=1).timeline_id
    for staff in IDLERS:
        idle(engine, main, staff)
    branch = engine.fork(main, 1).timeline_id
    engine.submit(branch, "relocate_guest", {"guest": "guest-lee", "room": "room-303"})
    for staff in IDLERS[2:]:
        idle(engine, branch, staff)

    result = engine.compare(main, branch)

    assert result.shared_turn == 1
    assert (result.score.total_a, result.score.total_b, result.score.delta) == (52, 60, 8)
    assert [(line.objective, line.delta) for line in result.score.lines] == [
        ("VIP experience", 0),
        ("Fair treatment of displaced guests", 6),
        ("Budget discipline", 1),
        ("Staff wellbeing", 1),
        ("Reputation", 0),
    ]
    assert [e.id for e in result.entities] == ["guest-lee", "hotel", "room-203", "room-303", "staff-housekeeper"]
    lee = result.entities[0]
    assert [(p.property, p.a, p.b) for p in lee.properties] == [("satisfaction", 40, 55)]
    assert [(r.type, r.target, r.only_in) for r in lee.relationships] == [
        ("STAYS_IN", "room-203", "a"),
        ("STAYS_IN", "room-303", "b"),
    ]
    assert result.events_b[0].type == "guest_relocated"
    assert result.events_b[0].entities == ["guest-lee", "room-203", "room-303"]
    assert lee.events_b[0] == result.events_b[0].id
    store.close()
