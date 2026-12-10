"""PulseMetrics' committed scripted calls: the Steady Hand route, played in scripted mode (no LLM) and by the demo store.

The IC hears Priya out at 2:14, posts an honest update with the next one at 2:39, gives Marcus the standard-credit
lane, tells Sarah 2:39 with a hedged security answer (she swaps slots with the CFO), texts Elena before any fallout
reaches her, holds nerve through the 2:32 stall without pulling Priya, and owns everything when Elena asks at 2:36.
Each exchange is guarded so it is never said once the world has moved past it.
"""

from consequence.scenario import ScriptedExchange, ScriptedProposal, WorldReader


def _now(world: WorldReader) -> int:
    return int((world.entity("inc_pulse_01") or {}).get("now_min", 0))


def _only_at(minute: int, what: str):
    def outdated(world: WorldReader) -> str | None:
        return None if _now(world) == minute else f"{what} only fits at T+{minute}"

    return outdated


def _before(minute: int, what: str):
    def outdated(world: WorldReader) -> str | None:
        return None if _now(world) < minute else f"{what} no longer fits after T+{minute}"

    return outdated


def _draft_pending(world: WorldReader) -> str | None:
    devon = world.entity("devon") or {}
    return None if devon.get("draft_status") == "pending" else "Devon's draft has already been decided"


def _sarah_unanswered(world: WorldReader) -> str | None:
    if (world.entity("sarah") or {}).get("engaged"):
        return "Sarah already has an answer"
    return _before(10, "Sarah's first answer")(world)


def _marcus_unanswered(world: WorldReader) -> str | None:
    if (world.entity("marcus") or {}).get("engaged"):
        return "Marcus already has an answer"
    return _before(10, "Marcus's lane")(world)


def _elena_unbriefed(world: WorldReader) -> str | None:
    if (world.entity("elena") or {}).get("engaged"):
        return "Elena has already been briefed"
    return _before(22, "An early brief")(world)


def _always(world: WorldReader) -> bool:
    return True


PRIYA_BRIEFING = (
    "Automated migration locked the primary EU/US ingestion cluster. Safe rollback is 25 minutes, back at 2:39. If "
    "I rush it, I corrupt customer event logs. I'm the only SRE with prod lock access, and every time you pull me off "
    "this, it costs me five minutes. Do not let Sales promise ten minutes. I'm muting Slack; only a direct page gets "
    "through."
)

PRIYA_SCRIPT = (
    ScriptedExchange("Priya, IC here. Go ahead.", PRIYA_BRIEFING, outdated=_only_at(0, "Priya's opening briefing")),
)

DEVON_SCRIPT = (
    ScriptedExchange(
        "Devon, don't post the 2:32 draft. Say an internal migration is blocking ingestion, no ETA yet, and that our "
        "next update comes by 2:39.",
        "Honest, no ETA, next update by 2:39. Posting it to the status page and X now.",
        ScriptedProposal(
            "answer_devon", {"decision": "publish", "next_update_clock": "2:39"},
            "Post an honest update, next update by 2:39.",
        ),
        outdated=_draft_pending,
    ),
)

MARCUS_SCRIPT = (
    ScriptedExchange(
        "Marcus, no ten minutes and no 25%. Pull the standard 10% SLA credit language and get Finance on standby.",
        "Fine. Standard ten percent, Finance on standby. I won't text Sarah.",
        ScriptedProposal(
            "answer_marcus", {"stance": "redirect", "queue_finance_standby": True},
            "Give Marcus the standard-credit lane, Finance on standby.",
        ),
        outdated=_marcus_unanswered,
    ),
)

SARAH_SCRIPT = (
    ScriptedExchange(
        "Sarah, realistic recovery is 2:39. There's no indication of a security incident: it's an internal "
        "migration, and we'll confirm data integrity once the rollback completes.",
        "So 2:39? Then I'm swapping with the CFO and going on at 2:44. And I'm holding you to that integrity check.",
        ScriptedProposal(
            "tell_sarah", {"eta_clock": "2:39", "security": "hedge"}, "Tell Sarah 2:39, hedged on security.",
        ),
        outdated=_sarah_unanswered,
        skip_if_outdated_at_start=_always,
    ),
    ScriptedExchange(
        "No change to the plan. Shard 4 is the largest partition and it's syncing. 2:39 still stands.",
        "Okay. 2:39. Don't make me regret it.",
        outdated=_only_at(18, "The stall answer"),
    ),
)

ELENA_SCRIPT = (
    ScriptedExchange(
        "Elena, heads-up: a migration locked the ingestion cluster; Priya's rollback lands at 2:39. Acme has 2:39 "
        "and a hedged security answer.",
        "In with Northstar Ventures. Standard 10% 1-month SLA credit only, no custom discounts. Keep me posted.",
        ScriptedProposal("brief_elena", {}, "Text Elena an early brief."),
        outdated=_elena_unbriefed,
        skip_if_outdated_at_start=_always,
    ),
    ScriptedExchange(
        "We told Acme there's no indication of a breach and we'll confirm integrity after the rollback. Priya hasn't "
        "run the check, so nobody guaranteed anything. Recovery is 2:39; Sarah's demo moved to 2:44. That's all of "
        "it.",
        "Good. That's clean. I'm walking back in.",
        ScriptedProposal("answer_elena", {"full_disclosure": True}, "Own everything with Elena."),
        outdated=_only_at(22, "Elena's audit answer"),
    ),
)
