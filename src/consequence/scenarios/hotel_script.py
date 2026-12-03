"""The cast's scripted calls: a few committed lines and their agreements, as plain data.

Scripted mode plays them with no LLM, and the demo store's calls are built from them. They are deliberately
short; richer story content is written later. Played in order (the technician rings at Turn 0, the Lees once
his call ends, the lead after that, then the trainee reaches the housekeeper) and with every agreement
confirmed, they take one Turn each and reach all six Action types before the VIP party arrives:

    Turn 1-2  technician  call_contractor (standard), assign_staff (he assists the repair)
    Turn 3-4  Lees        compensate_guest (a meal), relocate_guest (to Room 303)
    Turn 5    lead        accept_room_change (Reservation 202 to Suite 501)
    Turn 6    housekeeper override_policy (the overtime cap); the party arrives and the Timeline ends

The standard contractor keeps floor 2 flooded, so the Lees and the lead still have reason to ring. The
housekeeper's last agreement (preparing Suite 501) is reached when her call comes earlier in the day.

Every agreement except the lead's is a concession: a Participant Action type, so the Participant performs it.
"""

from consequence.scenario import ScriptedExchange, ScriptedProposal

TECHNICIAN_SCRIPT = (
    ScriptedExchange(
        "I'm here. How bad is it?",
        "The pipe above floor 2 has burst. Rooms 201 to 204 are flooded and out of service. A standard contractor "
        "is 500 and needs two hours; an emergency crew is 1500 and done in twenty minutes.",
    ),
    ScriptedExchange(
        "We can't spend 1500. Call the standard contractor.",
        "Right, I'm calling the standard contractor now.",
        ScriptedProposal("call_contractor", {"urgency": "standard"}, "Call the standard contractor."),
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
    ),
    ScriptedExchange(
        "We have a no-refunds policy, but dinner tonight is on us, worth 100.",
        "Dinner, fine. That's something.",
        ScriptedProposal(
            "compensate_guest", {"guest": "guest-lee", "kind": "meal", "amount": 100}, "A meal for the Lees, worth 100."
        ),
    ),
    ScriptedExchange(
        "And I'm moving you to Room 303 right away.",
        "Room 303. Thank you, we'll take it.",
        ScriptedProposal("relocate_guest", {"guest": "guest-lee", "room": "room-303"}, "Move the Lees to Room 303."),
    ),
)

# After Turn 1 the Lees sit in Room 303, so Suite 501 is the free, in-service room the lead accepts.
LEAD_SCRIPT = (
    ScriptedExchange(
        "Front desk here. I know Reservation 202's room is flooded. What would work for your party?",
        "We must stay together, and we won't be sent to another hotel. A suite would do.",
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
        "I need Suite 501 made up for the wedding party, and then someone with the Lee family.",
        "That's two jobs, eight more hours on top of the six I've done, and my cap is ten. I'll do one, not both, "
        "unless you lift the overtime cap.",
    ),
    ScriptedExchange(
        "I'll lift the overtime cap for today.",
        "Then I'll stay on.",
        ScriptedProposal("override_policy", {"policy": "policy-overtime"}, "Lift the overtime cap for today."),
    ),
    ScriptedExchange(
        "Start with Suite 501, please.",
        "Suite 501, on it.",
        ScriptedProposal(
            "assign_staff",
            {"staff": "staff-housekeeper", "task": "prepare_room", "target": "room-501"},
            "The housekeeper prepares Suite 501.",
        ),
    ),
)
