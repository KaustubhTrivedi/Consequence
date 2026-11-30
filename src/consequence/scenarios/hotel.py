"""Hotel Crisis Simulator: a burst pipe floods floor 2 an hour before a VIP
wedding party checks in. The only place hotel concepts exist."""

from consequence.scenario import EntitySpec, RelationshipSpec, Scenario, World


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


HOTEL = Scenario(name="hotel-crisis", build_world=build_world)
