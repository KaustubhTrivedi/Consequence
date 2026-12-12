"""Hotel Crisis Simulator: a burst pipe floods floor 2 an hour before a VIP
wedding party checks in. The only place hotel concepts exist."""

from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from consequence.scenario import (
    CALLER_WAITING,
    CLOCK_ADVANCED,
    IMPATIENCE,
    PARTICIPANT,
    ActionType,
    CallTrigger,
    AgreedAction,
    Character,
    EntitySpec,
    EventSpec,
    Link,
    Objective,
    ObjectiveResult,
    RelationshipSpec,
    Rule,
    Scenario,
    SetProperty,
    SuggestedAction,
    Unlink,
    World,
    WorldReader,
)
from consequence.scenarios.hotel_script import (
    HOUSEKEEPER_SCRIPT,
    LEAD_SCRIPT,
    LEES_SCRIPT,
    TECHNICIAN_SCRIPT,
)

if TYPE_CHECKING:
    from consequence.results import History

# A relocated guest loses this much satisfaction, less whatever compensation credit they hold.
RELOCATION_SATISFACTION_COST = 10
# Compensation worth this much money buys one satisfaction point (or one point of credit).
COMPENSATION_PER_SATISFACTION_POINT = 10
MAX_SATISFACTION = 100
# Processing fee per refund-style compensation (a discount) once "no refunds" is overridden.
REFUND_FEE = 50
# The compensation the "unhappy guest" suggestion offers.
SUGGESTED_MEAL_AMOUNT = 100
# Overriding any policy costs this much reputation: the hotel is seen bending its own rules.
POLICY_OVERRIDE_REPUTATION_COST = 2
# The clock: every Turn is this many minutes, and the Timeline ends after this many Turns.
CLOCK_STEP_MINUTES = 10
TURN_CAP = 8
# The burst pipe floods this floor: its rooms start flooded and out of service.
FLOODED_FLOOR = 2
# The VIP wedding party checks in this many minutes after the pipe burst.
VIP_ARRIVAL_MINUTES = 60
VIP_CHECKIN_DEADLINE = TURN_CAP * CLOCK_STEP_MINUTES
VIP_WAIT_SATISFACTION_COST = 15
# A guest still stranded in a flooded room loses this much satisfaction every Turn.
DISPLACED_SATISFACTION_LOSS_PER_TURN = 5
# How a VIP guest's satisfaction changes once their reservation is resolved.
VIP_SATISFACTION_CHANGE = {"honoured": 20, "upgraded": 30, "bumped": -50}
# Contractors: what they cost and how many minutes the repair then needs. Each Turn's clock
# counts those minutes down; at zero floor 2 comes back into service.
CONTRACTOR_COST = {"standard": 500, "emergency": 1500}
CONTRACTOR_REPAIR_MINUTES = {"standard": 120, "emergency": 20}
# Every assignment adds this many hours to the staff member's day.
HOURS_PER_ASSIGNMENT = 4
# Hours over the overtime cap's value (even once the cap is lifted) are paid at this rate, and tire the staff member.
OVERTIME_PAY_PER_HOUR = 50
FATIGUE_PER_OVERTIME_HOUR = 5
# Each time fatigue grows by this much, every guest the staff member serves loses one satisfaction.
FATIGUE_PER_SATISFACTION_LOST = 5
# Personal attention from a staff member raises a guest's satisfaction by this much.
GUEST_SERVICES_BONUS = 5
# A maintenance technician helping the repair shortens it by this many minutes.
REPAIR_ASSIST_MINUTES = 10
# Satisfaction below this level starts to hurt the hotel's reputation.
UNHAPPY_BELOW = 65
# A guest whose satisfaction falls below this may post a bad review. The chance grows by
# BAD_REVIEW_PERCENT_PER_POINT percent for every point of satisfaction under the line.
BAD_REVIEW_BELOW = 30
BAD_REVIEW_PERCENT_PER_POINT = 3
# A bad review costs the hotel this much reputation.
BAD_REVIEW_REPUTATION_COST = 3

# Scoring: the Objectives' points (100 in all).
VIP_EXPERIENCE_POINTS = 30
FAIR_TREATMENT_POINTS = 25
BUDGET_DISCIPLINE_POINTS = 20
STAFF_WELLBEING_POINTS = 15
REPUTATION_POINTS = 10
# A displaced guest is treated fairly to this many percent for each of: being housed in a room that
# is not flooded, being compensated, and ending the day content (satisfaction not below UNHAPPY_BELOW).
FAIR_HOUSED_PERCENT = 50
FAIR_COMPENSATED_PERCENT = 25
FAIR_CONTENT_PERCENT = 25
# Each point of fatigue takes this many percent off a staff member's wellbeing.
WELLBEING_PERCENT_LOST_PER_FATIGUE = 2

# Callers kept waiting on the line or on hold grow impatient by one each Turn (the engine counts it on the Character).
# A guest takes the first GUEST_PATIENCE_TURNS Turns of waiting in their stride; every Turn after that costs
# IMPATIENCE_SATISFACTION_COST satisfaction.
GUEST_PATIENCE_TURNS = 2
IMPATIENCE_SATISFACTION_COST = 5


def _room(number: int, *, suite: bool = False) -> EntitySpec:
    floor = number // 100
    flooded = floor == FLOODED_FLOOR
    return EntitySpec(
        f"room-{number}",
        "Room",
        {
            "name": f"Suite {number}" if suite else f"Room {number}",
            "number": number,
            "floor": floor,
            "suite": suite,
            "flooded": flooded,
            "in_service": not flooded,
        },
    )


def _guest(uid: str, name: str, *, vip: bool = False) -> EntitySpec:
    return EntitySpec(
        uid,
        "Guest",
        {"name": name, "vip": vip, "satisfaction": 70, "arrived": not vip, "relocation_credit": 0},
    )


def _staff(uid: str, name: str, role: str) -> EntitySpec:
    return EntitySpec(uid, "Staff", {"name": name, "role": role, "hours_worked": 6, "fatigue": 0})


def build_world() -> World:
    entities = [
        EntitySpec("hotel", "Hotel", {
                "name": "The Linden Hotel",
                "budget": 5000,
                "reputation": 70,
                "contractor_called": False,
                "repair_minutes_needed": 0,
                "repaired": False,
                "vip_arrived": False,
            "checkin_deadline": VIP_CHECKIN_DEADLINE,
            }),
        *[_room(n) for n in (201, 202, 203, 204, 301, 302, 303)],
        _room(501, suite=True),
        _guest("guest-lee", "Lee family"),
        _guest("guest-ana", "Ana"),
        _guest("guest-okafor", "Mr. Okafor"),
        _guest("guest-duarte", "Ms. Duarte"),
        _guest("guest-vip-lead", "Wedding party lead", vip=True),
        _guest("guest-vip-2", "Wedding guest", vip=True),
        _guest("guest-vip-3", "Wedding guest", vip=True),
        *[
            EntitySpec(f"res-{n}", "Reservation", {"name": f"Reservation {n}", "vip": True, "status": "booked"})
            for n in (202, 203, 204)
        ],
        _staff("staff-manager", "Duty manager", "manager"),
        _staff("staff-desk", "Front desk clerk", "front_desk"),
        _staff("staff-housekeeper", "Housekeeper", "housekeeping"),
        _staff("staff-maintenance", "Maintenance technician", "maintenance"),
        EntitySpec("policy-no-refunds", "Policy", {"name": "No refunds", "active": True}),
        EntitySpec("policy-overtime", "Policy", {"name": "Overtime cap", "active": True, "max_hours": 10}),
    ]
    relationships = [
        RelationshipSpec("STAYS_IN", "guest-lee", "room-203"),
        RelationshipSpec("STAYS_IN", "guest-ana", "room-204"),
        RelationshipSpec("STAYS_IN", "guest-okafor", "room-301"),
        RelationshipSpec("STAYS_IN", "guest-duarte", "room-302"),
        RelationshipSpec("HOLDS", "guest-vip-lead", "res-202"),
        RelationshipSpec("HOLDS", "guest-vip-2", "res-203"),
        RelationshipSpec("HOLDS", "guest-vip-3", "res-204"),
        RelationshipSpec("RESERVED", "res-202", "room-202"),
        RelationshipSpec("RESERVED", "res-203", "room-203"),
        RelationshipSpec("RESERVED", "res-204", "room-204"),
        *[
            RelationshipSpec("WORKS_AT", uid, "hotel")
            for uid in ("staff-manager", "staff-desk", "staff-housekeeper", "staff-maintenance")
        ],
        RelationshipSpec("HAS_POLICY", "hotel", "policy-no-refunds"),
        RelationshipSpec("HAS_POLICY", "hotel", "policy-overtime"),
    ]
    return World(entities, relationships)


class RelocateGuest(BaseModel):
    guest: str
    room: str


class CompensateGuest(BaseModel):
    guest: str
    kind: Literal["discount", "meal", "upgrade"]
    amount: int = Field(gt=0, description="What the compensation is worth, in money.")


class AssignStaff(BaseModel):
    staff: str
    task: Literal["prepare_room", "guest_services", "assist_repair"]
    target: str = Field(description="The room to prepare, the guest to look after, or 'hotel' for the repair.")


class CallContractor(BaseModel):
    urgency: Literal["standard", "emergency"]


class OverridePolicy(BaseModel):
    policy: str


class AcceptRoomChange(BaseModel):
    reservation: str = Field(description="The reservation's id as shown in your briefing, e.g. res-202.")
    room: str = Field(
        description="The id of the free, in-service room the party will take instead, as shown in your briefing, "
        "e.g. room-303."
    )


def _name(world: WorldReader, uid: str) -> str:
    return str(world.entity(uid)["name"])  # type: ignore[index]


