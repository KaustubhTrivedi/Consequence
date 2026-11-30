"""Hotel Scenario, through the Engine seam: bad reviews as seeded chance outcomes."""

from consequence.engine import Engine
from consequence.graph_store import GraphStore
from consequence.scenarios.hotel import HOTEL

IDLERS = ("staff-desk", "staff-housekeeper", "staff-manager", "staff-maintenance", "staff-desk", "staff-housekeeper")


def play(tmp_path, seed, name="hotel"):
    """Do nothing useful for six Turns: floor 2 stays flooded, so two VIPs are bumped."""
    store = GraphStore(tmp_path / f"{name}.rl")
    engine = Engine(store, HOTEL)
    timeline = engine.start_run(seed=seed).timeline_id
    for staff in IDLERS:
        engine.submit(timeline, "assign_staff", {"staff": staff, "task": "prepare_room", "target": "room-303"})
    return store, engine, timeline


def reputation(engine, timeline):
    return next(e.props["reputation"] for e in engine.world_view(timeline).entities if e.id == "hotel")


def reviews(engine, timeline):
    return [e for turn in engine.history(timeline).turns for e in turn.cascade if e.type == "bad_review_posted"]


def test_both_bumped_vips_post_bad_reviews_with_a_30_percent_chance_each_on_seed_1(tmp_path):
    store, engine, timeline = play(tmp_path, seed=1)

    posted = reviews(engine, timeline)

    assert [e.summary for e in posted] == [
        "Wedding guest posted a bad review: hotel reputation 67 -> 64",
        "Wedding guest posted a bad review: hotel reputation 63 -> 60",
    ]
    assert [(c.label, c.probability, c.happened) for e in posted for c in e.chance] == [
        ("Wedding guest posts a bad review", 0.3, True),
        ("Wedding guest posts a bad review", 0.3, True),
    ]
    assert [round(c.roll, 4) for e in posted for c in e.chance] == [0.2016, 0.0259]
    assert reputation(engine, timeline) == 60
    store.close()


def test_seeds_decide_who_posts_one_review_on_seed_2_and_none_on_seed_3(tmp_path):
    store2, engine2, timeline2 = play(tmp_path, seed=2, name="two")
    store3, engine3, timeline3 = play(tmp_path, seed=3, name="three")

    assert [round(c.roll, 4) for e in reviews(engine2, timeline2) for c in e.chance] == [0.0516]
    assert reputation(engine2, timeline2) == 63
    assert reviews(engine3, timeline3) == []
    assert reputation(engine3, timeline3) == 66
    store2.close()
    store3.close()


def test_the_same_seed_and_actions_give_the_same_history(tmp_path):
    first = play(tmp_path, seed=1, name="first")
    second = play(tmp_path, seed=1, name="second")

    def shape(engine, timeline):
        return [
            [(e.type, e.summary, e.chance) for e in turn.cascade] for turn in engine.history(timeline).turns
        ]

    assert shape(first[1], first[2]) == shape(second[1], second[2])
    first[0].close()
    second[0].close()


def test_a_bad_review_explains_itself_back_to_the_action_through_the_vip_arrival(tmp_path):
    store, engine, timeline = play(tmp_path, seed=2)
    [review] = reviews(engine, timeline)

    explained = engine.explain(review.id)

    assert [e.type for e in explained.chain] == [
        "clock_advanced", "vip_party_arrived", "vip_reservation_resolved", "satisfaction_changed", "bad_review_posted",
    ]
    assert explained.chain[-1].chance == review.chance
    assert explained.chain[-1].chance[0].probability == 0.3
    assert explained.action.type == "assign_staff"
    store.close()


def test_a_review_that_is_not_posted_is_still_recorded_with_its_roll(tmp_path):
    store, engine, timeline = play(tmp_path, seed=3)

    missed = [e for turn in engine.history(timeline).turns for e in turn.cascade if e.type == "chance_resolved"]

    assert [(c.label, c.probability, c.happened) for e in missed for c in e.chance] == [
        ("Wedding guest posts a bad review", 0.3, False),
        ("Wedding guest posts a bad review", 0.3, False),
    ]
    assert [round(c.roll, 4) for e in missed for c in e.chance] == [0.6922, 0.6092]
    assert missed[0].summary == "Wedding guest posts a bad review: did not happen"
    store.close()


def test_a_branch_making_the_same_decisions_rolls_the_same_reviews(tmp_path):
    store, engine, main = play(tmp_path, seed=1)
    branch = engine.fork(main, 3).timeline_id

    for staff in IDLERS[3:]:
        engine.submit(branch, "assign_staff", {"staff": staff, "task": "prepare_room", "target": "room-303"})

    assert [(e.summary, e.chance) for e in reviews(engine, branch)] == [
        (e.summary, e.chance) for e in reviews(engine, main)
    ]
    assert reputation(engine, branch) == reputation(engine, main) == 60
    store.close()
