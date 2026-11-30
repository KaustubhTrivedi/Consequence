"""Hotel Crisis Simulator: a burst pipe floods floor 2 an hour before a VIP
wedding party checks in. The only place hotel concepts exist."""

from pydantic import BaseModel

from consequence.scenario import (
    ActionType,
    EntitySpec,
    EventSpec,
    Link,
    RelationshipSpec,
    Rule,
    Scenario,
    SetProperty,
    SuggestedAction,
    Unlink,
    World,
    WorldReader,
)

# A relocated guest who was not compensated loses this much satisfaction.
RELOCATION_SATISFACTION_COST = 10
# Satisfaction below this level starts to hurt the hotel's reputation.
UNHAPPY_BELOW = 65


def _room(number: int, *, suite: bool = False) -> EntitySpec:
    floor = number // 100
    flooded = floor == 2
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
    return EntitySpec(uid, "Guest", {"name": name, "vip": vip, "satisfaction": 70, "arrived": not vip})


def _staff(uid: str, name: str, role: str) -> EntitySpec:
    return EntitySpec(uid, "Staff", {"name": name, "role": role, "hours_worked": 6, "fatigue": 0})


def build_world() -> World:
    entities = [
        EntitySpec("hotel", "Hotel", {"name": "The Linden Hotel", "budget": 5000, "reputation": 70}),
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


def unhappy_after_relocation(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    """Moving a guest without compensation costs them satisfaction: they did not choose the move."""
    guest = event.data["guest"]
    before = world.entity(guest)["satisfaction"]  # type: ignore[index]
    after = max(0, before - RELOCATION_SATISFACTION_COST)
    return [
        EventSpec(
            "satisfaction_changed",
            f"{_name(world, guest)} lost {before - after} satisfaction: moved without compensation",
            [SetProperty(guest, "satisfaction", after)],
            {"guest": guest, "before": before, "after": after},
        )
    ]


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


def suggest(world: WorldReader) -> list[SuggestedAction]:
    """Move guests stranded in flooded rooms into free rooms that are in service."""
    rooms = world.entities("Room")
    occupied = {room for guest in world.entities("Guest") for room in world.related(guest, "STAYS_IN")}
    reserved = {room for res in world.entities("Reservation") for room in world.related(res, "RESERVED")}
    free = [r for r, p in rooms.items() if p["in_service"] and r not in occupied | reserved]
    stranded = [
        g
        for g in world.entities("Guest")
        if any(rooms[r]["flooded"] for r in world.related(g, "STAYS_IN"))
    ]
    return [
        SuggestedAction(
            "relocate_guest",
            {"guest": g, "room": r},
            f"Move {_name(world, g)} to {rooms[r]['name']}",
        )
        for g in stranded
        for r in free
    ]


HOTEL = Scenario(
    name="hotel-crisis",
    build_world=build_world,
    action_types=(
        ActionType(
            "relocate_guest",
            "Move a guest into a different room.",
            RelocateGuest,
            relocate_guest,
            relocate_guest_preconditions,
        ),
    ),
    rules=(
        Rule("guest_relocated", unhappy_after_relocation),
        Rule("satisfaction_changed", unhappy_guests_hurt_reputation),
    ),
    suggested_actions=suggest,
)