def relocate_guest_preconditions(world: WorldReader, params: RelocateGuest) -> list[str]:
    guests, rooms = world.entities("Guest"), world.entities("Room")
    if params.guest not in guests or params.room not in rooms:
        return [
            *([] if params.guest in guests else [f"there is no guest {params.guest}"]),
            *([] if params.room in rooms else [f"there is no room {params.room}"]),
        ]
    reasons = []
    guest, room = guests[params.guest], rooms[params.room]
    if not world.related(params.guest, "STAYS_IN"):
        reasons.append(f"{guest['name']} is not staying in any room")
    if not room["in_service"]:
        reasons.append(f"{room['name']} is out of service")
    if world.related(params.room, "STAYS_IN", incoming=True):
        reasons.append(f"{room['name']} is occupied")
    holders = {
        holder
        for res in world.related(params.room, "RESERVED", incoming=True)
        for holder in world.related(res, "HOLDS", incoming=True)
    }
    if holders - {params.guest}:
        reasons.append(f"{room['name']} is reserved for another guest")
    return reasons


def relocate_guest(world: WorldReader, params: RelocateGuest) -> list[EventSpec]:
    [current] = world.related(params.guest, "STAYS_IN")
    summary = f"{_name(world, params.guest)} moved from {_name(world, current)} to {_name(world, params.room)}"
    return [
        EventSpec(
            "guest_relocated",
            summary,
            [Unlink("STAYS_IN", params.guest, current), Link("STAYS_IN", params.guest, params.room)],
            {"guest": params.guest, "from_room": current, "to_room": params.room},
        )
    ]


def accept_room_change_preconditions(world: WorldReader, params: AcceptRoomChange) -> list[str]:
    """The lead speaks for the whole party, so any VIP reservation still booked; the room must be free right now."""
    reservations, rooms = world.entities("Reservation"), world.entities("Room")
    if params.reservation not in reservations or params.room not in rooms:
        return [
            *([] if params.reservation in reservations else [f"there is no reservation {params.reservation}"]),
            *([] if params.room in rooms else [f"there is no room {params.room}"]),
        ]
    reservation, room = reservations[params.reservation], rooms[params.room]
    reasons = []
    if not reservation["vip"]:
        reasons.append(f"{reservation['name']} is not a VIP reservation")
    if reservation["status"] != "booked":
        reasons.append(f"{reservation['name']} is already {reservation['status']}")
    if params.room in world.related(params.reservation, "RESERVED"):
        return [*reasons, f"{reservation['name']} already has {room['name']}"]
    if room["flooded"]:
        reasons.append(f"{room['name']} is flooded")
    elif not room["in_service"]:
        reasons.append(f"{room['name']} is out of service")
    if world.related(params.room, "STAYS_IN", incoming=True):
        reasons.append(f"{room['name']} is occupied")
    if world.related(params.room, "RESERVED", incoming=True):
        reasons.append(f"{room['name']} is reserved by another reservation")
    return reasons


def accept_room_change(world: WorldReader, params: AcceptRoomChange) -> list[EventSpec]:
    """Reserve the new room. A promised suite needs a housekeeping handoff at check-in."""
    [current] = world.related(params.reservation, "RESERVED")
    summary = (
        f"{_name(world, world.actor)} accepted {_name(world, params.room)} for "
        f"{_name(world, params.reservation)} instead of {_name(world, current)}"
    )
    changes: list[Unlink | Link | SetProperty] = [
        Unlink("RESERVED", params.reservation, current),
        Link("RESERVED", params.reservation, params.room),
    ]
    room, reservation, hotel = (world.entity(uid) for uid in (params.room, params.reservation, "hotel"))
    assert room is not None and reservation is not None and hotel is not None
    if "checkin_deadline" in hotel and (room["suite"] or reservation.get("suite_promised")):
        changes.append(SetProperty(params.reservation, "suite_promised", room["suite"]))
    return [
        EventSpec(
            "room_change_accepted",
            summary,
            changes,
            {"reservation": params.reservation, "from_room": current, "to_room": params.room},
        )
    ]


