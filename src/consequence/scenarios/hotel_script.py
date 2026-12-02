"""The wedding party lead's scripted call: a few committed lines and one agreement, as plain data.

Scripted mode plays it with no LLM, and the demo store's call is built from it. It is deliberately minimal;
richer story content is written later. After Turn 1 the Lees sit in Room 303, so Suite 501 is the free,
in-service room the lead accepts for Reservation 202.
"""

from consequence.scenario import ScriptedExchange, ScriptedProposal

LEAD_SCRIPT = (
    ScriptedExchange(
        "Thanks for calling back. I know Reservation 202's room is flooded. What would work for your party?",
        "We must stay together, and we won't be sent to another hotel. A room on floor 3 or the suite would do.",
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
