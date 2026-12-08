"""Scripted calls use the same validated Actions as live calls.

The standard route takes eight Turns. The technician calls the contractor and
assists. The Lees get dinner and a dry room. The wedding lead accepts Suite 501
on Turn 5, which brings housekeeping onto the line. The final three decisions
use the housekeeper's last regular hours to help the Lees, lift the overtime
cap after check-in stalls, and get the suite ready before check-in closes.
"""

from consequence.scenario import ScriptedExchange, ScriptedProposal, WorldReader


def _contractor_called(world: WorldReader) -> str | None:
    return "A contractor has already been called" if world.entity("hotel")["contractor_called"] else None  # type: ignore[index]


def _lees_moved(world: WorldReader) -> str | None:
    rooms = world.entities("Room")
    stranded = any(rooms[r]["flooded"] for r in world.related("guest-lee", "STAYS_IN"))
    return None if stranded else "The Lee family are no longer in a flooded room"


def _no_refunds_active(world: WorldReader) -> str | None:
    return None if world.entity("policy-no-refunds")["active"] else "The no-refunds policy has been waived"  # type: ignore[index]


def _reservation_202_fine(world: WorldReader) -> str | None:
    rooms = world.entities("Room")
    out = any(not rooms[r]["in_service"] for r in world.related("res-202", "RESERVED"))
    return None if out else "Reservation 202 is no longer booked into a room out of service"


def _housekeeper_not_at_six_hours(world: WorldReader) -> str | None:
    hours = world.entity("staff-housekeeper")["hours_worked"]  # type: ignore[index]
    if not world.entity("policy-overtime")["active"]:  # type: ignore[index]
        return "The overtime cap has already been lifted"
    return None if hours == 6 else f"The housekeeper has worked {hours} hours, not 6"


def _overtime_lifted(world: WorldReader) -> str | None:
    return None if world.entity("policy-overtime")["active"] else "The overtime cap has already been lifted"  # type: ignore[index]


def _suite_still_owed(world: WorldReader) -> bool:
    reservation, suite = world.entity("res-202"), world.entity("room-501")
    return bool(
        reservation and reservation.get("suite_promised") and reservation["status"] == "booked"
        and "room-501" in world.related("res-202", "RESERVED") and suite and not suite.get("prepared")
    )


TECHNICIAN_SCRIPT = (
    ScriptedExchange(
        "I'm here. How bad is it?",
        "The pipe above floor 2 has burst. Rooms 201 to 204 are flooded and out of service. A standard contractor "
        "is 500 and needs two hours; an emergency crew is 1500 and done in twenty minutes.",
        outdated=_contractor_called,
    ),
    ScriptedExchange(
        "We can't spend 1500. Call the standard contractor.",
        "Right, I'm calling the standard contractor now.",
        ScriptedProposal("call_contractor", {"urgency": "standard"}, "Call the standard contractor."),
        outdated=_contractor_called,
    ),
    ScriptedExchange(
        "And once they're here, give them a hand yourself.",
        "Will do. I'll work the pipe with them and shave some time off.",
        ScriptedProposal(
            "assign_staff",
            {"staff": "staff-maintenance", "task": "assist_repair", "target": "hotel"},
            "The technician assists the repair.",
        ),
    ),
)

LEES_SCRIPT = (
    ScriptedExchange(
        "Mrs Lee, I'm so sorry. What do you need?",
        "We're still in Room 203 and there's water everywhere. We want our money back and a dry room, now.",
        outdated=_lees_moved,
    ),
    ScriptedExchange(
        "We have a no-refunds policy, but dinner tonight is on us, worth 100.",
        "Dinner, fine. That's something.",
        ScriptedProposal(
            "compensate_guest", {"guest": "guest-lee", "kind": "meal", "amount": 100}, "A meal for the Lees, worth 100."
        ),
        outdated=_no_refunds_active,
    ),
    ScriptedExchange(
        "And I'm moving you to Room 303 right away.",
        "Room 303. Thank you, we'll take it.",
        ScriptedProposal("relocate_guest", {"guest": "guest-lee", "room": "room-303"}, "Move the Lees to Room 303."),
        outdated=_lees_moved,
    ),
)

# After Turn 1 the Lees sit in Room 303, so Suite 501 is the free, in-service room the lead accepts.
LEAD_SCRIPT = (
    ScriptedExchange(
        "Front desk here. I know Reservation 202's room is flooded. What would work for your party?",
        "We must stay together, and we won't be sent to another hotel. A suite would do.",
        outdated=_reservation_202_fine,
    ),
    ScriptedExchange(
        "I can put Reservation 202 in Suite 501.",
        "Suite 501 works for us. We accept it.",
        ScriptedProposal(
            "accept_room_change",
            {"reservation": "res-202", "room": "room-501"},
            "The lead takes Suite 501 for Reservation 202.",
        ),
    ),
)

HOUSEKEEPER_SCRIPT = (
    ScriptedExchange(
        "Can you help the Lees and get Suite 501 ready?",
        "I've worked six hours. I can do one more job before I hit my cap. Which comes first?",
        outdated=_housekeeper_not_at_six_hours,
        skip_if_outdated_at_start=_suite_still_owed,
    ),
    ScriptedExchange(
        "Get the Lees some dry towels and help them settle in first.",
        "I'll look after them. If 501 still needs turning over after that, I'll be into overtime.",
        ScriptedProposal(
            "assign_staff",
            {"staff": "staff-housekeeper", "task": "guest_services", "target": "guest-lee"},
            "The housekeeper looks after the Lees.",
        ),
        outdated=_housekeeper_not_at_six_hours,
        skip_if_outdated_at_start=_suite_still_owed,
    ),
    ScriptedExchange(
        "Suite 501 needs to be ready. I'm lifting your overtime cap for today.",
        "That's four hours of overtime for the suite. I can stay, but I'm going to feel it.",
        ScriptedProposal("override_policy", {"policy": "policy-overtime"}, "Lift the overtime cap for today."),
        outdated=_overtime_lifted,
        skip_if_outdated_at_start=_suite_still_owed,
    ),
    ScriptedExchange(
        "Please turn over Suite 501 now.",
        "I'll get it ready and let the desk know when they can hand over the key.",
        ScriptedProposal(
            "assign_staff",
            {"staff": "staff-housekeeper", "task": "prepare_room", "target": "room-501"},
            "The housekeeper prepares Suite 501.",
        ),
    ),
)
