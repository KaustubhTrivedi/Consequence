"""Six Turns of doing nothing that matters, for tests about the clock, chance, scoring and branching.

Each of the four staff takes one job within the overtime cap (6 -> 10 hours); the last two Turns are a token meal
for a guest, because a fifth assignment would run into overtime, which the cap refuses until it is lifted."""

from dataclasses import replace

from consequence.scenarios.hotel import HOTEL

IDLE_ACTIONS = tuple(
    {"type": "assign_staff", "params": {"staff": staff, "task": "prepare_room", "target": "room-303"}}
    for staff in ("staff-desk", "staff-housekeeper", "staff-manager", "staff-maintenance")
) + (
    {"type": "compensate_guest", "params": {"guest": "guest-okafor", "kind": "meal", "amount": 1}},
) * 2


def submit_idle(engine, timeline, actions=IDLE_ACTIONS):
    last = None
    for action in actions:
        last = engine.submit(timeline, action["type"], action["params"])
    return last


# The Hotel with callers who never grow impatient. Idling lets the Scenario's calls ring unanswered while Actions are
# submitted directly, which in the real Hotel costs the waiting guests satisfaction; tests about other rules use this
# so their numbers are about those rules alone. Impatience has its own tests (test_call_queue*.py).
PATIENT_HOTEL = replace(HOTEL, callers_grow_impatient=False)