def unhappy_after_relocation(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    """Moving a guest costs them RELOCATION_SATISFACTION_COST satisfaction: they did not choose the move.

    Compensation given while the guest was still stranded was banked as `relocation_credit`
    (see `compensation_restores_satisfaction`). The credit offsets the loss, point for point,
    and is used up doing so.
    """
    guest = event.data["guest"]
    credit = world.entity(guest)["relocation_credit"]  # type: ignore[index]
    offset = min(credit, RELOCATION_SATISFACTION_COST)
    leftover = credit - offset
    events: list[EventSpec] = []
    if offset:
        # The guest is no longer stranded, so any credit beyond the move's cost is paid out now.
        extra = f"; the other {leftover} points became satisfaction" if leftover else ""
        events.append(
            EventSpec(
                "compensation_credit_used",
                f"{_name(world, guest)}'s compensation covered {offset} of the "
                f"{RELOCATION_SATISFACTION_COST} satisfaction the move cost: credit {credit} -> 0{extra}",
                [SetProperty(guest, "relocation_credit", 0)],
            )
        )
    if leftover:
        why = f"moved with {credit} points of credit, {offset} of them used on the move"
    elif offset:
        why = f"moved with only {offset} points of credit"
    else:
        why = "moved before being compensated"
    return [*events, *_satisfaction_change(world, guest, credit - RELOCATION_SATISFACTION_COST, why)]


def _satisfaction_change(world: WorldReader, guest: str, delta: int, why: str) -> list[EventSpec]:
    """A satisfaction Event, or none when the change would leave satisfaction where it is."""
    before = world.entity(guest)["satisfaction"]  # type: ignore[index]
    after = min(MAX_SATISFACTION, max(0, before + delta))
    if after == before:
        return []
    verb = "lost" if after < before else "regained"
    return [
        EventSpec(
            "satisfaction_changed",
            f"{_name(world, guest)} {verb} {abs(after - before)} satisfaction: {why}",
            [SetProperty(guest, "satisfaction", after)],
            {"guest": guest, "before": before, "after": after},
        )
    ]


def _is_stranded(world: WorldReader, guest: str) -> bool:
    """True while the guest is still in a flooded room."""
    rooms = world.entities("Room")
    return any(rooms[r]["flooded"] for r in world.related(guest, "STAYS_IN"))


def _spend(world: WorldReader, amount: int, summary: str, event_type: str = "budget_changed") -> EventSpec:
    budget = world.entity("hotel")["budget"]  # type: ignore[index]
    return EventSpec(
        event_type,
        f"{summary}: hotel budget {budget} -> {budget - amount}",
        [SetProperty("hotel", "budget", budget - amount)],
    )


def _refund_fee(world: WorldReader, kind: str) -> int:
    """A discount is a refund. It is only possible once "no refunds" is overridden, and then it costs a fee."""
    return REFUND_FEE if kind == "discount" else 0


def compensate_guest_preconditions(world: WorldReader, params: CompensateGuest) -> list[str]:
    if params.guest not in world.entities("Guest"):
        return [f"there is no guest {params.guest}"]
    reasons = []
    cost = params.amount + _refund_fee(world, params.kind)
    budget = world.entity("hotel")["budget"]  # type: ignore[index]
    if cost > budget:
        reasons.append(f"compensation of {cost} exceeds the hotel budget of {budget}")
    no_refunds = world.entity("policy-no-refunds")
    if params.kind == "discount" and no_refunds and no_refunds["active"]:
        reasons.append(f"a discount is a refund and the {no_refunds['name']} policy is active")
    return reasons


def compensate_guest(world: WorldReader, params: CompensateGuest) -> list[EventSpec]:
    article = "an" if params.kind == "upgrade" else "a"
    return [
        EventSpec(
            "guest_compensated",
            f"{_name(world, params.guest)} was given {article} {params.kind} worth {params.amount}",
            data={"guest": params.guest, "kind": params.kind, "amount": params.amount},
        )
    ]


def compensation_restores_satisfaction(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    """Each COMPENSATION_PER_SATISFACTION_POINT of value buys one point.

    A guest still stranded in a flooded room has not been moved yet, so their points are banked
    as credit against the relocation loss. Anyone else gets the satisfaction straight away.
    """
    guest, amount = event.data["guest"], event.data["amount"]
    points = amount // COMPENSATION_PER_SATISFACTION_POINT
    if not _is_stranded(world, guest):
        return _satisfaction_change(world, guest, points, f"compensation worth {amount}")
    credit = world.entity(guest)["relocation_credit"]  # type: ignore[index]
    return [
        EventSpec(
            "compensation_credited",
            f"{_name(world, guest)}'s compensation worth {amount} was banked as {points} points of "
            f"credit against being moved: credit {credit} -> {credit + points}",
            [SetProperty(guest, "relocation_credit", credit + points)],
        )
    ]


def compensation_costs_budget(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    fee = _refund_fee(world, event.data["kind"])
    amount = event.data["amount"]
    detail = f"{amount + fee} ({amount} plus a {fee} refund fee)" if fee else str(amount)
    return [_spend(world, amount + fee, f"Compensating {_name(world, event.data['guest'])} cost {detail}")]


def call_contractor_preconditions(world: WorldReader, params: CallContractor) -> list[str]:
    hotel = world.entity("hotel")
    if hotel["contractor_called"]:  # type: ignore[index]
        return ["a contractor has already been called"]
    cost = CONTRACTOR_COST[params.urgency]
    if cost > hotel["budget"]:  # type: ignore[index]
        return [f"an {params.urgency} contractor costs {cost} but the hotel budget is {hotel['budget']}"]  # type: ignore[index]
    return []


def call_contractor(world: WorldReader, params: CallContractor) -> list[EventSpec]:
    minutes = CONTRACTOR_REPAIR_MINUTES[params.urgency]
    article = "An" if params.urgency == "emergency" else "A"
    return [
        EventSpec(
            "contractor_called",
            f"{article} {params.urgency} contractor was called: the repair needs {minutes} minutes",
            [
                SetProperty("hotel", "contractor_called", True),
                SetProperty("hotel", "repair_minutes_needed", minutes),
            ],
            {"urgency": params.urgency},
        )
    ]


def contractor_costs_budget(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    urgency = event.data["urgency"]
    return [_spend(world, CONTRACTOR_COST[urgency], f"The {urgency} contractor cost {CONTRACTOR_COST[urgency]}")]


_TASK_TARGET_LABEL = {"prepare_room": "Room", "guest_services": "Guest"}


def assign_staff_preconditions(world: WorldReader, params: AssignStaff) -> list[str]:
    staff = world.entities("Staff").get(params.staff)
    if staff is None:
        return [f"there is no staff member {params.staff}"]
    if params.task == "assist_repair":
        reasons = []
        if staff["role"] != "maintenance":
            reasons.append("only maintenance can assist the repair")
        if params.target != "hotel":
            reasons.append("assist_repair targets the hotel")
        elif not world.entity("hotel")["contractor_called"]:  # type: ignore[index]
            reasons.append("there is no repair to assist: no contractor has been called")
        elif world.entity("hotel")["repaired"]:  # type: ignore[index]
            reasons.append("the repair is already finished")
        return reasons or _unaffordable_overtime(world, staff)
    label = _TASK_TARGET_LABEL[params.task]
    target = world.entities(label).get(params.target)
    if target is None:
        return [f"there is no {label.lower()} {params.target}"]
    if params.task == "prepare_room" and not target["in_service"]:
        return [f"{target['name']} is out of service"]
    return _unaffordable_overtime(world, staff)


def _breaks_overtime_cap(world: WorldReader, staff: dict) -> bool:
    """One more assignment would take the staff member past an overtime cap that is still in force."""
    cap = world.entity("policy-overtime")
    hours = staff["hours_worked"]
    return bool(cap and cap["active"] and _overtime_hours_between(world, hours, hours + HOURS_PER_ASSIGNMENT))


def _unaffordable_overtime(world: WorldReader, staff: dict) -> list[str]:
    """Overtime needs the cap lifted, and the pay the Rules will charge for one more assignment must fit in budget."""
    hours = staff["hours_worked"]
    overtime = _overtime_hours_between(world, hours, hours + HOURS_PER_ASSIGNMENT)
    cap = world.entity("policy-overtime")
    if _breaks_overtime_cap(world, staff):
        return [
            f"{staff['name']} would go past the {cap['max_hours']}-hour overtime cap "
            "(lift the cap to allow overtime)"
        ]
    cost = overtime * OVERTIME_PAY_PER_HOUR
    budget = world.entity("hotel")["budget"]  # type: ignore[index]
    if cost > budget:
        return [f"{overtime} hours of overtime would cost {cost} but the hotel budget is {budget}"]
    return []


def assign_staff(world: WorldReader, params: AssignStaff) -> list[EventSpec]:
    staff = world.entity(params.staff)
    hours = staff["hours_worked"]  # type: ignore[index]
    changes: list = [SetProperty(params.staff, "hours_worked", hours + HOURS_PER_ASSIGNMENT)]
    if params.task == "prepare_room":
        what = f"to prepare {_name(world, params.target)}"
        changes.append(SetProperty(params.target, "prepared", True))
    elif params.task == "guest_services":
        what = f"to look after {_name(world, params.target)}"
    else:
        minutes = max(0, world.entity("hotel")["repair_minutes_needed"] - REPAIR_ASSIST_MINUTES)  # type: ignore[index]
        what = "to assist the repair"
        changes.append(SetProperty("hotel", "repair_minutes_needed", minutes))
    if params.target not in world.related(params.staff, "ASSIGNED_TO"):
        changes.append(Link("ASSIGNED_TO", params.staff, params.target))
    summary = f"{staff['name']} was assigned {what}: hours worked {hours} -> {hours + HOURS_PER_ASSIGNMENT}"  # type: ignore[index]
    if params.task == "assist_repair":
        summary += f"; the repair now needs {minutes} minutes"
    return [
        EventSpec(
            "staff_assigned",
            summary,
            changes,
            {"staff": params.staff, "task": params.task, "target": params.target, "hours_before": hours,
             "hours_after": hours + HOURS_PER_ASSIGNMENT},
        )
    ]


def _overtime_hours_between(world: WorldReader, hours_before: int, hours_after: int) -> int:
    """Hours a shift from `hours_before` to `hours_after` goes past the overtime cap's value.

    Overriding the cap policy only permits overtime: those hours still cost pay and cause fatigue."""
    cap = world.entity("policy-overtime")
    if not cap:
        return 0
    return max(0, hours_after - max(hours_before, cap["max_hours"]))


def _overtime_hours(world: WorldReader, event: EventSpec) -> int:
    return _overtime_hours_between(world, event.data["hours_before"], event.data["hours_after"])


def overtime_costs_budget(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    hours = _overtime_hours(world, event)
    if not hours:
        return []
    cap = world.entity("policy-overtime")["max_hours"]  # type: ignore[index]
    cost = hours * OVERTIME_PAY_PER_HOUR
    summary = f"{_name(world, event.data['staff'])} worked {hours} hours over the {cap} hour cap, so overtime pay cost {cost}"
    return [_spend(world, cost, summary, "overtime_incurred")]


def overtime_causes_fatigue(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    hours = _overtime_hours(world, event)
    if not hours:
        return []
    staff = event.data["staff"]
    before = world.entity(staff)["fatigue"]  # type: ignore[index]
    after = before + hours * FATIGUE_PER_OVERTIME_HOUR
    return [
        EventSpec(
            "staff_fatigued",
            f"{_name(world, staff)} is more tired after {hours} overtime hours: fatigue {before} -> {after}",
            [SetProperty(staff, "fatigue", after)],
            {"staff": staff, "before": before, "after": after},
        )
    ]


def guest_services_please_guest(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    if event.data["task"] != "guest_services":
        return []
    why = f"{_name(world, event.data['staff'])} gave them personal attention"
    return _satisfaction_change(world, event.data["target"], GUEST_SERVICES_BONUS, why)


def fatigue_lowers_served_guests_satisfaction(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    """A tired staff member serves the guests they look after worse: one satisfaction per 5 fatigue gained."""
    loss = (event.data["after"] - event.data["before"]) // FATIGUE_PER_SATISFACTION_LOST
    staff = event.data["staff"]
    why = f"{_name(world, staff)} is more tired and serves them worse"
    return [
        event
        for guest in world.related(staff, "ASSIGNED_TO")
        if guest in world.entities("Guest")
        for event in _satisfaction_change(world, guest, -loss, why)
    ]


def override_policy_preconditions(world: WorldReader, params: OverridePolicy) -> list[str]:
    policy = world.entities("Policy").get(params.policy)
    if policy is None:
        return [f"there is no policy {params.policy}"]
    return [] if policy["active"] else [f"the {policy['name']} policy is not active"]


def override_policy(world: WorldReader, params: OverridePolicy) -> list[EventSpec]:
    return [
        EventSpec(
            "policy_overridden",
            f"The {_name(world, params.policy)} policy was overridden",
            [SetProperty(params.policy, "active", False)],
            {"policy": params.policy},
        )
    ]


def override_hurts_reputation(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    reputation = world.entity("hotel")["reputation"]  # type: ignore[index]
    return [
        EventSpec(
            "reputation_changed",
            f"Overriding the {_name(world, event.data['policy'])} policy made the hotel look "
            f"arbitrary: hotel reputation -{POLICY_OVERRIDE_REPUTATION_COST}",
            [SetProperty("hotel", "reputation", reputation - POLICY_OVERRIDE_REPUTATION_COST)],
        )
    ]


def impatient_guests_lose_satisfaction(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    """A guest kept waiting on the phone past their patience loses satisfaction for every further Turn they wait.
    Staff wait without complaint: their impatience is recorded, and costs nothing more."""
    guest = event.data["character"]
    if guest not in world.entities("Guest") or event.data["impatience"] <= GUEST_PATIENCE_TURNS:
        return []
    minutes = event.data["impatience"] * CLOCK_STEP_MINUTES
    return _satisfaction_change(world, guest, -IMPATIENCE_SATISFACTION_COST, f"kept waiting on the phone for {minutes} min")


def _patience_line(world: WorldReader, uid: str) -> list[str]:
    """What a Character knows of how long the hotel has kept them waiting on the phone this shift."""
    waited = (world.entity(uid) or {}).get(IMPATIENCE) or 0
    if not waited:
        return []
    minutes = waited * CLOCK_STEP_MINUTES
    if uid in world.entities("Guest") and waited > GUEST_PATIENCE_TURNS:
        return [f"The hotel has kept you waiting on the phone for {minutes} minutes in all today, and you are losing patience."]
    return [f"You have been kept waiting on the phone for {minutes} minutes in all today."]


def unhappy_guests_hurt_reputation(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    """A guest whose satisfaction drops below the unhappy line costs the hotel 1 reputation."""
    if not (event.data["before"] >= UNHAPPY_BELOW > event.data["after"]):
        return []
    reputation = world.entity("hotel")["reputation"]  # type: ignore[index]
    return [
        EventSpec(
            "reputation_changed",
            f"{_name(world, event.data['guest'])} is now unhappy (satisfaction below {UNHAPPY_BELOW}): "
            "hotel reputation -1",
            [SetProperty("hotel", "reputation", reputation - 1)],
        )
    ]


def displaced_guests_lose_satisfaction(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    """Every Turn a guest stays in a flooded room costs them DISPLACED_SATISFACTION_LOSS_PER_TURN."""
    rooms = world.entities("Room")
    return [
        change
        for guest in world.entities("Guest")
        for room in world.related(guest, "STAYS_IN")
        if rooms[room]["flooded"]
        for change in _satisfaction_change(
            world, guest, -DISPLACED_SATISFACTION_LOSS_PER_TURN, f"still in flooded {rooms[room]['name']}"
        )
    ]


def repair_progresses(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    """Each tick of the clock takes its minutes off the repair, once a contractor has been called."""
    hotel = world.entity("hotel")
    if not hotel["contractor_called"] or hotel["repaired"]:  # type: ignore[index]
        return []
    remaining = max(0, hotel["repair_minutes_needed"] - event.data["step"])  # type: ignore[index]
    summary = f"The repair has {remaining} minutes to go" if remaining else "The repair work is done"
    return [
        EventSpec(
            "repair_progressed", summary, [SetProperty("hotel", "repair_minutes_needed", remaining)], {"remaining": remaining}
        )
    ]


def repair_completes(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    """When no repair minutes are left, the flooded rooms return to service."""
    if event.data["remaining"] > 0:
        return []
    flooded = {uid: room for uid, room in world.entities("Room").items() if room["flooded"]}
    changes: list = [SetProperty("hotel", "repaired", True)]
    for uid in flooded:
        changes += [SetProperty(uid, "flooded", False), SetProperty(uid, "in_service", True)]
    names = ", ".join(str(room["name"]) for room in flooded.values())
    return [EventSpec("repair_completed", f"The repair is finished: {names} are back in service", changes)]


def unused_credit_becomes_satisfaction(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    """Once the repair is done nobody needs moving, so banked compensation credit is paid out as satisfaction."""
    return [
        EventSpec(
            "compensation_credit_converted",
            f"{_name(world, guest)} no longer needs to be moved, so {props['relocation_credit']} points of "
            f"banked compensation credit became satisfaction: credit {props['relocation_credit']} -> 0",
            [SetProperty(guest, "relocation_credit", 0)],
            {"guest": guest, "points": props["relocation_credit"]},
        )
        for guest, props in world.entities("Guest").items()
        if props["relocation_credit"] > 0
    ]


def converted_credit_restores_satisfaction(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    return _satisfaction_change(world, event.data["guest"], event.data["points"], "their unused compensation credit")


def unhappy_guests_may_post_bad_reviews(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    """A guest whose satisfaction falls below BAD_REVIEW_BELOW rolls a seeded chance to post a bad review.

    The chance is BAD_REVIEW_PERCENT_PER_POINT percent for each point under the line, so the unhappier
    the guest, the likelier. It is rolled once, when satisfaction crosses the line. A bad review that
    happens lowers the hotel's reputation.
    """
    before, after = event.data["before"], event.data["after"]
    if not (before >= BAD_REVIEW_BELOW > after):
        return []
    guest = event.data["guest"]
    percent = (BAD_REVIEW_BELOW - after) * BAD_REVIEW_PERCENT_PER_POINT
    if not world.chance(min(100, percent) / 100, f"{_name(world, guest)} posts a bad review"):
        return []
    reputation = world.entity("hotel")["reputation"]  # type: ignore[index]
    return [
        EventSpec(
            "bad_review_posted",
            f"{_name(world, guest)} posted a bad review: hotel reputation {reputation} -> "
            f"{reputation - BAD_REVIEW_REPUTATION_COST}",
            [SetProperty("hotel", "reputation", reputation - BAD_REVIEW_REPUTATION_COST)],
            {"guest": guest},
        )
    ]


def vip_party_arrives(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    if event.data["sim_time"] < VIP_ARRIVAL_MINUTES or world.entity("hotel")["vip_arrived"]:  # type: ignore[index]
        return []
    return [
        EventSpec(
            "vip_party_arrived",
            f"The VIP wedding party arrived at T+{VIP_ARRIVAL_MINUTES} min",
            [SetProperty("hotel", "vip_arrived", True)],
        )
    ]


def vip_reservations_resolve(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    """Resolve bookings in uid order. A promised suite can hold check-in open until the deadline."""
    hotel = world.entity("hotel")
    assert hotel is not None
    if not hotel["vip_arrived"]:
        return []
    deadline = hotel.get("checkin_deadline", VIP_ARRIVAL_MINUTES)
    rooms = world.entities("Room")
    reservations = world.entities("Reservation")
    suites = [uid for uid, room in rooms.items() if room["suite"] and room["in_service"]]
    # A room another booked reservation holds is never offered as an upgrade, so a party moved
    # into the suite keeps it even though earlier reservations resolve first.
    held = {
        room: res
        for res, reservation in reservations.items()
        if reservation["status"] == "booked"
        for room in world.related(res, "RESERVED")
    }
    taken: set[str] = set()
    events = []
    for res, reservation in reservations.items():
        if reservation["status"] != "booked":
            continue
        [room] = world.related(res, "RESERVED")
        [guest] = world.related(res, "HOLDS", incoming=True)
        who = _name(world, guest)
        occupants = world.related(room, "STAYS_IN", incoming=True)
        unprepared = (
            deadline > VIP_ARRIVAL_MINUTES and reservation.get("suite_promised") and not rooms[room].get("prepared")
        )
        if unprepared and rooms[room]["in_service"] and world.sim_time < deadline:
            promise = world.latest_event("room_change_accepted", res)
            if not reservation.get("checkin_waiting"):
                events.append(EventSpec(
                    "vip_checkin_waiting",
                    f"{who} is at the desk, but the promised {rooms[room]['name']} is still waiting for housekeeping",
                    [SetProperty(res, "checkin_waiting", True)],
                    origin=promise,
                ))
            else:
                events.append(EventSpec(
                    "vip_checkin_delayed",
                    f"{who} has waited {world.sim_time - VIP_ARRIVAL_MINUTES} minutes for the promised {rooms[room]['name']}",
                    [SetProperty(res, "waiting_minutes", world.sim_time - VIP_ARRIVAL_MINUTES)],
                    {"guest": guest},
                    origin=promise,
                ))
            continue
        if rooms[room]["in_service"] and not occupants and room not in taken and not unprepared:
            outcome, placed = "honoured", room
            summary = f"{reservation['name']} honoured: {who} checked in to {rooms[room]['name']}"
        else:
            if not rooms[room]["in_service"]:
                problem = "out of service"
            elif unprepared:
                problem = "still unprepared at the check-in deadline"
            else:
                problem = "occupied"
            free_suite = next(
                (
                    s
                    for s in suites
                    if s not in taken
                    and not (s == room and unprepared)
                    and held.get(s, res) == res
                    and not world.related(s, "STAYS_IN", incoming=True)
                ),
                None,
            )
            if free_suite:
                outcome, placed = "upgraded", free_suite
                summary = (
                    f"{reservation['name']} upgraded: {rooms[room]['name']} is {problem}, "
                    f"so {who} checked in to {rooms[free_suite]['name']}"
                )
            else:
                outcome, placed = "bumped", None
                summary = (
                    f"{reservation['name']} bumped: {rooms[room]['name']} is {problem} and no better room "
                    f"is free, so {who} was sent elsewhere"
                )
        changes: list = [SetProperty(res, "status", outcome)]
        if reservation.get("checkin_waiting"):
            changes.append(SetProperty(res, "checkin_waiting", False))
            if outcome == "bumped" and world.sim_time >= deadline:
                changes.append(SetProperty(res, "checkin_missed", True))
        if placed:
            taken.add(placed)
            changes += [SetProperty(guest, "arrived", True), Link("STAYS_IN", guest, placed)]
            if placed != room:
                changes += [Unlink("RESERVED", res, room), Link("RESERVED", res, placed)]
        events.append(EventSpec("vip_reservation_resolved", summary, changes, {"guest": guest, "outcome": outcome}))
    return events


def vip_satisfaction_follows_outcome(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    guest, outcome = event.data["guest"], event.data["outcome"]
    return _satisfaction_change(world, guest, VIP_SATISFACTION_CHANGE[outcome], f"their reservation was {outcome}")


def vip_waiting_costs_satisfaction(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    return _satisfaction_change(world, event.data["guest"], -VIP_WAIT_SATISFACTION_COST, "waiting for the promised suite")


def vip_end_condition(world: WorldReader) -> str | None:
    """Finish on arrival or when the last held reservation clears or misses check-in."""
    if not world.entity("hotel")["vip_arrived"] or _waiting_checkins(world):  # type: ignore[index]
        return None
    if world.sim_time == VIP_ARRIVAL_MINUTES:
        return f"The VIP wedding party arrived at T+{VIP_ARRIVAL_MINUTES} min"
    missed = [
        reservation["name"] for reservation in world.entities("Reservation").values()
        if reservation.get("checkin_missed")
    ]
    if missed:
        return f"Check-in closed at T+{world.sim_time} min: {', '.join(missed)} bumped"
    return f"Wedding party check-in finished at T+{world.sim_time} min"


def _waiting_checkins(world: WorldReader) -> list[str]:
    return [
        room
        for uid, reservation in world.entities("Reservation").items()
        if reservation.get("checkin_waiting")
        for room in world.related(uid, "RESERVED")
    ]


def _satisfaction_events(history: "History", guests: set[str]) -> list[str]:
    """Ids of Events that changed the satisfaction of any of `guests`, in history order."""
    return [
        event.id
        for turn in history.turns
        for event in turn.cascade
        if any(c.kind == "set" and c.property == "satisfaction" and c.entity in guests for c in event.changes)
    ]


def _events_changing(history: "History", entity: str, prop: str) -> list[str]:
    return [
        event.id
        for turn in history.turns
        for event in turn.cascade
        if any(c.kind == "set" and c.entity == entity and c.property == prop for c in event.changes)
    ]


def _value_at_start(history: "History", entity: str, prop: str, now: int) -> int:
    """The property's value before the first Event changed it (its current value if none did)."""
    for turn in history.turns:
        for event in turn.cascade:
            for c in event.changes:
                if c.kind == "set" and c.entity == entity and c.property == prop:
                    return c.before
    return now


def _percent(points: int, numerator: int, denominator: int) -> int:
    """`points` scaled by numerator/denominator, rounded down; 0 when there is nothing to divide by."""
    return points * numerator // denominator if denominator else 0


def vip_experience(world: WorldReader, history: "History") -> ObjectiveResult:
    """VIP_EXPERIENCE_POINTS scaled by the VIP guests' average final satisfaction (out of 100).
    With no VIP guests there is nobody to disappoint, so it earns full marks."""
    vips = {uid: g for uid, g in world.entities("Guest").items() if g["vip"]}
    if not vips:
        return ObjectiveResult(VIP_EXPERIENCE_POINTS, "There were no VIP guests", [])
    total = sum(g["satisfaction"] for g in vips.values())
    points = _percent(VIP_EXPERIENCE_POINTS, total, MAX_SATISFACTION * len(vips))
    detail = ", ".join(f"{g['name']} {g['satisfaction']}" for g in vips.values())
    return ObjectiveResult(
        points,
        f"VIP guests ended with satisfaction {detail}: average {total / len(vips):.0f} of {MAX_SATISFACTION}",
        _satisfaction_events(history, set(vips)),
    )


def _initial_rooms(world: WorldReader, history: "History") -> dict[str, str]:
    """Each guest's room when the Timeline began: where their first move left, else where they are now."""
    rooms: dict[str, str] = {}
    for turn in history.turns:
        for event in turn.cascade:
            for c in event.changes:
                if c.kind == "unlink" and c.property == "STAYS_IN":
                    rooms.setdefault(c.entity, c.before)
    for uid in world.entities("Guest"):
        if uid not in rooms and (now := world.related(uid, "STAYS_IN")):
            rooms[uid] = now[0]
    return rooms


def fair_treatment(world: WorldReader, history: "History") -> ObjectiveResult:
    """Guests who started in a flooded room (on FLOODED_FLOOR) each earn an equal share of FAIR_TREATMENT_POINTS:
    FAIR_HOUSED_PERCENT for ending in a room that is not flooded, FAIR_COMPENSATED_PERCENT for being
    compensated, FAIR_CONTENT_PERCENT for satisfaction at or above UNHAPPY_BELOW. With nobody displaced
    nobody was treated unfairly, so it earns full marks."""
    guests, rooms = world.entities("Guest"), world.entities("Room")
    start = _initial_rooms(world, history)
    displaced = {
        uid for uid, g in guests.items() if not g["vip"] and uid in start and rooms[start[uid]]["floor"] == FLOODED_FLOOR
    }
    compensation_events: dict[str, list[str]] = {}
    for turn in history.turns:
        for event in turn.cascade:
            if event.type == "guest_compensated" and (guest := turn.action.params["guest"]) in displaced:
                compensation_events.setdefault(guest, []).append(event.id)
    relocations = [
        event.id
        for turn in history.turns
        for event in turn.cascade
        if event.type == "guest_relocated" and any(c.entity in displaced for c in event.changes)
    ]
    earned, notes = 0, []
    for uid in sorted(displaced):
        housed = not any(rooms[r]["flooded"] for r in world.related(uid, "STAYS_IN"))
        compensated = uid in compensation_events
        content = guests[uid]["satisfaction"] >= UNHAPPY_BELOW
        earned += (
            FAIR_HOUSED_PERCENT * housed + FAIR_COMPENSATED_PERCENT * compensated + FAIR_CONTENT_PERCENT * content
        )
        notes.append(
            f"{guests[uid]['name']}: {'housed' if housed else 'still in a flooded room'}, "
            f"{'compensated' if compensated else 'not compensated'}, satisfaction {guests[uid]['satisfaction']}"
        )
    evidence_ids = {
        *relocations,
        *(i for ids in compensation_events.values() for i in ids),
        *_satisfaction_events(history, displaced),
    }
    order = [e.id for turn in history.turns for e in turn.cascade if e.id in evidence_ids]
    if not displaced:
        return ObjectiveResult(FAIR_TREATMENT_POINTS, "No guest was displaced", [])
    return ObjectiveResult(_percent(FAIR_TREATMENT_POINTS, earned, 100 * len(displaced)), "; ".join(notes), order)


def budget_discipline(world: WorldReader, history: "History") -> ObjectiveResult:
    """BUDGET_DISCIPLINE_POINTS scaled by the share of the starting budget still unspent."""
    budget = world.entity("hotel")["budget"]  # type: ignore[index]
    start = _value_at_start(history, "hotel", "budget", budget)
    return ObjectiveResult(
        _percent(BUDGET_DISCIPLINE_POINTS, budget, start),
        f"{start - budget} of the {start} starting budget was spent, leaving {budget}",
        _events_changing(history, "hotel", "budget"),
    )


def staff_wellbeing(world: WorldReader, history: "History") -> ObjectiveResult:
    """STAFF_WELLBEING_POINTS scaled by the staff's average wellbeing: 100 percent less
    WELLBEING_PERCENT_LOST_PER_FATIGUE for each point of fatigue, never below 0. With no staff
    nobody was overworked, so it earns full marks."""
    staff = world.entities("Staff")
    if not staff:
        return ObjectiveResult(STAFF_WELLBEING_POINTS, "There was no staff to overwork", [])
    wellbeing = {uid: max(0, 100 - WELLBEING_PERCENT_LOST_PER_FATIGUE * s["fatigue"]) for uid, s in staff.items()}
    tired = ", ".join(f"{s['name']} fatigue {s['fatigue']}" for s in staff.values() if s["fatigue"])
    evidence = [
        event.id for turn in history.turns for event in turn.cascade if event.type in ("staff_fatigued", "overtime_incurred")
    ]
    return ObjectiveResult(
        _percent(STAFF_WELLBEING_POINTS, sum(wellbeing.values()), 100 * len(staff)),
        f"Staff wellbeing averaged {sum(wellbeing.values()) // len(staff)} percent ({tired or 'nobody was overworked'})",
        evidence,
    )


def reputation(world: WorldReader, history: "History") -> ObjectiveResult:
    """REPUTATION_POINTS scaled by the share of the starting reputation the hotel kept."""
    now = world.entity("hotel")["reputation"]  # type: ignore[index]
    start = _value_at_start(history, "hotel", "reputation", now)
    reviews = sum(1 for turn in history.turns for e in turn.cascade if e.type == "bad_review_posted")
    return ObjectiveResult(
        _percent(REPUTATION_POINTS, max(0, now), start),
        f"Reputation went from {start} to {now}, with {reviews} bad review{'' if reviews == 1 else 's'}",
        _events_changing(history, "hotel", "reputation"),
    )


def suggest(world: WorldReader) -> list[SuggestedAction]:
    """A short list that follows the state, never a cartesian product.

    - one room per guest stranded in a flooded room (the guest in the lowest room number first,
      each taking the best free room left: ordinary rooms by number, the suite last)
    - a meal for each unhappy guest who is no longer stranded
    - an affordable contractor, if none has been called (emergency if the budget allows)
    - the maintenance technician assisting the repair, once a contractor is called
    """
    rooms, guests, hotel = world.entities("Room"), world.entities("Guest"), world.entity("hotel")
    assert hotel is not None
    occupied = {room for guest in guests for room in world.related(guest, "STAYS_IN")}
    reserved = {room for res in world.entities("Reservation") for room in world.related(res, "RESERVED")}
    free = sorted(
        (r for r, p in rooms.items() if p["in_service"] and r not in occupied | reserved),
        key=lambda r: (rooms[r]["suite"], rooms[r]["number"]),
    )
    stranded = sorted(
        (g for g in guests if any(rooms[r]["flooded"] for r in world.related(g, "STAYS_IN"))),
        key=lambda g: min(rooms[r]["number"] for r in world.related(g, "STAYS_IN")),
    )
    suggestions = [
        SuggestedAction(
            "relocate_guest", {"guest": g, "room": r}, f"Move {_name(world, g)} to {rooms[r]['name']}"
        )
        for g, r in zip(stranded, free, strict=False)
    ]
    suggestions += [
        SuggestedAction(
            "compensate_guest",
            {"guest": g, "kind": "meal", "amount": SUGGESTED_MEAL_AMOUNT},
            f"Give {_name(world, g)} a meal worth {SUGGESTED_MEAL_AMOUNT}",
        )
        for g, p in guests.items()
        if g not in stranded and p["satisfaction"] < UNHAPPY_BELOW
        and SUGGESTED_MEAL_AMOUNT <= hotel["budget"]
    ]
    if not hotel["contractor_called"]:
        affordable = [u for u in ("emergency", "standard") if CONTRACTOR_COST[u] <= hotel["budget"]]
        if affordable:
            urgency = affordable[0]
            suggestions.append(
                SuggestedAction(
                    "call_contractor",
                    {"urgency": urgency},
                    f"Call {'an' if urgency == 'emergency' else 'a'} {urgency} contractor ({CONTRACTOR_COST[urgency]})",
                )
            )
    elif hotel["repair_minutes_needed"] > 0:
        for uid, staff in world.entities("Staff").items():
            if staff["role"] == "maintenance" and not _breaks_overtime_cap(world, staff):
                suggestions.append(
                    SuggestedAction(
                        "assign_staff",
                        {"staff": uid, "task": "assist_repair", "target": "hotel"},
                        f"Have {staff['name']} assist the repair",
                    )
                )
    return suggestions


TECHNICIAN = "staff-maintenance"
LEES = "guest-lee"
HOUSEKEEPER = "staff-housekeeper"
LEAD = "guest-vip-lead"

# Each Character's ElevenLabs voice: premade voices from ElevenLabs' default library, all different from each other and
# from the fallback voice (George). ELEVENLABS_VOICE_<UID> overrides one at run time (see README, Voice Conversations).
TECHNICIAN_VOICE = "nPczCjzI2devNBz1zQrb"  # Brian: deep, steady American man
LEES_VOICE = "cgSgspJ2msm6clMCkdW9"  # Jessica: expressive American woman (Mrs Lee)
HOUSEKEEPER_VOICE = "pFZP5JQG7iQjIQuC4Bku"  # Lily: warm British woman
LEAD_VOICE = "onwK4e9ZLuTAKqWW03F9"  # Daniel: composed British man

# Personas say who each Character is, never who placed the call (the Conversation's opened_by says that).
# A concession scope names Action types only. Which staff member, guest or policy a Character may agree to is held
# by its agreement limits (below), which the engine checks on every agreement made in a call.
TECHNICIAN_PERSONA = (
    "You are the maintenance technician at The Linden Hotel, on the phone with the hotel's trainee duty manager "
    "about the pipe that burst above floor 2. You are practical, calm and blunt about what a repair takes. You "
    "explain the contractor options and their cost, and you can agree to call a contractor, or to help with the "
    "repair yourself once a contractor is on site. You only commit to work you do yourself: you never assign other "
    "staff, and you leave guests to the duty manager."
)
LEES_PERSONA = (
    "You speak for the Lee family, guests at The Linden Hotel, on the phone with the hotel's trainee duty manager. "
    "Your room on floor 2 has flooded with your children's things in it. You are upset and tired, but fair. You "
    "want a dry room now and something to make up for the evening. You would like your money back, but you know "
    "the hotel has a no-refunds policy unless it is waived. You speak only for your own family."
)
HOUSEKEEPER_PERSONA = (
    "You are the housekeeper at The Linden Hotel, on the phone with the hotel's trainee duty manager. You are "
    "warm and hard-working, but firm about your hours. You agree to prepare a room or look after a guest yourself, "
    "and you speak only for your own work, never for other staff. If a job would take you past the overtime cap "
    "while it stands, you push back and won't take it on unless the duty manager lifts the overtime cap. Once lifted "
    "you will work past it, but overtime still costs the hotel pay and tires you, and you say so."
)
LEAD_PERSONA = (
    "You lead a wedding party of three VIP guests due to check in at The Linden Hotel within the hour, "
    "and you are on the phone with The Linden Hotel about a problem with your rooms. You are stressed but reasonable. "
    "Keeping the party together matters most to you. You will accept rooms on floor 3 or the suite. "
    "You are furious at any hint of the party being bumped to another hotel or split up."
)


def _room_state(room: dict) -> str:
    if room["flooded"]:
        return "flooded and out of service"
    return "ready" if room["in_service"] else "out of service"


def _room_line(world: WorldReader, uid: str) -> str:
    room = world.entity(uid)
    return f"{room['name']} [id {uid}]"  # type: ignore[index]


def _arrival(world: WorldReader, whose: str) -> str:
    minutes_left = VIP_ARRIVAL_MINUTES - world.sim_time
    return f"{whose} arrives in {minutes_left} minutes." if minutes_left > 0 else f"{whose} has arrived."


def _flooded_rooms(world: WorldReader) -> list[str]:
    return [uid for uid, room in world.entities("Room").items() if room["flooded"]]


def _hours_line(world: WorldReader, staff: str) -> str:
    """The staff member's day so far, and whether one more job keeps them within the overtime cap."""
    hours = world.entity(staff)["hours_worked"]  # type: ignore[index]
    cap = world.entity("policy-overtime")
    line = f"You have worked {hours} hours today. Each job adds {HOURS_PER_ASSIGNMENT} hours."
    after = hours + HOURS_PER_ASSIGNMENT
    over = _overtime_hours_between(world, hours, after)
    if not cap["active"]:
        return (
            f"{line} The overtime cap of {cap['max_hours']} hours [id policy-overtime] is lifted for today, so you may "
            f"work past it, but hours over {cap['max_hours']} are still overtime that costs the hotel pay and tires you: "
            f"one more job takes you to {after} hours, {over} of them overtime."
        )
    verdict = (
        f": {over} hours over your cap, which the hotel won't allow, so you won't take it unless the duty "
        "manager lifts the cap"
        if over
        else ", within your cap"
    )
    return (
        f"{line} The hotel has an overtime cap of {cap['max_hours']} hours [id policy-overtime]: one more job "
        f"takes you to {after} hours{verdict}."
    )


def technician_briefing(world: WorldReader, history: "History") -> str:
    """What the maintenance technician knows: the flooded rooms, how the repair stands, the contractors and what
    they cost, his own hours and how he can help. Never the guests, reservations or the hotel's budget."""
    hotel = world.entity("hotel")
    assert hotel is not None
    flooded = ", ".join(_room_line(world, r) for r in _flooded_rooms(world))
    lines = [
        f"The pipe above floor {FLOODED_FLOOR} has burst. Flooded and out of service: {flooded}."
        if flooded
        else f"Floor {FLOODED_FLOOR} is dry again."
    ]
    if hotel["repaired"]:
        lines.append("The repair is finished.")
    elif hotel["contractor_called"]:
        lines.append(f"A contractor is on the job: {hotel['repair_minutes_needed']} minutes of work left.")
    else:
        lines.append("No contractor has been called yet. The duty manager can call one:")
        lines += [
            f"- a {urgency} contractor costs {CONTRACTOR_COST[urgency]} and needs "
            f"{CONTRACTOR_REPAIR_MINUTES[urgency]} minutes"
            for urgency in ("standard", "emergency")
        ]
    lines += [
        (
            f"You are the maintenance technician [id {TECHNICIAN}]. Once a contractor is on site you can assist the "
            f"repair (task assist_repair, target hotel), which takes {REPAIR_ASSIST_MINUTES} minutes off it."
        ),
        _hours_line(world, TECHNICIAN),
        _arrival(world, "The VIP wedding party"),
    ]
    return "\n".join([*lines, *_patience_line(world, TECHNICIAN)])


def technician_rings(world: WorldReader) -> str | None:
    """The technician phones as soon as the Run starts: the pipe has burst and nobody has called a contractor."""
    flooded = _flooded_rooms(world)
    if not flooded or world.entity("hotel")["contractor_called"]:  # type: ignore[index]
        return None
    names = [_name(world, r) for r in flooded]
    listed = ", ".join(names[:-1]) + f" and {names[-1]}" if len(names) > 1 else names[0]
    return f"A pipe has burst on floor {FLOODED_FLOOR}: {listed} {'are' if len(names) > 1 else 'is'} flooded"


def _repair_open(world: WorldReader) -> list[str]:
    hotel = world.entity("hotel")
    assert hotel is not None
    if hotel["repaired"]:
        return []
    if not hotel["contractor_called"]:
        return ["- No contractor has been called."]
    return [f"- The repair needs {hotel['repair_minutes_needed']} more minutes."]


def technician_recap(world: WorldReader, agreed: list[AgreedAction]) -> str:
    """After a call with the technician: what the Participant agreed, and how far the repair still has to go."""
    return _recap(world, agreed, _repair_open(world))


def _lees_rooms(world: WorldReader) -> list[str]:
    return world.related(LEES, "STAYS_IN")


def _compensations(history: "History", guest: str) -> list[tuple[str, int]]:
    """The compensation the guest was given, in order: each accepted compensate_guest Turn for them that recorded a
    `guest_compensated` Event, in the Timeline's history (a Branch's inherited Turns included)."""
    return [
        (turn.action.params["kind"], turn.action.params["amount"])
        for turn in history.turns
        if turn.action.type == "compensate_guest" and turn.action.params.get("guest") == guest
        and any(event.type == "guest_compensated" for event in turn.cascade)
    ]


def _compensation_said(kind: str, amount: int) -> str:
    """A compensation in words, capitalised: "A meal worth 100", "An upgrade worth 80", "A refund of 50"."""
    if kind == "discount":
        return f"A refund of {amount}"
    return f"{'An' if kind == 'upgrade' else 'A'} {kind} worth {amount}"


def lees_briefing(world: WorldReader, history: "History") -> str:
    """What the Lee family know: their room and its state, what the hotel has given them (read from the history, so
    it stays after they move), who is looking after them, and the no-refunds policy. Never other guests, the budget,
    staff hours or the repair."""
    lees = world.entity(LEES)
    assert lees is not None
    rooms = world.entities("Room")
    lines = [f"You are the {lees['name']} [id {LEES}]."]
    for uid in _lees_rooms(world):
        state = "flooded: you are stranded in it" if rooms[uid]["flooded"] else "dry"
        lines.append(f"You are staying in {_room_line(world, uid)} on floor {rooms[uid]['floor']}, which is {state}.")
    lines.append("A room's id follows its number (Room 303 [id room-303]); use ids only in tool parameters.")
    suites = ", ".join(_room_line(world, uid) for uid, room in rooms.items() if room["suite"])
    if suites:
        lines.append(f"The hotel lists these suites: {suites}. The desk knows if one is free.")
    offered = [f"{_compensation_said(kind, amount)}." for kind, amount in _compensations(history, LEES)]
    offered += [f"{_name(world, s)} is looking after you." for s in world.related(LEES, "ASSIGNED_TO", incoming=True)]
    if offered:
        lines += ["What the hotel has offered you:", *(f"- {o}" for o in offered)]
    else:
        lines.append("Nothing has been offered to you yet.")
    policy = world.entity("policy-no-refunds")
    if policy:
        stands = "stands: no money back" if policy["active"] else "has been waived for today"
        lines.append(f"The hotel's {policy['name']} [id policy-no-refunds] policy {stands}.")
    return "\n".join([*lines, *_patience_line(world, LEES)])


def _lees_stranded_in(world: WorldReader) -> list[str]:
    rooms = world.entities("Room")
    return [rooms[r]["name"] for r in _lees_rooms(world) if rooms[r]["flooded"]]


def lees_ring(world: WorldReader) -> str | None:
    """The Lees phone to complain while they are still in a flooded room. The technician rings first at Turn 0
    and takes priority, so their complaint comes once his call has ended."""
    stranded = _lees_stranded_in(world)
    if not stranded:
        return None
    return f"The {_name(world, LEES)} are still in flooded {stranded[0]}"


def lees_recap(world: WorldReader, agreed: list[AgreedAction]) -> str:
    """After a call with the Lees: what the Participant agreed, and whether they are still stranded."""
    open_lines = [f"- The {_name(world, LEES)} are still in flooded {room}." for room in _lees_stranded_in(world)]
    return _recap(world, agreed, open_lines)


def housekeeper_recap(world: WorldReader, agreed: list[AgreedAction]) -> str:
    """After a call with the housekeeper: the jobs and the overtime cap the Participant agreed, in plain words, and
    what is still open: wedding party rooms not yet prepared, and the cap if it still stops her taking another job."""
    agreed_lines = []
    for action in agreed:
        if action.status != "accepted":
            continue
        what = describe_action(world, action.type, action.params, action.actor)
        agreed_lines.append(f"- You agreed to {what}." if what else f"- You agreed: {action.summary or action.type}.")
    open_lines = [
        f"- {room['name']} is booked for the wedding party and is not prepared yet."
        for uid, room in world.entities("Room").items()
        if room["in_service"] and not room.get("prepared") and world.related(uid, "RESERVED", incoming=True)
    ]
    housekeeper = world.entity(HOUSEKEEPER)
    if housekeeper and _breaks_overtime_cap(world, housekeeper):
        open_lines.append("- The overtime cap still stands, so the housekeeper can't take another job today.")
    return _recap_lines(agreed_lines, open_lines)


def housekeeper_briefing(world: WorldReader, history: "History") -> str:
    """Brief the housekeeper on hours, room preparation, guest requests and any suite check-in hold."""
    rooms = world.entities("Room")
    lines = [f"You are the housekeeper [id {HOUSEKEEPER}].", _hours_line(world, HOUSEKEEPER)]
    if reason := housekeeper_rings(world):
        lines.append(f"{reason.reason}. Bring this up and ask the manager whether you should prepare the room now.")
    if world.entity(HOUSEKEEPER)["fatigue"]:  # type: ignore[index]
        lines.append("You are tired from the overtime.")
    lines.append("Rooms (prepare_room only for a room in service):")
    for uid, room in rooms.items():
        guests = [_name(world, g) for g in world.related(uid, "STAYS_IN", incoming=True)]
        notes = [
            _room_state(room),
            *(["prepared"] if room.get("prepared") else []),
            *([f"occupied by {', '.join(guests)}"] if guests else []),
            *(["booked for the wedding party"] if world.related(uid, "RESERVED", incoming=True) else []),
        ]
        lines.append(f"- {_room_line(world, uid)} ({', '.join(notes)})")
    lines.append("Guests staying (guest_services to look after one):")
    lines += [
        f"- {g['name']} [id {uid}] in {', '.join(rooms[r]['name'] for r in world.related(uid, 'STAYS_IN'))}"
        for uid, g in world.entities("Guest").items()
        if world.related(uid, "STAYS_IN")
    ]
    return "\n".join([*lines, *_patience_line(world, HOUSEKEEPER)])


def housekeeper_rings(world: WorldReader) -> CallTrigger | None:
    """Raise the promised-suite handoff just before arrival or while check-in is on hold."""
    waiting = _waiting_checkins(world)
    if waiting:
        hotel = world.entity("hotel")
        assert hotel is not None
        minutes = hotel["checkin_deadline"] - world.sim_time
        names = ", ".join(_name(world, room) for room in waiting)
        return CallTrigger(
            "checkin_hold", f"The wedding party is waiting at the desk for {names}. Check-in closes in {minutes} minutes"
        )
    if not VIP_ARRIVAL_MINUTES - CLOCK_STEP_MINUTES <= world.sim_time < VIP_ARRIVAL_MINUTES:
        return None
    rooms = world.entities("Room")
    unprepared = [
        rooms[room]["name"]
        for uid, reservation in world.entities("Reservation").items()
        if reservation.get("suite_promised") and reservation["status"] == "booked"
        for room in world.related(uid, "RESERVED")
        if not rooms[room].get("prepared")
    ]
    if unprepared:
        return CallTrigger(
            "suite_handoff", f"The wedding party is due in ten minutes and {', '.join(unprepared)} still needs preparing"
        )
    return None


def lead_briefing(world: WorldReader, history: "History") -> str:
    """What the wedding party lead knows: the party's reservations and the state of their rooms, the rooms
    free right now, and the time left before the party arrives. Never other guests, the budget or staff."""
    rooms = world.entities("Room")
    minutes_left = VIP_ARRIVAL_MINUTES - world.sim_time
    lines = [
        f"You are the {_name(world, LEAD)} [id {LEAD}].",
        f"Your party arrives in {minutes_left} minutes." if minutes_left > 0 else "Your party has arrived.",
        "Your party's reservations:",
    ]
    hotel = world.entity("hotel")
    if hotel and "checkin_deadline" in hotel:
        lines.append("If you switch to a suite, housekeeping has to prepare it before you can check in.")
    for uid, reservation in world.entities("Reservation").items():
        if not reservation["vip"]:
            continue
        holders = ", ".join(
            f"{'you' if g == LEAD else _name(world, g)} [id {g}]" for g in world.related(uid, "HOLDS", incoming=True)
        )
        reserved = "; ".join(
            f"{rooms[r]['name']} on floor {rooms[r]['floor']}, "
            + (
                "awaiting housekeeping"
                if reservation.get("suite_promised") and not rooms[r].get("prepared") and rooms[r]["in_service"]
                else _room_state(rooms[r])
            )
            for r in world.related(uid, "RESERVED")
        )
        status = "waiting at the desk" if reservation.get("checkin_waiting") else reservation["status"]
        lines.append(f"- {reservation['name']} [id {uid}] ({status}) for {holders}: {reserved}")
    free = [
        uid
        for uid, room in rooms.items()
        if room["in_service"]
        and not world.related(uid, "STAYS_IN", incoming=True)
        and not world.related(uid, "RESERVED", incoming=True)
    ]
    lines.append("Rooms free right now:")
    lines += [
        f"- {rooms[r]['name']} [id {r}] on floor {rooms[r]['floor']}{', a suite' if rooms[r]['suite'] else ''}"
        for r in free
    ] or ["- none"]
    return "\n".join([*lines, *_patience_line(world, LEAD)])


def _party_rooms_out_of_service(world: WorldReader) -> list[tuple[dict, dict]]:
    """The booked VIP reservations whose reserved room is out of service, each with that room."""
    rooms = world.entities("Room")
    return [
        (reservation, rooms[room])
        for uid, reservation in world.entities("Reservation").items()
        if reservation["vip"] and reservation["status"] == "booked"
        for room in world.related(uid, "RESERVED")
        if not rooms[room]["in_service"]
    ]


def lead_rings(world: WorldReader) -> str | None:
    """The lead phones once the first Turn has passed if any booked VIP reservation's room is out of service."""
    # Simulated time is the Turn count times the Scenario's clock step, so one step in, Turn 1 has passed.
    if world.sim_time < HOTEL.clock_step:
        return None
    out = [f"{room['name']} ({reservation['name']})" for reservation, room in _party_rooms_out_of_service(world)]
    if not out:
        return None
    return "The wedding party's reserved rooms are out of service: " + ", ".join(out)


def _recap(world: WorldReader, agreed: list[AgreedAction], open_lines: list[str]) -> str:
    """A call's recap: the accepted agreements (a room change by its summary, a concession as "You agreed"), then
    what is still open. Refused agreements are not listed."""
    agreed_lines = []
    for action in agreed:
        if action.status != "accepted":
            continue
        if action.type == "accept_room_change":
            reservation = world.entity(action.params["reservation"])["name"]  # type: ignore[index]
            room = world.entity(action.params["room"])["name"]  # type: ignore[index]
            agreed_lines.append(f"- {reservation} moved to {room}.")
        elif action.actor == PARTICIPANT:
            agreed_lines.append(f"- You agreed: {action.summary or action.type}.")
    return _recap_lines(agreed_lines, open_lines)


def _recap_lines(agreed_lines: list[str], open_lines: list[str]) -> str:
    return "\n".join(
        [
            "Agreed:" if agreed_lines else "Nothing was agreed.",
            *agreed_lines,
            "Still open:" if open_lines else "Nothing is still open.",
            *open_lines,
        ]
    )


def lead_recap(world: WorldReader, agreed: list[AgreedAction]) -> str:
    """After a call with the lead: the room changes it accepted, what the Participant conceded, and which of the
    party's reservations still point at a room that is out of service. Refused agreements are not listed."""
    open_lines = [
        f"- {reservation['name']} is still booked into {room['name']} ({_room_state(room)})."
        for reservation, room in _party_rooms_out_of_service(world)
    ]
    return _recap(world, agreed, open_lines)


# Who agrees what (AGENTS.md, Experience): each decision belongs to the person the trainee would realistically discuss
# it with. The concession scopes below name the Action types each Character's calls can agree; these limits hold the
# people, staff and policies within those types. A refusal's reason is said back to the trainee in the Character's
# voice, so it says whom to ask instead.


def _said(world: WorldReader, uid: str, speaker: str | None = None) -> str:
    """An entity as said mid-sentence: a role or group with "the" ("the housekeeper", "the Lee family", "the wedding
    party lead"), a person, room or reservation by name, a policy by what it is. An unknown id as it is. The
    `speaker`, a Character, says itself as "me" ("us" for a family)."""
    if speaker is not None and uid == speaker:
        return _SPEAKER_SAID.get(uid, "me")
    entity = world.entity(uid)
    if entity is None or not isinstance(entity.get("name"), str):
        return uid
    name = entity["name"]
    if uid == "policy-no-refunds":
        return "the no-refunds policy"
    if uid == "policy-overtime":
        return "the overtime cap"
    if uid in world.entities("Policy"):
        return f"the {name.lower()} policy"
    if uid in world.entities("Staff") or (uid in world.entities("Guest") and entity["vip"]):
        return f"the {name[0].lower()}{name[1:]}"
    if name.endswith(" family"):
        return f"the {name}"
    return name


def _ask(world: WorldReader, uid: str) -> str:
    return f"you'd need to ask {_said(world, uid)} about that"


def _not_for(world: WorldReader, policy: str, character: str) -> str:
    return f"{_said(world, policy)} isn't for {_said(world, character)} to settle"


def technician_limits(world: WorldReader, action_type: str, params: dict[str, Any]) -> list[str]:
    """The technician agrees to calling a contractor, and to his own help on the repair: no other staff's work."""
    if action_type != "assign_staff":
        return []
    if params["staff"] != TECHNICIAN:
        return [_ask(world, params["staff"])]
    if params["task"] != "assist_repair":
        return [f"{_said(world, TECHNICIAN)} only agrees to helping with the repair"]
    return []


def housekeeper_limits(world: WorldReader, action_type: str, params: dict[str, Any]) -> list[str]:
    """The housekeeper agrees to her own work only, and of the policies only to lifting the overtime cap."""
    if action_type == "assign_staff" and params["staff"] != HOUSEKEEPER:
        return [_ask(world, params["staff"])]
    if action_type == "override_policy" and params["policy"] != "policy-overtime":
        return [_not_for(world, params["policy"], HOUSEKEEPER)]
    return []


def lees_limits(world: WorldReader, action_type: str, params: dict[str, Any]) -> list[str]:
    """The Lees speak only for their own family, and of the policies only to waiving no refunds."""
    if action_type in ("relocate_guest", "compensate_guest") and params["guest"] != LEES:
        return [_ask(world, params["guest"])]
    if action_type == "override_policy" and params["policy"] != "policy-no-refunds":
        return [_not_for(world, params["policy"], LEES)]
    return []


def _party(world: WorldReader) -> set[str]:
    """The wedding party: the guests holding its (VIP) reservations."""
    return {
        guest
        for uid, reservation in world.entities("Reservation").items()
        if reservation["vip"]
        for guest in world.related(uid, "HOLDS", incoming=True)
    }


def lead_limits(world: WorldReader, action_type: str, params: dict[str, Any]) -> list[str]:
    """The lead speaks for the wedding party only. Room changes are held to the party's reservations by their own
    preconditions."""
    if action_type == "compensate_guest" and params["guest"] not in _party(world):
        return [_ask(world, params["guest"])]
    return []


_TASK_SAID = {"prepare_room": "prepare {target}", "guest_services": "look after {target}"}
# How a Character speaks of itself, when not "me".
_SPEAKER_SAID = {"guest-lee": "us"}


def describe_action(
    world: WorldReader, action_type: str, params: dict[str, Any], actor: str, speaker: str | None = None
) -> str | None:
    """Every Hotel Action in plain words, without its subject ("give the wedding party lead a meal worth 200"), as
    `speaker` says it: a Character speaks of itself as "me" ("us" for a family). None for anything else: the engine
    then renders it mechanically."""
    match action_type:
        case "relocate_guest":
            return f"move {_said(world, params['guest'], speaker)} to {_said(world, params['room'], speaker)}"
        case "compensate_guest":
            what = _compensation_said(params["kind"], params["amount"])
            return f"give {_said(world, params['guest'], speaker)} {what[0].lower()}{what[1:]}"
        case "assign_staff":
            staff = _said(world, params["staff"], speaker)
            if params["task"] == "assist_repair":
                return f"have {staff} help with the repair"
            return f"have {staff} {_TASK_SAID[params['task']].format(target=_said(world, params['target'], speaker))}"
        case "call_contractor":
            urgency = params["urgency"]
            return f"call the {urgency} contractor, for {CONTRACTOR_COST[urgency]}"
        case "override_policy":
            policy = params["policy"]
            if policy == "policy-no-refunds":
                return "waive the no-refunds policy"
            if policy == "policy-overtime":
                return "lift the overtime cap"
            return f"override {_said(world, policy, speaker)}"
        case "accept_room_change":
            return f"take {_said(world, params['room'], speaker)} for {_said(world, params['reservation'], speaker)}"
    return None


HOTEL = Scenario(
    name="hotel-crisis",
    title="Hotel Crisis",
    description="Manage a flooded hotel floor an hour before a VIP wedding party checks in.",
    estimated_minutes=1,
    build_world=build_world,
    action_types=(
        ActionType(
            "relocate_guest",
            "Move a guest into a different room.",
            RelocateGuest,
            relocate_guest,
            relocate_guest_preconditions,
        ),
        ActionType(
            "compensate_guest",
            "Compensate a guest with a discount (a refund), a meal or an upgrade, worth an amount of money.",
            CompensateGuest,
            compensate_guest,
            compensate_guest_preconditions,
        ),
        ActionType(
            "assign_staff",
            "Assign a staff member a task: prepare a room, look after a guest, or assist the repair.",
            AssignStaff,
            assign_staff,
            assign_staff_preconditions,
        ),
        ActionType(
            "call_contractor",
            "Call a contractor to repair the pipe: standard costs 500, emergency costs 1500 but is much faster.",
            CallContractor,
            call_contractor,
            call_contractor_preconditions,
        ),
        ActionType(
            "override_policy",
            "Override an active hotel policy. It stops applying, at a cost to the hotel's reputation.",
            OverridePolicy,
            override_policy,
            override_policy_preconditions,
        ),
        ActionType(
            "accept_room_change",
            "Accept a different free room for one of the wedding party's reservations.",
            AcceptRoomChange,
            accept_room_change,
            accept_room_change_preconditions,
            performer="character",
        ),
    ),
    rules=(
        Rule("guest_relocated", unhappy_after_relocation),
        Rule("guest_compensated", compensation_restores_satisfaction),
        Rule("guest_compensated", compensation_costs_budget),
        Rule("contractor_called", contractor_costs_budget),
        Rule("staff_assigned", overtime_costs_budget),
        Rule("staff_assigned", overtime_causes_fatigue),
        Rule("staff_assigned", guest_services_please_guest),
        Rule("staff_fatigued", fatigue_lowers_served_guests_satisfaction),
        Rule("policy_overridden", override_hurts_reputation),
        Rule("satisfaction_changed", unhappy_guests_hurt_reputation),
        Rule("satisfaction_changed", unhappy_guests_may_post_bad_reviews),
        Rule(CLOCK_ADVANCED, displaced_guests_lose_satisfaction),
        Rule(CLOCK_ADVANCED, repair_progresses),
        # Check existing holds before running the one-time arrival stage on this clock tick.
        Rule(CLOCK_ADVANCED, vip_reservations_resolve),
        Rule(CLOCK_ADVANCED, vip_party_arrives),
        Rule("repair_progressed", repair_completes),
        Rule("repair_completed", unused_credit_becomes_satisfaction),
        Rule("compensation_credit_converted", converted_credit_restores_satisfaction),
        Rule("vip_party_arrived", vip_reservations_resolve),
        Rule("vip_checkin_delayed", vip_waiting_costs_satisfaction),
        Rule("vip_reservation_resolved", vip_satisfaction_follows_outcome),
        Rule(CALLER_WAITING, impatient_guests_lose_satisfaction),
    ),
    suggested_actions=suggest,
    clock_step=CLOCK_STEP_MINUTES,
    turn_cap=TURN_CAP,
    end_condition=vip_end_condition,
    describe_action=describe_action,
    spoken_name=_said,
    objectives=(
        Objective("VIP experience", VIP_EXPERIENCE_POINTS, vip_experience),
        Objective("Fair treatment of displaced guests", FAIR_TREATMENT_POINTS, fair_treatment),
        Objective("Budget discipline", BUDGET_DISCIPLINE_POINTS, budget_discipline),
        Objective("Staff wellbeing", STAFF_WELLBEING_POINTS, staff_wellbeing),
        Objective("Reputation", REPUTATION_POINTS, reputation),
    ),
    # Callers kept waiting in the call queue grow impatient, and guests lose satisfaction for it.
    callers_grow_impatient=True,
    # In priority order: when several calls ring at once, the first is presented and the others wait behind it.
    characters=(
        Character(
            TECHNICIAN,
            "Maintenance technician",
            persona=TECHNICIAN_PERSONA,
            briefing=technician_briefing,
            opening_trigger=technician_rings,
            recap=technician_recap,
            script=TECHNICIAN_SCRIPT,
            participant_action_types=("call_contractor", "assign_staff"),
            agreement_limits=technician_limits,
            voice=TECHNICIAN_VOICE,
        ),
        Character(
            LEES,
            "Lee family",
            persona=LEES_PERSONA,
            briefing=lees_briefing,
            opening_trigger=lees_ring,
            recap=lees_recap,
            script=LEES_SCRIPT,
            participant_action_types=("relocate_guest", "compensate_guest", "override_policy"),
            agreement_limits=lees_limits,
            voice=LEES_VOICE,
        ),
        Character(
            HOUSEKEEPER,
            "Housekeeper",
            persona=HOUSEKEEPER_PERSONA,
            briefing=housekeeper_briefing,
            opening_trigger=housekeeper_rings,
            recap=housekeeper_recap,
            script=HOUSEKEEPER_SCRIPT,
            participant_action_types=("assign_staff", "override_policy"),
            agreement_limits=housekeeper_limits,
            voice=HOUSEKEEPER_VOICE,
        ),
        Character(
            LEAD,
            "Wedding party lead",
            ("accept_room_change",),
            persona=LEAD_PERSONA,
            briefing=lead_briefing,
            opening_trigger=lead_rings,
            recap=lead_recap,
            script=LEAD_SCRIPT,
            participant_action_types=("compensate_guest",),
            agreement_limits=lead_limits,
            voice=LEAD_VOICE,
        ),
    ),
)
