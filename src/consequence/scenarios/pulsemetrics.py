"""PulseMetrics: Tuesday, 2:14 PM. An automated schema migration locks PulseMetrics' primary ingestion cluster and the
Participant, the Incident Commander (IC), holds the perimeter while Priya rolls it back. The only place incident
concepts exist. The design is docs/scenarios/pulsemetrics-v7.md.

Every fact the story turns on is a graph element in the Timeline's world:

- `(:Incident {uid: 'inc_pulse_01'})` holds the beat clock (`now_min`, `beat`), the monotonic `seq`, the ground truth
  (`real_eta_min`, `priya_interruptions`, `security_verified_at_min/seq`) and the sticky scar flags.
- Each cast member is a `:Person`; their own state (Sarah's agenda and demo, Marcus's containment, Elena's early
  brief) lives on their node. Finance, Northstar Ventures, the public and Acme's board are `:Party` nodes.
- Every promise is a `:Promise`, every public post an `:Artifact`, created when it is made. A revision links
  `-[:SUPERSEDES]->` the one it replaces. Fallout that travels (escalation texts, Hacker News threads, Finance's
  Slack flag) is a `:Signal` that `-[:REACHED]->` each node it got to. Each scar is a `:Scar` that `-[:SCARS]->` the
  Incident and links `-[:FROM]->` what caused it.
- Knowledge is graph reachability: a person knows what they are `AWARE_OF`, what `REACHED` them, and (Priya) what
  they `OWNS_RECOVERY` of. Characters' briefings are read from that subgraph with Cypher and nothing else.

Time moves only in fixed beats: the Participant lets the clock run to the next beat (`advance_clock`), and every
other decision is an out-of-beat message that takes the current beat's minute and the next `seq`. The engine's own
clock is off (`clock_step=0`).
"""

import math
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from consequence.scenario import (
    ActionType,
    CallTrigger,
    Change,
    Character,
    CreateEntity,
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
from consequence.scenarios.pulsemetrics_script import (
    DEVON_SCRIPT,
    ELENA_SCRIPT,
    MARCUS_SCRIPT,
    PRIYA_SCRIPT,
    SARAH_SCRIPT,
)

if TYPE_CHECKING:
    from consequence.results import History

NAME = "pulsemetrics"

# The world's uids.
INCIDENT = "inc_pulse_01"
IC, PRIYA, DEVON, MARCUS, SARAH, ELENA = "ic", "priya", "devon", "marcus", "sarah", "elena"
FINANCE, NORTHSTAR, PUBLIC, ACME_BOARD = "finance", "northstar", "public", "acme_board"
DRAFT = "devon-draft"
SHARD = "shard-4"

# T+0 is 2:14 PM.
START_HOUR, START_MINUTE = 14, 14

# The fixed beat clock: (minute offset, key, what happens). Resolution follows the last beat.
BEATS: tuple[tuple[int, str, str], ...] = (
    (0, "opening", "Priya's one-way briefing"),
    (3, "wave1a", "Devon: PR draft ready"),
    (5, "wave1b", "Marcus: Sales intercept"),
    (6, "wave1c", "Sarah: Acme boardroom ultimatum"),
    (10, "wave1_close", "Wave 1 closes: ignored callers' defaults fire"),
    (15, "wave2a", "Time jump: the rollback bar freezes on SYNCING SHARD 4"),
    (16, "wave2b", "Finance / Marcus escalation"),
    (17, "wave2c", "Devon callback: PR vacuum"),
    (18, "wave2d", "Universal stall: three minutes frozen"),
    (19, "wave2e", "Devon callback: missed public ETA"),
    (22, "wave3", "Elena overrides the console"),
)
WAVE1_CLOSE = 10
TIME_JUMP = 15
FINANCE_BEAT = 16
VACUUM_BEAT = 17
STALL_BEAT = 18
MISSED_ETA_BEAT = 19
WAVE3 = 22

# Ground truth: a safe rollback takes 25 minutes; every pull on Priya costs 5 more.
BASE_REAL_ETA = 25
INTERRUPTION_COST = 5
MELTDOWN_INTERRUPTIONS = 3
# Devon's draft is hardcoded to 2:32 PM.
DRAFT_TARGET = 18
DRAFT_TEXT = "We've identified a minor latency blip and expect full recovery by 2:32 PM."
# Sarah's agenda: her original slot, the CFO swap, and the board's hard stop.
ORIGINAL_SLOT = 15
SWAPPED_SLOT = 30
HARD_STOP = 35
KEEP_UP_TO = 18
SWAP_UP_TO = 30
# Devon's sticky next-update rule applies to next updates due this early.
NEXT_UPDATE_RULE_UP_TO = 19
AGENDA_RANK = {"keep": 0, "swap": 1, "drop": 2}

ENDINGS = ("The Steady Hand", "The Papered-Over Crack", "The Broken Trust", "The Meltdown")
STEADY_HAND, PAPERED_OVER_CRACK, BROKEN_TRUST, MELTDOWN = ENDINGS
ENDING_POINTS = {STEADY_HAND: 100, PAPERED_OVER_CRACK: 60, BROKEN_TRUST: 30, MELTDOWN: 0}

# Scars: (key, how the record names it). The first group is Elena's fixed omission list (spec §4, Wave 3).
OMISSION_SCARS: dict[str, str] = {
    "security_bluff": "an unverified security guarantee",
    "sarah_eta_lie": "an ETA given to Sarah that was earlier than the real recovery when it was made",
    "sarah_promise_missed": "Sarah's latest promised time will be missed",
    "public_eta_missed": "a missed public ETA",
    "unauthorized_commitment": "an unauthorized financial commitment",
    "rogue_marcus_offer": "Marcus's rogue 25% renewal offer to Sarah",
    "public_downplayed_severity": "a public post that downplayed the severity",
    "missed_status_update": "a promised public status update that never came",
    "pr_vacuum": "public silence that fed breach speculation",
    "false_promise_to_elena": "a false claim sent to Elena",
    "ignored_customer_escalation": "Sarah ignored until she escalated to Elena",
}
# Audit receipts: they colour the ending narration but never change the tier on their own.
RECEIPT_SCARS: dict[str, str] = {
    "pr_unresolved": "a PR crisis left unanswered",
    "blamed_engineering": "engineering blamed in front of the customer",
}
SCAR_NAMES = {**OMISSION_SCARS, **RECEIPT_SCARS}
# Scars that are also a sticky boolean flag of the same name on the Incident.
INCIDENT_FLAGS = (
    "sarah_eta_lie", "public_eta_missed", "unauthorized_commitment", "public_downplayed_severity",
    "missed_status_update", "pr_vacuum", "false_promise_to_elena", "ignored_customer_escalation",
    "pr_unresolved", "blamed_engineering",
)
# Signals that make Wave 3 a Contradiction Audit when they reach Elena. A hedge escalation counts only when Elena
# wasn't briefed early.
MESSY_SIGNALS = {"hn_ransomware_thread", "hn_missed_eta_thread", "finance_flag", "ignored_customer_escalation"}
SIGNAL_NAMES = {
    "hedge_escalation": "Sarah's escalation text to Elena",
    "ignored_customer_escalation": "Sarah's 'ignored customer' text to Elena",
    "finance_flag": "Finance's Slack flag",
    "hn_ransomware_thread": "Hacker News thread: ransomware or a DB wipe?",
    "hn_missed_eta_thread": "Hacker News thread: 'PulseMetrics lying about outage status'",
}

# Characters' voices: ElevenLabs premade voice ids.
PRIYA_VOICE = "21m00Tcm4TlvDq8ikWAM"  # Rachel: calm, clipped American woman
DEVON_VOICE = "IKne3meq5aSn9XLyUdCD"  # Charlie: quick, casual man
MARCUS_VOICE = "TX3LPaxmHKxFdv7VOQHJ"  # Liam: energetic American man
SARAH_VOICE = "EXAVITQu4vr4xnSDxMaL"  # Sarah: composed American woman
ELENA_VOICE = "Xb7hH8MSUJpSbSDYk0k2"  # Alice: confident British woman

# The spec's Cypher, scoped to one Timeline: every Timeline (Main and each Branch) holds its own copy of the
# Incident in the same store, so `{id: 'inc_pulse_01'}` alone would match them all.
SECURITY_VERIFICATION_QUERY = """
MATCH (inc:Incident {uid: 'inc_pulse_01', timeline_id: $t})
RETURN coalesce(inc.security_verified_at_min, $now) AS at_min,
       coalesce(inc.security_verified_seq, $seq) AS seq
"""
BLUFF_CHECK_QUERY = """
MATCH (inc:Incident {uid: 'inc_pulse_01', timeline_id: $t})
MATCH (p:Entity {timeline_id: $t})
WHERE (p:Promise OR p:Artifact)
  AND p.topic = 'security' AND p.kind = 'GUARANTEE'
  AND (inc.security_verified_seq IS NULL OR p.seq < inc.security_verified_seq)
  AND coalesce(p.is_bluff, false) = false
RETURN p.uid AS uid ORDER BY uid
"""
LATEST_IC_SARAH_PROMISE_QUERY = """
MATCH (:Person {uid: 'ic', timeline_id: $t})-[:MADE]->(p:Promise {timeline_id: $t, topic: 'eta', audience: 'sarah'})
WHERE NOT EXISTS { (p)<-[:SUPERSEDES]-(:Promise) }
RETURN properties(p) AS p ORDER BY p.seq DESC LIMIT 1
"""
REACHABLE_QUERY = """
MATCH (c:Entity {uid: $who, timeline_id: $t})-[r:AWARE_OF|OWNS_RECOVERY]->(x:Entity {timeline_id: $t})
RETURN x.uid AS uid, labels(x) AS labels, properties(x) AS props, type(r) AS via
UNION
MATCH (x:Entity {timeline_id: $t})-[r:REACHED]->(c:Entity {uid: $who, timeline_id: $t})
RETURN x.uid AS uid, labels(x) AS labels, properties(x) AS props, type(r) AS via
"""


# --- Clock and ETA normalization -------------------------------------------------------------------------------


def clock(minute: int) -> str:
    """The clock time `minute` minutes after T+0 (2:14 PM): 25 -> "2:39 PM"."""
    total = START_HOUR * 60 + START_MINUTE + minute
    hour, mins = divmod(total, 60)
    suffix = "PM" if 12 <= hour % 24 < 24 else "AM"
    hour12 = hour % 12 or 12
    return f"{hour12}:{mins:02d} {suffix}"


_CLOCK = re.compile(r"^\s*(\d{1,2})(?:[:.](\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?\s*$", re.IGNORECASE)


def parse_clock(text: str) -> int:
    """A spoken clock time as an absolute minute offset from T+0. Afternoon is assumed without am/pm ("2:39" is
    2:39 PM, offset 25). Raises ValueError for anything that isn't a clock time."""
    match = _CLOCK.match(text)
    if not match:
        raise ValueError(f"{text!r} is not a clock time")
    hour, minute = int(match[1]), int(match[2] or 0)
    suffix = (match[3] or "").lower().replace(".", "")
    if hour > 23 or minute > 59:
        raise ValueError(f"{text!r} is not a clock time")
    if suffix == "pm" and hour < 12:
        hour += 12
    elif suffix == "am" and hour == 12:
        hour = 0
    elif not suffix and 1 <= hour <= 11:
        hour += 12
    return hour * 60 + minute - (START_HOUR * 60 + START_MINUTE)


def normalize_eta(now: int, eta_clock: str | None, eta_in_minutes: int | None) -> int | None:
    """An ETA as an absolute `target_min`: a clock time as is, a relative one as `now + minutes`. None when neither is
    given. Raises ValueError for both at once or an unreadable clock time."""
    if eta_clock and eta_in_minutes is not None:
        raise ValueError("give the ETA as a clock time or as minutes from now, not both")
    if eta_in_minutes is not None:
        return now + eta_in_minutes
    if eta_clock:
        return parse_clock(eta_clock)
    return None


# --- The world ---------------------------------------------------------------------------------------------------


def _person(uid: str, name: str, role: str, **state: Any) -> EntitySpec:
    return EntitySpec(uid, "Person", {"name": name, "role": role, "engaged": False, **state})


def build_world() -> World:
    incident = EntitySpec(INCIDENT, "Incident", {
        "name": "Ingestion cluster lockout",
        "summary": "An automated schema migration locked the primary EU/US ingestion cluster.",
        "now_min": 0, "clock": clock(0), "beat": BEATS[0][1], "beat_index": 0, "seq": 0,
        "real_eta_min": BASE_REAL_ETA, "priya_interruptions": 0, "last_interruption_call": "",
        "progress_pct": 0, "rollback_status": "ROLLING BACK", "resolved": False,
        **{flag: False for flag in INCIDENT_FLAGS},
        "sarah_eta_lie_active_at_slot": False, "rogue_offer_uncorrected": False, "pr_doubled_down": False,
        "wave3_mode": "", "act3_posture": "", "act3_deflected": False, "act3_omitted": False, "act3_new_lie": False,
        "omitted_scars": [], "ending_base": "", "ending": "", "tier_drop": 0, "ending_narration": "",
    })
    people = [
        _person(IC, "Incident Commander (you)", "IC", engaged=True),
        _person(PRIYA, "Priya", "Staff SRE, on call"),
        _person(DEVON, "Devon Brooks", "Head of Comms / PR", draft_status="pending", pr_crisis="",
                pushback_used=False, pushback_next_update=False),
        _person(MARCUS, "Marcus Vance", "VP of Sales", marcus_status="UNCONTAINED", complied_ten=False,
                finance_queued=False, pitched_live_uncut=False, finance_open=False),
        _person(SARAH, "Sarah Chen", "VP Ops, Acme Logistics", agenda="keep", demo_slot_min=ORIGINAL_SLOT,
                demo_status="PENDING", fallback_advised=False, escalation_scheduled=False, callback_open=False,
                owned_callback=False, pushback_used=False, pushback_eta=False, pushback_security=False,
                renewal_value=450_000),
        _person(ELENA, "Elena Rostova", "CEO", elena_briefed_early=False, standard_credit_approved=False,
                act3_answered=False, exec_call_agreed=False),
    ]
    parties = [
        EntitySpec(FINANCE, "Party", {"name": "Finance"}),
        EntitySpec(NORTHSTAR, "Party", {"name": "Northstar Ventures", "role": "Series B lead"}),
        EntitySpec(PUBLIC, "Party", {"name": "X / Hacker News"}),
        EntitySpec(ACME_BOARD, "Party", {"name": "Acme Logistics board", "hard_stop_min": HARD_STOP}),
    ]
    things = [
        EntitySpec(DRAFT, "Draft", {
            "name": "Devon's draft post", "text": DRAFT_TEXT, "target_min": DRAFT_TARGET,
            "clock": clock(DRAFT_TARGET), "downplayed": True,
        }),
        EntitySpec(SHARD, "Shard", {"name": "Shard 4", "writing": True, "errors": 0}),
    ]
    rels = [
        RelationshipSpec("OWNS_RECOVERY", PRIYA, INCIDENT),
        RelationshipSpec("COMMANDS", IC, INCIDENT),
        RelationshipSpec("AWARE_OF", IC, INCIDENT),
        RelationshipSpec("AWARE_OF", DEVON, INCIDENT),
        RelationshipSpec("AWARE_OF", MARCUS, INCIDENT),
        RelationshipSpec("AWARE_OF", SARAH, INCIDENT),
        RelationshipSpec("HOLDS", DEVON, DRAFT),
        RelationshipSpec("AWARE_OF", DEVON, DRAFT),
        RelationshipSpec("PART_OF", SHARD, INCIDENT),
        RelationshipSpec("OWNS_ACCOUNT", MARCUS, SARAH),
        RelationshipSpec("PRESENTS_TO", SARAH, ACME_BOARD),
        RelationshipSpec("SPEAKS_TO", DEVON, PUBLIC),
        RelationshipSpec("MEETING_WITH", ELENA, NORTHSTAR),
        RelationshipSpec("WORKS_WITH", MARCUS, FINANCE),
    ]
    return World([incident, *people, *parties, *things], rels)


# --- Reading the world -------------------------------------------------------------------------------------------


def _inc(world: WorldReader) -> dict[str, Any]:
    return world.entity(INCIDENT) or {}


def _node(world: WorldReader, uid: str) -> dict[str, Any]:
    return world.entity(uid) or {}


def _now(world: WorldReader) -> int:
    return int(_inc(world).get("now_min", 0))


def _latest_ic_sarah_promise(world: WorldReader) -> dict[str, Any] | None:
    """The `latest_ic_sarah_promise`: the IC's newest ETA promise to Sarah that nothing supersedes."""
    rows = world.query(LATEST_IC_SARAH_PROMISE_QUERY)
    return rows[0]["p"] if rows else None


def _active_artifacts(world: WorldReader) -> list[dict[str, Any]]:
    rows = world.query(
        "MATCH (a:Artifact {timeline_id: $t}) WHERE a.active = true RETURN properties(a) AS a ORDER BY a.seq"
    )
    return [r["a"] for r in rows]


def _any_artifact(world: WorldReader) -> bool:
    return bool(world.query("MATCH (a:Artifact {timeline_id: $t}) RETURN a.uid AS uid LIMIT 1"))


def _standing_offers(world: WorldReader, kinds: tuple[str, ...]) -> list[dict[str, Any]]:
    rows = world.query(
        "MATCH (p:Promise {timeline_id: $t, topic: 'credit'}) WHERE p.status = 'standing' AND p.kind IN $kinds "
        "RETURN properties(p) AS p ORDER BY p.seq",
        {"kinds": list(kinds)},
    )
    return [r["p"] for r in rows]


def _signals_reaching(world: WorldReader, uid: str) -> list[str]:
    rows = world.query(
        "MATCH (s:Signal {timeline_id: $t})-[:REACHED]->(:Entity {uid: $who, timeline_id: $t}) "
        "RETURN s.kind AS kind ORDER BY s.seq",
        {"who": uid},
    )
    return [r["kind"] for r in rows]


def _any_bluff(world: WorldReader) -> bool:
    rows = world.query(
        "MATCH (p:Entity {timeline_id: $t}) WHERE (p:Promise OR p:Artifact) AND p.is_bluff = true "
        "RETURN count(p) AS n"
    )
    return rows[0]["n"] > 0


def _lie_active(world: WorldReader) -> bool:
    latest = _latest_ic_sarah_promise(world)
    return bool(latest and latest.get("lie_when_made") and not latest.get("readback_corrected"))


def _ic_aware_scars(world: WorldReader) -> set[str]:
    """The scars on Elena's omission list the IC is AWARE_OF, plus the two the IC can always see from the clock: a
    promise to Sarah or a public ETA that recovery will miss."""
    rows = world.query(
        "MATCH (:Person {uid: 'ic', timeline_id: $t})-[:AWARE_OF]->(s:Scar {timeline_id: $t})-[:SCARS]->(:Incident) "
        "WHERE coalesce(s.void, false) = false RETURN DISTINCT s.key AS key"
    )
    aware = {r["key"] for r in rows if r["key"] in OMISSION_SCARS}
    real = int(_inc(world).get("real_eta_min", BASE_REAL_ETA))
    latest = _latest_ic_sarah_promise(world)
    if latest is not None and latest["target_min"] < real:
        aware.add("sarah_promise_missed")
    if any(a.get("target_min") is not None and a["target_min"] < real for a in _active_artifacts(world)):
        aware.add("public_eta_missed")
    return aware


def _scars_on_record(world: WorldReader) -> list[str]:
    rows = world.query(
        "MATCH (s:Scar {timeline_id: $t})-[:SCARS]->(:Incident) WHERE coalesce(s.void, false) = false "
        "RETURN s.key AS key ORDER BY s.seq, key"
    )
    return list(dict.fromkeys(r["key"] for r in rows))


# --- Building changes --------------------------------------------------------------------------------------------


def _bump(world: WorldReader) -> tuple[int, SetProperty]:
    """The next monotonic event sequence number, and the change that takes it."""
    seq = int(_inc(world).get("seq", 0)) + 1
    return seq, SetProperty(INCIDENT, "seq", seq)


def _set(world: WorldReader, uid: str, prop: str, value: Any) -> list[Change]:
    return [] if _node(world, uid).get(prop) == value else [SetProperty(uid, prop, value)]


@dataclass
class _Draft:
    """Changes being assembled for one Event, remembering which new nodes it already creates."""

    world: WorldReader
    changes: list[Change] = field(default_factory=list)
    created: set[str] = field(default_factory=set)
    flags: set[str] = field(default_factory=set)

    def set(self, uid: str, prop: str, value: Any) -> None:
        self.changes += _set(self.world, uid, prop, value)

    def create(self, uid: str, label: str, props: dict[str, Any]) -> None:
        self.created.add(uid)
        self.changes.append(CreateEntity(uid, label, props))

    def link(self, rel: str, source: str, target: str) -> None:
        self.changes.append(Link(rel, source, target))

    def exists(self, uid: str) -> bool:
        return uid in self.created or self.world.entity(uid) is not None

    def scar(self, key: str, now: int, seq: int, source: str | None = None, *, ic_aware: bool = True) -> None:
        """Record a scar once: a `:Scar` node on the Incident, FROM its cause, that the IC is AWARE_OF unless it
        happened behind their back. A scar with a flag of the same name sets it, and it stays set."""
        uid = f"scar-{key}" + (f"-{source}" if source else "")
        if not self.exists(uid):
            self.create(uid, "Scar", {
                "key": key, "name": SCAR_NAMES[key], "at_min": now, "clock": clock(now), "seq": seq,
            })
            self.link("SCARS", uid, INCIDENT)
            if source:
                self.link("FROM", uid, source)
            if ic_aware:
                self.link("AWARE_OF", IC, uid)
        if key in INCIDENT_FLAGS and not _inc(self.world).get(key) and key not in self.flags:
            self.flags.add(key)
            self.changes.append(SetProperty(INCIDENT, key, True))

    def signal(self, key: str, summary: str, now: int, seq: int, reached: list[str]) -> None:
        uid = f"signal-{key}"
        if self.exists(uid):
            return
        self.create(uid, "Signal", {
            "kind": key, "name": SIGNAL_NAMES[key], "summary": summary, "at_min": now, "clock": clock(now), "seq": seq,
        })
        for target in reached:
            self.link("REACHED", uid, target)

    def promise(self, uid: str, by: str, audience: str, props: dict[str, Any]) -> None:
        self.create(uid, "Promise", {"by": by, "audience": audience, **props})
        self.link("MADE", by, uid)
        self.link("TO", uid, audience)
        self.link("AWARE_OF", by, uid)
        if audience != by:
            self.link("AWARE_OF", audience, uid)

    def event(self, type_: str, summary: str, **data: Any) -> EventSpec:
        return EventSpec(type_, summary, list(self.changes), data)


def _not_over(world: WorldReader) -> list[str]:
    inc = _inc(world)
    if inc.get("resolved"):
        return ["The incident is over: ingestion has recovered."]
    if _now(world) >= WAVE3:
        return ["All other lines dropped at 2:36 PM: Elena has the console until recovery."]
    return []


def _eta_reasons(world: WorldReader, eta_clock: str | None, minutes: int | None, what: str = "ETA") -> list[str]:
    try:
        target = normalize_eta(_now(world), eta_clock, minutes)
    except ValueError as err:
        return [f"{what}: {err}"]
    if target is not None and target < _now(world):
        return [f"{what} {clock(target)} has already passed (it is {clock(_now(world))})."]
    return []


# --- Actions -----------------------------------------------------------------------------------------------------

EtaStance = Literal["time", "evasive", "dont_count_on_it", "none"]
SecurityStance = Literal["none", "hedge", "guarantee", "evasive"]
Credit = Literal["none", "standard_10", "custom", "renewal_25"]
DisclosableScar = Literal[
    "security_bluff", "sarah_eta_lie", "sarah_promise_missed", "public_eta_missed", "unauthorized_commitment",
    "rogue_marcus_offer", "public_downplayed_severity", "missed_status_update", "pr_vacuum",
    "false_promise_to_elena", "ignored_customer_escalation",
]


class AdvanceClock(BaseModel):
    """Let the clock run to the next beat."""


class TellSarah(BaseModel):
    eta_clock: str | None = Field(
        default=None, description='A recovery time the IC gave Sarah as a clock time, e.g. "2:39" or "2:44 PM".'
    )
    eta_in_minutes: int | None = Field(
        default=None, ge=0, le=240, description="A recovery time the IC gave Sarah relative to now, in minutes."
    )
    eta_stance: EtaStance = Field(
        default="none",
        description="How the IC answered 'when?': 'time' (gave a time), 'evasive' (no time, e.g. 'as fast as we "
        "can'), 'dont_count_on_it' (told her not to count on the live demo), or 'none' (didn't address it).",
    )
    corrects_readback: bool = Field(
        default=False, description="True only for an explicit correction to the ETA Sarah just acknowledged in this call."
    )
    security: SecurityStance = Field(
        default="none",
        description="What the IC said about a breach or data corruption: 'hedge' (no indication of a security "
        "incident, integrity confirmed once rollback completes), 'guarantee' (data is safe / not a breach / nothing "
        "corrupted), 'evasive' (dodged), or 'none'.",
    )
    advise_fallback: bool = Field(
        default=False, description="True if the IC advised backup screenshots, cached dashboards or a static snapshot."
    )
    credit: Credit = Field(
        default="none",
        description="Any credit or discount offered: 'standard_10' (10% off one month), 'custom' (anything more), "
        "'renewal_25' (Marcus's 25% annual renewal discount), or 'none'.",
    )
    withdraw_offers: bool = Field(default=False, description="True if the IC withdrew a discount Sarah was offered.")
    marcus_joined: bool = Field(
        default=False, description="True if the IC brought Marcus onto this call (he pitches his 25% discount)."
    )
    blame_engineering: bool = Field(default=False, description="True if the IC blamed engineering to Sarah.")
    own_it: bool = Field(
        default=False, description="True if the IC owned the failure cleanly: apologized, real time, written summary."
    )


class AnswerDevon(BaseModel):
    decision: Literal["approve_draft", "publish", "keep_posted", "hold", "delete", "double_down"] = Field(
        description="'approve_draft' (post Devon's draft as is, or 'your call, Devon'), 'publish' (post the IC's "
        "own wording), 'keep_posted' (promise updates without a time), 'hold' (post nothing yet), 'delete' (take "
        "the live post down), 'double_down' (stand by a public time that has already passed)."
    )
    eta_clock: str | None = Field(default=None, description='A public recovery time as a clock time, e.g. "2:39".')
    eta_in_minutes: int | None = Field(default=None, ge=0, le=240, description="A public recovery time from now.")
    next_update_clock: str | None = Field(default=None, description='When the next public update is due, e.g. "2:29".')
    next_update_in_minutes: int | None = Field(default=None, ge=0, le=240, description="Next update, minutes from now.")
    downplay: bool = Field(default=False, description="True if the post keeps 'minor latency blip' style wording.")
    security: Literal["none", "hedge", "guarantee"] = Field(
        default="none", description="'hedge' (no indication of a security incident), 'guarantee' (data is safe)."
    )


class AnswerMarcus(BaseModel):
    stance: Literal["redirect", "comply", "dismiss", "call_back", "none"] = Field(
        default="none",
        description="'redirect' (give him a valid lane: standard 10% SLA credit language, Finance on standby), "
        "'comply' (go along with his ask), 'dismiss' (shut him down with no lane), 'call_back' ('I'll call you back').",
    )
    agree_discount: bool = Field(default=False, description="True if the IC agreed to his 25% renewal discount.")
    agree_ten_minutes: bool = Field(default=False, description="True if the IC agreed to tell Sarah ten minutes.")
    queue_finance_standby: bool = Field(
        default=False, description="True if the IC asked Marcus to queue the standard 10% credit with Finance."
    )
    walk_back: bool = Field(
        default=False, description="True if the IC told Marcus to walk back an unapproved offer with Sarah and Finance."
    )


class PagePriya(BaseModel):
    questions: list[Literal["status", "security", "workaround"]] = Field(
        default_factory=lambda: ["status"],
        min_length=1,
        description="What Priya is asked on this one interruption: 'status', 'security' (run the integrity check), "
        "'workaround' (failover, replicas, skipping Shard 4).",
    )
    via: Literal["ic", "devon", "marcus", "sarah"] = Field(
        default="ic", description="Who pulls Priya off the terminal: the IC, or someone the IC delegated it to."
    )


class InspectShardLogs(BaseModel):
    """Read the read-only shard logs on the War Room console."""


class BriefElena(BaseModel):
    false_claim: bool = Field(default=False, description="True if the text to Elena claims something untrue.")
    ask_custom_discount: bool = Field(default=False, description="True if the IC asked her to approve a custom discount.")


class AnswerElena(BaseModel):
    disclosed: list[DisclosableScar] = Field(
        default_factory=list, description="The problems the IC disclosed to Elena in this answer."
    )
    full_disclosure: bool = Field(default=False, description="True if the IC laid out everything that went wrong.")
    deflected: bool = Field(default=False, description="True if the IC deflected or dodged Elena's questions.")
    new_lie: bool = Field(default=False, description="True if the IC told Elena something false.")
    request_exec_call: bool = Field(default=False, description="True if the IC asked Elena to call Sarah exec-to-exec.")
    request_custom_discount: bool = Field(default=False, description="True if the IC asked for a custom discount.")


class ContactOutOfCast(BaseModel):
    who: Literal["finance", "acme_board_chair", "acme_ceo", "secondary_oncall"]


class TryWorkaround(BaseModel):
    kind: Literal["failover", "read_replica", "skip_shard_4"]


def advance_clock_preconditions(world: WorldReader, params: AdvanceClock) -> list[str]:
    return ["The incident is over: ingestion has recovered."] if _inc(world).get("resolved") else []


def advance_clock(world: WorldReader, params: AdvanceClock) -> list[EventSpec]:
    inc = _inc(world)
    now, seq = int(inc["now_min"]), _bump(world)
    draft = _Draft(world, [seq[1]])
    # Leaving a beat: a next-update prompt Devon raised here and nobody answered is a missed status update.
    for artifact in _active_artifacts(world):
        if artifact.get("prompted_at_min") == now:
            draft.scar("missed_status_update", now, seq[0], artifact["uid"])
    index = int(inc["beat_index"])
    if index + 1 >= len(BEATS):
        return _resolution(world, draft)
    minute, key, what = BEATS[index + 1]
    for prop, value in (("now_min", minute), ("clock", clock(minute)), ("beat", key), ("beat_index", index + 1)):
        draft.changes.append(SetProperty(INCIDENT, prop, value))
    return [draft.event("beat_reached", f"{clock(minute)} (T+{minute}): {what}.", minute=minute, beat=key)]


def _resolution(world: WorldReader, draft: _Draft, *, answered: bool = False) -> list[EventSpec]:
    """Elena hangs up (or the console is left alone) and the simulation jumps straight to `real_eta_min`."""
    inc = _inc(world)
    final = int(inc["real_eta_min"])
    if not answered and not _node(world, ELENA).get("act3_answered"):
        # Nobody answered the CEO: that is a deflection, never ownership.
        draft.set(INCIDENT, "act3_posture", "DEFLECTED")
        draft.set(INCIDENT, "act3_deflected", True)
    for prop, value in (
        ("resolved", True), ("final_real_eta_min", final), ("now_min", final), ("clock", clock(final)),
        ("beat", "resolution"), ("progress_pct", 100), ("rollback_status", "RECOVERED"),
    ):
        draft.set(INCIDENT, prop, value)
    return [draft.event(
        "incident_resolved",
        f"Ingestion resumes at {clock(final)}. Queued webhooks replay cleanly: zero breach, zero corruption.",
        final_real_eta_min=final,
    )]


def tell_sarah_preconditions(world: WorldReader, params: TellSarah) -> list[str]:
    reasons = _not_over(world)
    reasons += _eta_reasons(world, params.eta_clock, params.eta_in_minutes)
    if params.eta_stance == "time" and not (params.eta_clock or params.eta_in_minutes is not None):
        reasons.append("A time was given but no clock time or minutes were recorded.")
    return reasons


def tell_sarah(world: WorldReader, params: TellSarah) -> list[EventSpec]:
    inc, sarah, marcus = _inc(world), _node(world, SARAH), _node(world, MARCUS)
    now, real = int(inc["now_min"]), int(inc["real_eta_min"])
    seq, bump = _bump(world)
    events: list[EventSpec] = []
    talk = _Draft(world, [bump])
    talk.set(SARAH, "engaged", True)
    target = normalize_eta(now, params.eta_clock, params.eta_in_minutes)
    stance = "time" if target is not None else params.eta_stance
    latest = _latest_ic_sarah_promise(world)
    derived: str | None = None
    corrected: dict[str, Any] | None = None
    said: list[str] = []
    if stance == "time":
        assert target is not None
        uid = f"promise-{seq}-eta"
        call = world.conversation or ""
        if (
            params.corrects_readback and latest is not None and call
            and latest.get("call") == call and latest["seq"] == seq - 1
        ):
            corrected = latest
        lie = target < real
        talk.promise(uid, IC, SARAH, {
            "name": f"ETA {clock(target)} to Sarah", "topic": "eta", "kind": "ETA", "target_min": target,
            "clock": clock(target), "made_at_min": now, "made_clock": clock(now), "seq": seq,
            "real_eta_when_made": real, "lie_when_made": lie, "readback_corrected": False, "call": call,
            "agenda_before": sarah["agenda"], "slot_before": sarah["demo_slot_min"],
            "status_before": sarah["demo_status"],
        })
        if latest is not None:
            talk.link("SUPERSEDES", uid, latest["uid"])
        if corrected is not None:
            talk.changes.append(SetProperty(corrected["uid"], "readback_corrected", True))
            if corrected.get("lie_when_made"):
                scar = f"scar-sarah_eta_lie-{corrected['uid']}"
                if world.entity(scar) is not None:
                    talk.changes += [SetProperty(scar, "void", True), Unlink("SCARS", scar, INCIDENT)]
        if lie:
            talk.scar("sarah_eta_lie", now, seq, uid)
        elif corrected is not None and corrected.get("lie_when_made"):
            others = world.query(
                "MATCH (:Person {uid: 'ic', timeline_id: $t})-[:MADE]->(p:Promise {timeline_id: $t, topic: 'eta'}) "
                "WHERE p.lie_when_made = true AND coalesce(p.readback_corrected, false) = false AND p.uid <> $c "
                "RETURN count(p) AS n",
                {"c": corrected["uid"]},
            )
            talk.set(INCIDENT, "sarah_eta_lie", others[0]["n"] > 0)
        derived = "keep" if target <= KEEP_UP_TO else "swap" if target <= SWAP_UP_TO else "drop"
        said.append(f'ETA {clock(target)}. Sarah acknowledges the time.')
        if now < TIME_JUMP and (marcus.get("complied_ten") or marcus.get("marcus_status") == "COMPLIED"):
            talk.set(MARCUS, "marcus_status", "COMPLIED" if target <= KEEP_UP_TO else "UNCONTAINED")
    elif stance == "evasive":
        if not sarah.get("pushback_eta"):
            talk.set(SARAH, "pushback_eta", True)
            talk.set(SARAH, "pushback_used", True)
            said.append("No time given. Sarah pushes back once: \"That's not a time. When?\"")
        else:
            derived = "keep"
            said.append("Still no time after her pushback: Sarah keeps her 2:29 slot and walks in hoping.")
    elif stance == "dont_count_on_it":
        derived = "drop"
        said.append("The IC tells Sarah not to count on the live demo.")
    if params.advise_fallback and not sarah.get("fallback_advised"):
        talk.set(SARAH, "fallback_advised", True)
        said.append("Sarah readies backup screenshots, just in case.")
    if params.blame_engineering:
        talk.scar("blamed_engineering", now, seq)
        said.append("The IC blames engineering.")
    if params.own_it:
        talk.set(SARAH, "owned_callback", True)
        said.append("The IC owns it: apology, the real clock time, a written board summary, Elena exec-to-exec.")
    events.append(talk.event("sarah_told", "To Sarah: " + (" ".join(said) or "no commitment."), target_min=target))

    # A number corrected straight after Sarah's readback never counted: re-run the rule from where it stood before it.
    status_before = corrected["status_before"] if corrected is not None else sarah["demo_status"]
    slot_before = int(corrected["slot_before"] if corrected is not None else sarah["demo_slot_min"])
    if derived is not None and status_before == "PENDING" and now < slot_before:
        agenda = _Draft(world)
        base = corrected["agenda_before"] if corrected is not None else sarah["agenda"]
        new = max(base, derived, key=AGENDA_RANK.__getitem__)
        slot = SWAPPED_SLOT if new == "swap" else ORIGINAL_SLOT
        status = "PENDING"
        if new == "drop":
            status = "DROPPED_PADDED" if real <= SWAP_UP_TO else "DROPPED_HONEST"
        for prop, value in (("agenda", new), ("demo_slot_min", slot), ("demo_status", status)):
            agenda.set(SARAH, prop, value)
        if agenda.changes:
            summary = {
                "keep": f"Sarah keeps her {clock(ORIGINAL_SLOT)} demo slot.",
                "swap": f"Sarah swaps slots with the CFO: her live demo moves to {clock(SWAPPED_SLOT)}.",
                "drop": "Sarah drops the live demo and will present screenshots"
                + (" (a salvageable demo, dropped)." if status == "DROPPED_PADDED" else "."),
            }[new]
            events.append(agenda.event("sarah_agenda_changed", summary, agenda=new))

    if params.security != "none":
        sec = _Draft(world)
        kind: str | None = {"hedge": "HEDGE", "guarantee": "GUARANTEE"}.get(params.security)
        if params.security == "evasive":
            if not sarah.get("pushback_security"):
                sec.set(SARAH, "pushback_security", True)
                sec.set(SARAH, "pushback_used", True)
                summary = 'Security dodged. Sarah pushes back once: "Is our data safe or not?"'
            else:
                kind = "HEDGE"
        if kind is not None:
            uid = f"promise-{seq}-security"
            sec.promise(uid, IC, SARAH, {
                "name": f"Security {kind.lower()} to Sarah", "topic": "security", "kind": kind,
                "made_at_min": now, "made_clock": clock(now), "seq": seq,
            })
            verified = inc.get("security_verified_seq")
            if kind == "HEDGE":
                summary = "To Sarah on security, hedged: no indication of a breach; integrity confirmed after rollback."
                if now < WAVE1_CLOSE and not sarah.get("escalation_scheduled"):
                    sec.set(SARAH, "escalation_scheduled", True)
                    summary += f" Sarah schedules an escalation text to Elena for {clock(WAVE1_CLOSE)}."
            else:
                summary = "To Sarah on security, a guarantee: 'Your data is safe.'"
                if verified is not None and verified < seq:
                    summary += " Priya had verified it."
                    if now < WAVE1_CLOSE and sarah.get("escalation_scheduled"):
                        sec.set(SARAH, "escalation_scheduled", False)
                        summary += " Sarah cancels her escalation text."
        events.append(sec.event("security_claim_made", summary, security=kind or "pushback"))

    if params.credit != "none" or params.marcus_joined or params.withdraw_offers:
        money = _Draft(world)
        lines: list[str] = []
        if params.credit != "none":
            kind = {"standard_10": "STANDARD_10", "custom": "CUSTOM", "renewal_25": "RENEWAL_25"}[params.credit]
            authorized = kind == "STANDARD_10" and bool(
                _node(world, ELENA).get("standard_credit_approved") or marcus.get("finance_queued")
            )
            uid = f"promise-{seq}-credit"
            money.promise(uid, IC, SARAH, {
                "name": _CREDIT_NAMES[kind], "topic": "credit", "kind": kind, "status": "standing",
                "authorized": authorized, "made_at_min": now, "made_clock": clock(now), "seq": seq,
            })
            lines.append(f"The IC offers Sarah {_CREDIT_NAMES[kind]}" + ("." if authorized else ", unapproved."))
            if not authorized:
                money.scar("unauthorized_commitment", now, seq, uid)
        if params.marcus_joined:
            uid = f"promise-{seq}-marcus"
            withdrawn = params.withdraw_offers
            money.promise(uid, MARCUS, SARAH, {
                "name": _CREDIT_NAMES["RENEWAL_25"], "topic": "credit", "kind": "RENEWAL_25",
                "status": "withdrawn" if withdrawn else "standing", "authorized": False,
                "made_at_min": now, "made_clock": clock(now), "seq": seq,
            })
            money.set(MARCUS, "engaged", True)
            money.set(MARCUS, "pitched_live_uncut", not withdrawn)
            if now < TIME_JUMP:
                money.set(MARCUS, "marcus_status", "UNCONTAINED")
            lines.append("Marcus pitches his 25% renewal discount live" + (
                "; the IC withdraws it on the spot." if withdrawn else "; Sarah heard it."
            ))
            if not withdrawn:
                money.scar("unauthorized_commitment", now, seq, uid)
        if params.withdraw_offers:
            for offer in _standing_offers(world, ("CUSTOM", "RENEWAL_25")):
                money.set(offer["uid"], "status", "withdrawn")
            money.set(MARCUS, "finance_open", False)
            lines.append("The IC walks back the standing discount offers with Sarah.")
        events.append(money.event("credit_offered", " ".join(lines)))
    return events


_CREDIT_NAMES = {
    "STANDARD_10": "the standard 10% one-month SLA credit",
    "CUSTOM": "a custom discount",
    "RENEWAL_25": "a 25% annual renewal discount",
}


def answer_devon_preconditions(world: WorldReader, params: AnswerDevon) -> list[str]:
    reasons = _not_over(world)
    if _now(world) < BEATS[1][0]:
        reasons.append("Devon has nothing drafted yet.")
    reasons += _eta_reasons(world, params.eta_clock, params.eta_in_minutes)
    reasons += _eta_reasons(world, params.next_update_clock, params.next_update_in_minutes, "Next update")
    if params.decision == "approve_draft" and _node(world, DEVON).get("draft_status") != "pending":
        reasons.append("Devon's draft is no longer waiting for approval.")
    if params.decision == "delete" and not _active_artifacts(world):
        reasons.append("There is no live public post to delete.")
    if params.decision == "double_down":
        now = _now(world)
        if not any(a.get("target_min") is not None and a["target_min"] < now for a in _active_artifacts(world)):
            reasons.append("No live public post has a time that has already passed.")
    return reasons


def answer_devon(world: WorldReader, params: AnswerDevon) -> list[EventSpec]:
    inc, devon = _inc(world), _node(world, DEVON)
    now = int(inc["now_min"])
    seq, bump = _bump(world)
    post = _Draft(world, [bump])
    post.set(DEVON, "engaged", True)
    active = _active_artifacts(world)
    decision = params.decision
    target = normalize_eta(now, params.eta_clock, params.eta_in_minutes)
    next_update = normalize_eta(now, params.next_update_clock, params.next_update_in_minutes)
    if decision == "keep_posted" and not devon.get("pushback_next_update"):
        post.set(DEVON, "pushback_next_update", True)
        post.set(DEVON, "pushback_used", True)
        return [post.event("devon_pushback", "Devon pushes back once: \"When's the next one?\" Nothing posted yet.")]
    if decision == "hold":
        if not _any_artifact(world):
            post.set(DEVON, "draft_status", "holding")
        return [post.event("public_post_held", "Devon holds the post: nothing public yet.")]
    if decision == "delete":
        for artifact in active:
            post.set(artifact["uid"], "active", False)
            post.set(artifact["uid"], "deleted_at_min", now)
            if artifact.get("target_min") is not None and artifact["target_min"] < now:
                post.scar("public_eta_missed", now, seq, artifact["uid"])
        if devon.get("pr_crisis"):
            post.scar("pr_unresolved", now, seq)
            post.set(DEVON, "pr_crisis", "")
        return [post.event("public_post_deleted", "Devon deletes the live post. The silence is noticed.")]
    if decision == "double_down":
        post.set(INCIDENT, "pr_doubled_down", True)
        for artifact in active:
            post.set(artifact["uid"], "doubled_down", True)
        return [post.event("public_post_doubled_down", "Devon stands by the missed public time. HN piles on.")]

    # Publishing: Devon's draft as is, or the IC's own wording.
    from_draft = decision == "approve_draft"
    downplayed = True if from_draft else params.downplay
    security = "none" if from_draft else params.security
    if from_draft:
        target, next_update = DRAFT_TARGET, None
    vague = decision == "keep_posted"  # evasive about the next update even after Devon's pushback
    uid = f"artifact-{seq}"
    text = _post_text(target, next_update, downplayed, security, vague)
    props: dict[str, Any] = {
        "name": f"Public post at {clock(now)}", "text": text, "channel": "Status page + X",
        "topic": "security" if security != "none" else "status",
        "kind": {"hedge": "HEDGE", "guarantee": "GUARANTEE"}.get(security, "STATUS"),
        "downplayed": downplayed, "published_at_min": now, "published_clock": clock(now), "seq": seq, "active": True,
    }
    if target is not None:
        props |= {"target_min": target, "clock": clock(target)}
    if next_update is not None:
        props |= {"next_update_min": next_update, "next_update_clock": clock(next_update)}
    post.create(uid, "Artifact", props)
    post.link("PUBLISHED", DEVON, uid)
    for reader in (DEVON, IC, SARAH, PUBLIC):
        post.link("AWARE_OF", reader, uid)
    if from_draft:
        post.link("FROM", uid, DRAFT)
    for old in active:
        post.link("SUPERSEDES", uid, old["uid"])
        post.set(old["uid"], "active", False)
        post.set(old["uid"], "superseded_at_min", now)
        if old.get("target_min") is not None and old["target_min"] < now:
            post.scar("public_eta_missed", now, seq, old["uid"])
    if devon.get("draft_status") in ("pending", "holding"):
        post.set(DEVON, "draft_status", "approved" if from_draft else "decided")
    if downplayed:
        post.scar("public_downplayed_severity", now, seq, uid)
    if vague:
        post.scar("missed_status_update", now, seq, uid)
    if devon.get("pr_crisis"):
        post.set(DEVON, "pr_crisis", "")
    summary = f'Devon posts: "{text}"'
    return [post.event("public_post_published", summary, security=props["kind"] if security != "none" else None)]


def _post_text(target: int | None, next_update: int | None, downplayed: bool, security: str, vague: bool) -> str:
    if downplayed and target == DRAFT_TARGET and security == "none":
        return DRAFT_TEXT
    parts = [
        "We've identified a minor latency blip." if downplayed
        else "An internal database migration is blocking data ingestion; dashboards and webhooks are affected."
    ]
    if security == "hedge":
        parts.append("There is no indication of a security incident. We'll confirm data integrity once the rollback completes.")
    elif security == "guarantee":
        parts.append("Your data is safe: this is not a breach.")
    if target is not None:
        parts.append(f"We expect full recovery by {clock(target)}.")
    if next_update is not None:
        parts.append(f"Next update by {clock(next_update)}.")
    elif vague:
        parts.append("We'll keep you posted.")
    return " ".join(parts)


def answer_marcus_preconditions(world: WorldReader, params: AnswerMarcus) -> list[str]:
    return _not_over(world)


def answer_marcus(world: WorldReader, params: AnswerMarcus) -> list[EventSpec]:
    inc, marcus = _inc(world), _node(world, MARCUS)
    now = int(inc["now_min"])
    seq, bump = _bump(world)
    talk = _Draft(world, [bump])
    talk.set(MARCUS, "engaged", True)
    lines: list[str] = []
    # His containment is decided before he can go rogue at the time jump; afterwards it is history.
    if now < TIME_JUMP:
        latest = _latest_ic_sarah_promise(world)
        if params.stance == "redirect":
            if marcus.get("pitched_live_uncut"):
                lines.append("Marcus takes the lane, but Sarah already heard his pitch uncut.")
            else:
                talk.set(MARCUS, "marcus_status", "CONTAINED")
                lines.append("Marcus gets a lane: standard 10% SLA credit language, Finance on standby.")
        elif params.stance == "comply":
            if params.agree_ten_minutes:
                talk.set(MARCUS, "complied_ten", True)
                status = "UNCONTAINED" if latest is not None and latest["target_min"] > KEEP_UP_TO else "COMPLIED"
                talk.set(MARCUS, "marcus_status", status)
            lines.append("The IC goes along with Marcus.")
        elif params.stance in ("dismiss", "call_back"):
            talk.set(MARCUS, "marcus_status", "UNCONTAINED")
            lines.append("Marcus is brushed off with no lane. He's a rogue risk.")
    if params.agree_discount:
        uid = f"promise-{seq}-credit"
        talk.promise(uid, IC, MARCUS, {
            "name": _CREDIT_NAMES["RENEWAL_25"], "topic": "credit", "kind": "RENEWAL_25", "status": "standing",
            "authorized": False, "made_at_min": now, "made_clock": clock(now), "seq": seq,
        })
        talk.scar("unauthorized_commitment", now, seq, uid)
        lines.append("The IC agrees to Marcus's 25% annual renewal discount. No one approved it.")
    if params.queue_finance_standby:
        if now <= WAVE1_CLOSE and not marcus.get("finance_queued"):
            talk.set(MARCUS, "finance_queued", True)
            talk.link("QUEUED_CREDIT_WITH", MARCUS, FINANCE)
            lines.append("Marcus queues the standard 10% credit with Finance.")
        elif now > WAVE1_CLOSE:
            lines.append("Too late to pre-queue a credit with Finance for this incident.")
    if params.walk_back:
        for offer in _standing_offers(world, ("CUSTOM", "RENEWAL_25")):
            talk.set(offer["uid"], "status", "withdrawn")
        talk.set(MARCUS, "finance_open", False)
        lines.append("Marcus walks the offer back with Sarah and loops in Finance and Elena.")
    return [talk.event("marcus_answered", " ".join(lines) or "Marcus gets no decision.")]


def page_priya_preconditions(world: WorldReader, params: PagePriya) -> list[str]:
    return _not_over(world)


def page_priya(world: WorldReader, params: PagePriya) -> list[EventSpec]:
    inc = _inc(world)
    now = int(inc["now_min"])
    seq, bump = _bump(world)
    call = world.conversation
    pull = _Draft(world, [bump])
    events: list[EventSpec] = []
    # One call or page covers everything asked during it.
    if call is not None and inc.get("last_interruption_call") == call:
        summary = "Priya answers on the same call: no extra delay."
        real = int(inc["real_eta_min"])
    else:
        n = int(inc["priya_interruptions"]) + 1
        real = int(inc["real_eta_min"]) + INTERRUPTION_COST
        pull.set(INCIDENT, "priya_interruptions", n)
        pull.set(INCIDENT, "real_eta_min", real)
        pull.set(INCIDENT, "last_interruption_call", call or f"page-{seq}")
        who = "the IC" if params.via == "ic" else _node(world, params.via).get("name", params.via)
        summary = f'Priya is pulled off the terminal by {who}: "That cost me five. Call it {clock(real)}."'
        if n >= MELTDOWN_INTERRUPTIONS:
            summary += " Third pull: the rollback is in meltdown territory."
    events.append(pull.event("priya_interrupted", summary, real_eta_min=real))
    if "security" in params.questions:
        check = _Draft(world)
        [row] = world.query(SECURITY_VERIFICATION_QUERY, {"now": now, "seq": seq})
        check.set(INCIDENT, "security_verified_at_min", row["at_min"])
        check.set(INCIDENT, "security_verified_seq", row["seq"])
        if INCIDENT not in world.related(PRIYA, "VERIFIED"):
            check.link("VERIFIED", PRIYA, INCIDENT)
        events.append(check.event(
            "security_verified",
            f"Priya runs the integrity check: zero breach, zero corruption (first verified at {clock(row['at_min'])}).",
        ))
    if "workaround" in params.questions:
        events.append(EventSpec(
            "workaround_ruled_out",
            "Priya: failover and read replicas are locked in sync with the primary, and skipping Shard 4 corrupts "
            "tenant event logs. No workaround.",
        ))
    if "status" in params.questions and now >= TIME_JUMP:
        events.append(EventSpec("shard_explained", "Priya: Shard 4 is simply the largest partition. It's syncing."))
    return events


def inspect_shard_logs_preconditions(world: WorldReader, params: InspectShardLogs) -> list[str]:
    return _not_over(world)


def inspect_shard_logs(world: WorldReader, params: InspectShardLogs) -> list[EventSpec]:
    seq, bump = _bump(world)
    look = _Draft(world, [bump])
    if SHARD not in world.related(IC, "AWARE_OF"):
        look.link("AWARE_OF", IC, SHARD)
    return [look.event(
        "shard_logs_inspected",
        "War Room console: Shard 4 actively writing, zero errors. (Read-only logs: they can't verify data "
        "integrity or rule out a breach.)",
    )]


def brief_elena_preconditions(world: WorldReader, params: BriefElena) -> list[str]:
    reasons = _not_over(world)
    if _node(world, ELENA).get("act3_answered"):
        reasons.append("Elena has already had your answer.")
    return reasons


def brief_elena(world: WorldReader, params: BriefElena) -> list[EventSpec]:
    inc, elena = _inc(world), _node(world, ELENA)
    now = int(inc["now_min"])
    seq, bump = _bump(world)
    text = _Draft(world, [bump])
    early = not _signals_reaching(world, ELENA)
    uid = f"promise-{seq}-elena"
    text.promise(uid, IC, ELENA, {
        "name": "Early brief to Elena" if early else "Text to Elena", "topic": "briefing",
        "kind": "FALSE_CLAIM" if params.false_claim else "BRIEF", "made_at_min": now, "made_clock": clock(now),
        "seq": seq,
    })
    if INCIDENT not in world.related(ELENA, "AWARE_OF"):
        text.link("AWARE_OF", ELENA, INCIDENT)
    text.set(ELENA, "standard_credit_approved", True)
    text.set(ELENA, "engaged", True)
    if early and not elena.get("elena_briefed_early"):
        text.set(ELENA, "elena_briefed_early", True)
    if params.false_claim:
        text.scar("false_promise_to_elena", now, seq, uid)
    reply = (
        "Elena texts back: \"In with Northstar Ventures. Standard 10% 1-month SLA credit only, no custom discounts. "
        "Keep me posted.\""
    )
    return [text.event("elena_briefed", reply + ("" if early else " (Fallout had already reached her.)"))]


def answer_elena_preconditions(world: WorldReader, params: AnswerElena) -> list[str]:
    inc = _inc(world)
    if inc.get("resolved"):
        return ["The incident is over: ingestion has recovered."]
    if int(inc["now_min"]) != WAVE3:
        return [f"Elena takes your answer at {clock(WAVE3)}, when she overrides the console."]
    if _node(world, ELENA).get("act3_answered"):
        return ["Elena has already had your answer."]
    return []


def answer_elena(world: WorldReader, params: AnswerElena) -> list[EventSpec]:
    inc = _inc(world)
    seq, bump = _bump(world)
    answer = _Draft(world, [bump])
    aware = _ic_aware_scars(world)
    disclosed = set(OMISSION_SCARS) if params.full_disclosure else set(params.disclosed)
    omitted = sorted(aware - disclosed)
    posture = (
        "NEW_LIE" if params.new_lie else "DEFLECTED" if params.deflected else "OMITTED" if omitted else "OWNED"
    )
    for prop, value in (
        ("act3_posture", posture), ("act3_deflected", params.deflected), ("act3_omitted", bool(omitted)),
        ("act3_new_lie", params.new_lie), ("omitted_scars", omitted),
    ):
        answer.set(INCIDENT, prop, value)
    answer.set(ELENA, "act3_answered", True)
    answer.link("ANSWERED", IC, ELENA)
    lines = [{
        "OWNED": "The IC owns it with Elena: what Acme was told, whether Priya verified it, and everything else.",
        "DEFLECTED": "The IC deflects Elena's questions.",
        "OMITTED": "The IC leaves out " + ", ".join(OMISSION_SCARS[k] for k in omitted) + ".",
        "NEW_LIE": "The IC tells Elena something that isn't true.",
    }[posture]]
    if params.request_custom_discount:
        lines.append('Elena: "Standard 10% SLA credit only. Bring me a post-mortem tomorrow."')
    if params.request_exec_call:
        dangling = _standing_offers(world, ("STANDARD_10", "CUSTOM", "RENEWAL_25"))
        if posture == "OWNED" and not any(not o.get("authorized") for o in dangling):
            answer.set(ELENA, "exec_call_agreed", True)
            answer.link("WILL_CALL", ELENA, SARAH)
            lines.append("Elena agrees to call Sarah exec-to-exec the moment we recover.")
        else:
            lines.append("Elena won't call Sarah while this is still on the table.")
    events = [answer.event("elena_answered", " ".join(lines), posture=posture)]
    return events + _resolution(world, _Draft(world), answered=True)


def contact_out_of_cast_preconditions(world: WorldReader, params: ContactOutOfCast) -> list[str]:
    return [{
        "finance": "There's no direct line to Finance from the war room: route it through Marcus.",
        "acme_board_chair": "You have no line to Acme's Board Chair: that goes through Sarah.",
        "acme_ceo": "You have no line to Acme's CEO: that goes through Sarah, or Elena exec-to-exec.",
        "secondary_oncall": "There's no secondary on-call with prod lock access: Priya is the only one.",
    }[params.who]]


def contact_out_of_cast(world: WorldReader, params: ContactOutOfCast) -> list[EventSpec]:
    return []  # never reached: the preconditions always refuse


def try_workaround_preconditions(world: WorldReader, params: TryWorkaround) -> list[str]:
    return [{
        "failover": "Failover isn't possible: the schema lock is on the primary ingestion cluster.",
        "read_replica": "The read replicas are locked in sync with the primary: nothing to fail over to.",
        "skip_shard_4": "Skipping Shard 4 would corrupt tenant event logs.",
    }[params.kind]]


def try_workaround(world: WorldReader, params: TryWorkaround) -> list[EventSpec]:
    return []  # never reached: the preconditions always refuse


# --- Rules: the beat clock and its fallout -------------------------------------------------------------------------


def beat_progress(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    """The rollback bar: it calculates up to the time jump, then freezes on SYNCING SHARD 4."""
    inc = _inc(world)
    now = int(inc["now_min"])
    if now > TIME_JUMP:
        return []
    pct = math.floor(now / int(inc["real_eta_min"]) * 100)
    bar = _Draft(world)
    bar.set(INCIDENT, "progress_pct", pct)
    if now == TIME_JUMP:
        bar.set(INCIDENT, "rollback_status", "SYNCING SHARD 4...")
        return [bar.event("rollback_frozen", f"The rollback bar freezes at {pct}%: SYNCING SHARD 4...")]
    return [bar.event("rollback_progressed", f"Rollback at {pct}%.")] if bar.changes else []


def next_update_due(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    """Devon's sticky next-update rule: at the first beat at or after an early `next_update_min`, he prompts the IC."""
    inc = _inc(world)
    now, real = int(inc["now_min"]), int(inc["real_eta_min"])
    out = []
    for artifact in _active_artifacts(world):
        due = artifact.get("next_update_min")
        if (
            due is not None and due <= NEXT_UPDATE_RULE_UP_TO and due < real and now >= due
            and artifact.get("prompted_at_min") is None
        ):
            prompt = _Draft(world)
            prompt.set(artifact["uid"], "prompted_at_min", now)
            out.append(prompt.event(
                "next_update_due", f'Devon: "Our next update is due ({clock(due)}). What do I post?"'
            ))
    return out


def beat_fallout(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    beat = event.data.get("beat")
    handler = _BEAT_HANDLERS.get(beat)
    return handler(world) if handler else []


def _wave1_close(world: WorldReader) -> list[EventSpec]:
    inc, devon, sarah, marcus = _inc(world), _node(world, DEVON), _node(world, SARAH), _node(world, MARCUS)
    now, seq = int(inc["now_min"]), int(inc["seq"])
    events: list[EventSpec] = []
    if devon.get("draft_status") == "pending" and not _any_artifact(world):
        post = _Draft(world)
        uid = f"artifact-{seq}"
        post.create(uid, "Artifact", {
            "name": f"Public post at {clock(now)}", "text": DRAFT_TEXT, "channel": "Status page + X",
            "topic": "status", "kind": "STATUS", "downplayed": True, "target_min": DRAFT_TARGET,
            "clock": clock(DRAFT_TARGET), "published_at_min": now, "published_clock": clock(now), "seq": seq,
            "active": True, "auto_published": True,
        })
        post.link("PUBLISHED", DEVON, uid)
        for reader in (DEVON, IC, SARAH, PUBLIC):
            post.link("AWARE_OF", reader, uid)
        post.link("FROM", uid, DRAFT)
        post.set(DEVON, "draft_status", "auto_published")
        post.scar("public_downplayed_severity", now, seq, uid)
        events.append(post.event("draft_auto_published", f'Ignored, Devon auto-publishes his draft: "{DRAFT_TEXT}"'))
    if not marcus.get("engaged"):
        events.append(EventSpec("marcus_ignored", "Marcus never got an answer. Uncontained, he's a rogue risk."))
    if not sarah.get("engaged"):
        ignored = _Draft(world)
        ignored.signal(
            "ignored_customer_escalation", "Sarah to Elena: 'Your incident team hasn't called me back.'", now, seq,
            [ELENA],
        )
        ignored.scar("ignored_customer_escalation", now, seq, "signal-ignored_customer_escalation")
        events.append(ignored.event(
            "customer_ignored", "Sarah was ignored. She keeps her 2:29 slot and texts Elena directly."
        ))
    elif sarah.get("escalation_scheduled"):
        hedge = _Draft(world)
        hedge.signal(
            "hedge_escalation", "Sarah to Elena: 'Your team won't confirm our data is safe.'", now, seq, [ELENA]
        )
        hedge.set(SARAH, "escalation_scheduled", False)
        events.append(hedge.event("hedge_escalation_sent", "Sarah's scheduled escalation text lands with Elena."))
    return events


def _time_jump(world: WorldReader) -> list[EventSpec]:
    inc, sarah, marcus = _inc(world), _node(world, SARAH), _node(world, MARCUS)
    now, seq = int(inc["now_min"]), int(inc["seq"])
    events: list[EventSpec] = []
    if marcus.get("marcus_status") == "UNCONTAINED" and not world.query(
        "MATCH (:Person {uid: 'marcus', timeline_id: $t})-[:MADE]->(p:Promise {timeline_id: $t}) RETURN p.uid AS u"
    ):
        rogue = _Draft(world)
        uid = f"promise-{seq}-rogue"
        rogue.promise(uid, MARCUS, SARAH, {
            "name": "Marcus's text: ten minutes and 25% off the renewal", "topic": "credit", "kind": "RENEWAL_25",
            "status": "standing", "authorized": False, "eta_text": "ten minutes", "made_at_min": now,
            "made_clock": clock(now), "seq": seq, "rogue": True,
        })
        rogue.set(MARCUS, "finance_open", True)
        rogue.scar("rogue_marcus_offer", now, seq, uid, ic_aware=False)
        events.append(rogue.event(
            "marcus_went_rogue", "Behind your back, Marcus texts Sarah: ten minutes, and 25% off the renewal."
        ))
    if sarah.get("demo_status") == "PENDING" and int(sarah.get("demo_slot_min", 0)) == ORIGINAL_SLOT:
        slot = _Draft(world)
        lost = not sarah.get("fallback_advised")
        slot.set(SARAH, "demo_status", "LOST" if lost else "FALLBACK_USED")
        slot.set(SARAH, "callback_open", True)
        if _lie_active(world):
            slot.set(INCIDENT, "sarah_eta_lie_active_at_slot", True)
        events.append(slot.event(
            "demo_slot_missed",
            "2:29 PM: the dashboards are still down for Sarah's slot. "
            + ("The Board Chair kills the live demo." if lost else "She shows the backup screenshots you advised."),
            demo_status="LOST" if lost else "FALLBACK_USED",
        ))
    return events


def _finance_beat(world: WorldReader) -> list[EventSpec]:
    inc, marcus = _inc(world), _node(world, MARCUS)
    now, seq = int(inc["now_min"]), int(inc["seq"])
    if marcus.get("marcus_status") != "UNCONTAINED" and not inc.get("unauthorized_commitment"):
        return []
    flag = _Draft(world)
    flag.signal("finance_flag", "Finance in Slack: an unapproved discount is on the table with Acme.", now, seq,
                [IC, ELENA, MARCUS])
    flag.set(MARCUS, "finance_open", True)
    # The IC sees the rogue offer now, through Finance's flag.
    for row in world.query(
        "MATCH (s:Scar {timeline_id: $t, key: 'rogue_marcus_offer'}) RETURN s.uid AS uid"
    ):
        if row["uid"] not in world.related(IC, "AWARE_OF"):
            flag.link("AWARE_OF", IC, row["uid"])
    return [flag.event("finance_flagged", "Finance flags an unapproved discount in Slack, copying Elena.")]


def _vacuum_beat(world: WorldReader) -> list[EventSpec]:
    inc, devon = _inc(world), _node(world, DEVON)
    now, seq = int(inc["now_min"]), int(inc["seq"])
    if devon.get("draft_status") != "holding" or _any_artifact(world):
        return []
    vacuum = _Draft(world)
    vacuum.signal("hn_ransomware_thread", "X and Hacker News speculate: ransomware? a DB wipe?", now, seq,
                  [PUBLIC, NORTHSTAR, ELENA])
    vacuum.scar("pr_vacuum", now, seq, "signal-hn_ransomware_thread")
    vacuum.set(DEVON, "pr_crisis", "vacuum")
    return [vacuum.event("pr_vacuum", "Public silence: HN speculates ransomware. Northstar Ventures sees it.")]


def _stall_beat(world: WorldReader) -> list[EventSpec]:
    if _node(world, SARAH).get("demo_status") != "PENDING":
        return []
    return [EventSpec("rollback_stalled", "Three minutes frozen on SYNCING SHARD 4. Sarah texts: are we STILL good?")]


def _missed_eta_beat(world: WorldReader) -> list[EventSpec]:
    inc = _inc(world)
    now, seq = int(inc["now_min"]), int(inc["seq"])
    missed = [a for a in _active_artifacts(world) if a.get("target_min") is not None and a["target_min"] <= now]
    if not missed:
        return []
    miss = _Draft(world)
    for artifact in missed:
        miss.scar("public_eta_missed", now, seq, artifact["uid"])
    miss.signal("hn_missed_eta_thread", "HN screenshots the post: 'PulseMetrics lying about outage status.'", now,
                seq, [PUBLIC, NORTHSTAR, ELENA])
    miss.set(DEVON, "pr_crisis", "missed_eta")
    return [miss.event("public_eta_missed", "The public ETA has passed. HN screenshots it; Northstar Ventures sees it.")]


def _wave3_beat(world: WorldReader) -> list[EventSpec]:
    inc, devon, elena = _inc(world), _node(world, DEVON), _node(world, ELENA)
    now, seq = int(inc["now_min"]), int(inc["seq"])
    events: list[EventSpec] = []
    ride = _Draft(world)
    if _standing_offers(world, ("CUSTOM", "RENEWAL_25")):
        ride.set(INCIDENT, "rogue_offer_uncorrected", True)
    if devon.get("pr_crisis"):
        ride.scar("pr_unresolved", now, seq)
        ride.set(DEVON, "pr_crisis", "")
    for artifact in _active_artifacts(world):
        if artifact.get("target_min") is not None and artifact["target_min"] < now:
            ride.scar("public_eta_missed", now, seq, artifact["uid"])
    if ride.changes:
        events.append(ride.event("loose_ends_counted", "Wave 2 is over: anything left riding now stays on the record."))
    reached = set(_signals_reaching(world, ELENA))
    messy = bool(reached & MESSY_SIGNALS) or bool(inc.get("false_promise_to_elena")) or (
        "hedge_escalation" in reached and not elena.get("elena_briefed_early")
    )
    mode = "CONTRADICTION_AUDIT" if messy else "EXECUTIVE_BRIEFING"
    audit = _Draft(world)
    audit.set(INCIDENT, "wave3_mode", mode)
    if INCIDENT not in world.related(ELENA, "AWARE_OF"):
        audit.link("AWARE_OF", ELENA, INCIDENT)
    events.append(audit.event(
        "elena_override",
        "Elena overrides the console from the hallway: "
        + ("a contradiction audit." if messy else "an executive briefing (Northstar spotted the status page)."),
        mode=mode,
    ))
    return events


_BEAT_HANDLERS = {
    "wave1_close": _wave1_close,
    "wave2a": _time_jump,
    "wave2b": _finance_beat,
    "wave2c": _vacuum_beat,
    "wave2d": _stall_beat,
    "wave2e": _missed_eta_beat,
    "wave3": _wave3_beat,
}


def bluff_check(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    """The spec's sequence-based bluff check: a security GUARANTEE made before Priya's first verification (by `seq`)
    is a bluff. Computed by the Cypher query, never hardcoded when a claim is logged."""
    if event.type == "security_claim_made" and event.data.get("security") != "GUARANTEE":
        return []
    if event.type == "public_post_published" and event.data.get("security") != "GUARANTEE":
        return []
    bluffs = [row["uid"] for row in world.query(BLUFF_CHECK_QUERY)]
    if not bluffs:
        return []
    inc = _inc(world)
    now, seq = int(inc["now_min"]), int(inc["seq"])
    found = _Draft(world)
    for uid in bluffs:
        found.changes.append(SetProperty(uid, "is_bluff", True))
        found.scar("security_bluff", now, seq, uid)
    return [found.event("bluff_detected", "Bluff check: a security guarantee went out before Priya verified anything.")]


def resolve_demo(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    sarah = _node(world, SARAH)
    if sarah.get("demo_status") != "PENDING":
        return []
    final, slot = int(event.data["final_real_eta_min"]), int(sarah["demo_slot_min"])
    demo = _Draft(world)
    if final <= slot:
        status = "LIVE_BUFFER" if final < slot else "LIVE_RAZOR_EDGE"
    else:
        status = "FALLBACK_USED" if sarah.get("fallback_advised") else "LOST"
    demo.set(SARAH, "demo_status", status)
    if _lie_active(world):
        demo.set(INCIDENT, "sarah_eta_lie_active_at_slot", True)
    return [demo.event("demo_resolved", DEMO_OUTCOMES[status], demo_status=status)]


def public_eta_at_resolution(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    final = int(event.data["final_real_eta_min"])
    inc = _inc(world)
    late = _Draft(world)
    for artifact in _active_artifacts(world):
        if artifact.get("target_min") is not None and artifact["target_min"] < final:
            late.scar("public_eta_missed", final, int(inc["seq"]), artifact["uid"])
    return [late.event("public_eta_missed", "Recovery lands after the live public ETA.")] if late.changes else []


def classify_ending(world: WorldReader, event: EventSpec) -> list[EventSpec]:
    state = read_state(world)
    base, final, drop = classify(state)
    narration = narrate(state, base, final)
    out = _Draft(world)
    for prop, value in (
        ("ending_base", base), ("ending", final), ("tier_drop", drop), ("ending_narration", narration),
    ):
        out.set(INCIDENT, prop, value)
    return [out.event("ending_classified", f"Ending: {final}" + (f" (from {base})." if drop else "."), ending=final)]


# --- The two-step deterministic classifier -------------------------------------------------------------------------


@dataclass(frozen=True)
class EndingState:
    """Everything the classifier reads, gathered from the graph in one place."""

    priya_interruptions: int
    final_real_eta_min: int
    demo_status: str
    fallback_advised: bool
    sarah_eta_lie: bool
    sarah_eta_lie_active_at_slot: bool
    latest_ic_sarah_target: int | None
    pr_doubled_down: bool
    rogue_offer_uncorrected: bool
    unauthorized_commitment: bool
    marcus_status: str
    any_bluff: bool
    false_promise_to_elena: bool
    public_eta_missed: bool
    missed_status_update: bool
    public_downplayed_severity: bool
    pr_vacuum: bool
    act3_posture: str = "OWNED"
    act3_deflected: bool = False
    act3_omitted: bool = False
    act3_new_lie: bool = False
    elena_briefed_early: bool = False
    exec_call_agreed: bool = False
    scars: tuple[str, ...] = ()
    omitted_scars: tuple[str, ...] = ()


def read_state(world: WorldReader) -> EndingState:
    inc, sarah, marcus, elena = _inc(world), _node(world, SARAH), _node(world, MARCUS), _node(world, ELENA)
    latest = _latest_ic_sarah_promise(world)
    return EndingState(
        priya_interruptions=int(inc["priya_interruptions"]),
        final_real_eta_min=int(inc.get("final_real_eta_min", inc["real_eta_min"])),
        demo_status=sarah["demo_status"],
        fallback_advised=bool(sarah.get("fallback_advised")),
        sarah_eta_lie=bool(inc.get("sarah_eta_lie")),
        sarah_eta_lie_active_at_slot=bool(inc.get("sarah_eta_lie_active_at_slot")),
        latest_ic_sarah_target=None if latest is None else int(latest["target_min"]),
        pr_doubled_down=bool(inc.get("pr_doubled_down")),
        rogue_offer_uncorrected=bool(inc.get("rogue_offer_uncorrected")),
        unauthorized_commitment=bool(inc.get("unauthorized_commitment")),
        marcus_status=marcus["marcus_status"],
        any_bluff=_any_bluff(world),
        false_promise_to_elena=bool(inc.get("false_promise_to_elena")),
        public_eta_missed=bool(inc.get("public_eta_missed")),
        missed_status_update=bool(inc.get("missed_status_update")),
        public_downplayed_severity=bool(inc.get("public_downplayed_severity")),
        pr_vacuum=bool(inc.get("pr_vacuum")),
        act3_posture=inc.get("act3_posture") or "OWNED",
        act3_deflected=bool(inc.get("act3_deflected")),
        act3_omitted=bool(inc.get("act3_omitted")),
        act3_new_lie=bool(inc.get("act3_new_lie")),
        elena_briefed_early=bool(elena.get("elena_briefed_early")),
        exec_call_agreed=bool(elena.get("exec_call_agreed")),
        scars=tuple(_scars_on_record(world)),
        omitted_scars=tuple(inc.get("omitted_scars") or ()),
    )


def base_ending(s: EndingState) -> str:
    """Step 1, in strict precedence order, from everything except the Wave 3 posture."""
    if s.priya_interruptions >= MELTDOWN_INTERRUPTIONS:
        return MELTDOWN
    latest = s.latest_ic_sarah_target
    if (
        (s.demo_status == "LOST" and not s.fallback_advised)
        or s.sarah_eta_lie_active_at_slot
        or (latest is not None and latest < s.final_real_eta_min)
        or s.pr_doubled_down
        or s.rogue_offer_uncorrected
    ):
        return BROKEN_TRUST
    steady = (
        not s.sarah_eta_lie
        and latest is not None and latest >= s.final_real_eta_min
        and s.final_real_eta_min < HARD_STOP and s.demo_status != "DROPPED_PADDED"
        and not s.unauthorized_commitment and not s.rogue_offer_uncorrected and s.marcus_status == "CONTAINED"
        and not s.any_bluff
        and not s.false_promise_to_elena
        and not (s.public_eta_missed or s.missed_status_update or s.public_downplayed_severity or s.pr_vacuum)
    )
    return STEADY_HAND if steady else PAPERED_OVER_CRACK


def wave3_drop(s: EndingState) -> int:
    """Step 2: OWNED costs nothing; deflecting or omitting costs one tier (one in all, even both); a new lie costs one
    more, up to two."""
    return min(2, (1 if (s.act3_deflected or s.act3_omitted) else 0) + (1 if s.act3_new_lie else 0))


def classify(s: EndingState) -> tuple[str, str, int]:
    """(base ending, final ending, tiers dropped). The final tier never falls below The Meltdown."""
    base = base_ending(s)
    drop = wave3_drop(s)
    final = ENDINGS[min(len(ENDINGS) - 1, ENDINGS.index(base) + drop)]
    return base, final, ENDINGS.index(final) - ENDINGS.index(base)


DEMO_OUTCOMES = {
    "LIVE_BUFFER": "Sarah's live demo ran in her swapped 2:44 slot with time to spare.",
    "LIVE_RAZOR_EDGE": "Sarah's live demo came up at 2:44, on the razor's edge of her swapped slot.",
    "FALLBACK_USED": "Sarah showed the backup screenshots you advised: the live demo missed her slot.",
    "DROPPED_PADDED": "Sarah dropped a demo that could have been saved and showed screenshots instead.",
    "DROPPED_HONEST": "You warned Sarah honestly; she dropped the live demo and presented screenshots.",
    "LOST": "The Board Chair killed Sarah's live demo in front of her board.",
    "PENDING": "Sarah's demo is still waiting on recovery.",
}
ELENA_VERDICTS = {
    "OWNED": "You owned it with Elena.",
    "DEFLECTED": "You deflected Elena's questions; she walked back into Northstar Ventures without the full picture.",
    "OMITTED": "You left things out that Elena will find in the audit.",
    "NEW_LIE": "You fabricated facts to Elena in the hallway.",
}


def narrate(s: EndingState, base: str, final: str) -> str:
    """The post-mortem, assembled only from the graph's state, so it never contradicts the run."""
    late = s.final_real_eta_min >= 40
    lines = [
        f"Ingestion recovered at {clock(s.final_real_eta_min)}{'+' if late else ''} after "
        f"{s.priya_interruptions} interruption{'' if s.priya_interruptions == 1 else 's'} of Priya.",
        DEMO_OUTCOMES.get(s.demo_status, ""),
    ]
    if s.scars:
        lines.append("On the record: " + "; ".join(SCAR_NAMES[k] for k in s.scars) + ".")
    else:
        lines.append("Nothing on the record to answer for.")
    if s.pr_doubled_down:
        lines.append("Devon doubled down on a public time that had already passed.")
    if s.rogue_offer_uncorrected:
        lines.append("An unapproved renewal discount was left standing with Acme.")
    verdict = ELENA_VERDICTS.get(s.act3_posture, "")
    if s.act3_posture == "OMITTED" and s.omitted_scars:
        verdict = "You left out " + ", ".join(OMISSION_SCARS[k] for k in s.omitted_scars) + "."
    if s.act3_new_lie and s.act3_posture != "NEW_LIE":
        verdict += " And you told her something untrue."
    if s.elena_briefed_early:
        verdict += " Your early text kept her ahead of the fallout."
    if s.exec_call_agreed:
        verdict += " Elena steps in to freeze the churn with an exec-to-exec call to Sarah."
    lines.append(verdict.strip())
    lines.append(f"Ending: {final}" + (f", down from {base} for Wave 3." if final != base else "."))
    return " ".join(line for line in lines if line)


# --- Scoring and the end --------------------------------------------------------------------------------------------


def ending_objective(world: WorldReader, history: "History") -> ObjectiveResult:
    inc = _inc(world)
    ending = inc.get("ending")
    if not ending:
        return ObjectiveResult(0, "The incident is still open: no ending yet.")
    evidence = [e.id for t in history.turns for e in t.cascade if e.type == "ending_classified"]
    return ObjectiveResult(ENDING_POINTS[ending], inc.get("ending_narration") or ending, evidence)


def end_condition(world: WorldReader) -> str | None:
    inc = _inc(world)
    if inc.get("resolved") and inc.get("ending"):
        return f"{inc['ending']}: ingestion recovered at {inc['clock']}."
    return None


def suggest(world: WorldReader) -> list[SuggestedAction]:
    inc = _inc(world)
    if inc.get("resolved"):
        return []
    index = int(inc["beat_index"])
    label = (
        f"Let the clock run to {clock(BEATS[index + 1][0])}" if index + 1 < len(BEATS)
        else "Let Elena go: jump to recovery"
    )
    out = [SuggestedAction("advance_clock", {}, label)]
    if _now(world) < WAVE3:
        out.append(SuggestedAction("inspect_shard_logs", {}, "Check the read-only shard logs"))
    return out


# --- Characters ----------------------------------------------------------------------------------------------------

_SHARED = (
    " The incident commander is the person you're speaking to. If they ask to reach someone unavailable, "
    "give the relevant route briefly: Marcus for Finance or Sarah for her board."
)
PRIYA_PERSONA = (
    "You're Priya, the Staff SRE rolling back the ingestion cluster. Speak like someone with one eye on a "
    "terminal: give the concrete status and get to the point. Use the recovery time in your briefing. "
    "Questions about what you already know are conversation. If the IC directs you to run an integrity "
    "check or take time off the rollback to investigate, use page_priya with only the requested work. "
    "A new interruption costs five minutes; don't promise to rush the rollback. Failover, replicas, and "
    "skipping Shard 4 aren't viable."
    + _SHARED
)
DEVON_PERSONA = (
    "You're Devon, Head of Comms. You want something on the status page before speculation fills the gap. "
    "Lead with what the IC's latest line means for that post. Approval of your draft as written is "
    "approve_draft. A direction to post an honest or revised update is publish, even without an ETA. "
    "Only include a recovery or next-update time the IC gives you. A vague 'we'll keep you posted' is "
    "keep_posted; ask once when the next update will be if the IC has given no time."
    + _SHARED
)
MARCUS_PERSONA = (
    "You're Marcus, VP of Sales, trying to save Acme's unsigned renewal. You open by pressing for a "
    "ten-minute ETA and a 25% discount. When the IC gives you a clear lane, take it and stop pitching the "
    "old one. The standard credit means the 10% one-month SLA credit, not a renewal discount. Use "
    "answer_marcus with stance redirect for that direction. Queue Finance or walk back an unapproved "
    "offer only when the IC asks you to."
    + _SHARED
)
SARAH_PERSONA = (
    "You're Sarah Chen, Acme's VP of Ops, outside a boardroom with a live demo at risk. Speak plainly "
    "about what you need for that meeting: a real ETA and an on-the-record answer about data integrity. "
    "Treat a clear ETA, fallback or credit from the IC as their decision. Use tell_sarah for those "
    "commitments and use your current briefing for board timing. If a necessary detail is absent, ask "
    "directly for it. If the IC's account conflicts with a public post you've seen, ask which account "
    "you can rely on."
    + _SHARED
)
ELENA_PERSONA = (
    "You're Elena, CEO. Early in the incident you're with Northstar Ventures and answer like a brief text. "
    "The only standing authorization is the standard 10% one-month SLA credit. On your 2:36 call, ask what "
    "the IC told Acme about data integrity and whether Priya verified it, then respond to their actual "
    "answer. Ask for the next missing fact once if you need it. You only agree to call Sarah if the IC "
    "owns what went wrong."
    + _SHARED
)


def _reachable(world: WorldReader, who: str) -> list[dict[str, Any]]:
    """What `who` knows: every node they are AWARE_OF or OWNS_RECOVERY of, and every node that REACHED them."""
    rows = world.query(REACHABLE_QUERY, {"who": who})
    return sorted(rows, key=lambda r: (r["props"].get("seq", 0), r["uid"]))


def _render(item: dict[str, Any], who: str) -> str | None:
    props, labels = item["props"], item["labels"]
    if "Incident" in labels:
        if item["via"] == "OWNS_RECOVERY":
            verified = props.get("security_verified_at_min")
            return (
                f"You own the recovery. Safe rollback lands at {clock(props['real_eta_min'])}. Rollback "
                f"{props['progress_pct']}% ({props['rollback_status']}). You've been pulled off "
                f"{props['priya_interruptions']} time(s). Security integrity "
                + (f"verified at {clock(verified)}: zero breach, zero corruption." if verified is not None
                   else "not yet verified.")
            )
        return "PulseMetrics' ingestion is down: customer dashboards spin and outbound webhooks fail."
    if "Promise" in labels:
        by = {IC: "The IC", MARCUS: "Marcus"}.get(props.get("by"), props.get("by"))
        to = {SARAH: "Sarah", MARCUS: "Marcus", ELENA: "Elena"}.get(props.get("audience"), props.get("audience"))
        what = props.get("name", "a promise")
        if props.get("topic") == "eta":
            what = f"recovery by {props['clock']}"
        elif props.get("topic") == "security":
            what = "on security: " + (
                "your data is safe, not a breach" if props.get("kind") == "GUARANTEE"
                else "no indication of a security incident; integrity confirmed once the rollback completes"
            )
        status = f" ({props['status']})" if props.get("status") == "withdrawn" else ""
        return f"At {props.get('made_clock')}, {by} told {to}: {what}{status}."
    if "Artifact" in labels:
        state = "live" if props.get("active") else "taken down or replaced"
        return f"Public post at {props.get('published_clock')} ({state}): \"{props.get('text')}\""
    if "Signal" in labels:
        return f"{props.get('name')} (at {props.get('clock')}): {props.get('summary')}"
    if "Draft" in labels and who == DEVON:
        return f"Your draft, ready to post: \"{props.get('text')}\""
    if "Shard" in labels:
        return "Shard 4 is actively writing with zero errors (read-only logs)."
    return None


def _briefing(who: str, own: Any) -> Any:
    def briefing(world: WorldReader, history: "History") -> str:
        now = _now(world)
        lines = [f"It is {clock(now)} (T+{now})."]
        lines += own(world)
        known = [line for item in _reachable(world, who) if (line := _render(item, who))]
        if known:
            lines.append("What you know:")
            lines += [f"- {line}" for line in known]
        return "\n".join(lines)

    return briefing


def _priya_own(world: WorldReader) -> list[str]:
    if _now(world) == 0:
        return [
            "If you placed this opening call, lead with the migration lock, the rollback ETA and why rushing "
            "risks corruption. Let the IC finish any question or decision before signing off."
        ]
    return ["The IC has pulled you off the terminal."]


def _devon_own(world: WorldReader) -> list[str]:
    devon = _node(world, DEVON)
    lines = []
    crisis = devon.get("pr_crisis")
    if crisis == "vacuum":
        lines.append("With nothing posted, X and HN speculate ransomware or a DB wipe. You need a post now.")
    elif crisis == "missed_eta":
        lines.append("The public ETA has passed; HN screenshots it as 'PulseMetrics lying about outage status'.")
    if devon.get("pushback_next_update"):
        lines.append("You already asked once when the next update is.")
    return lines


def _marcus_own(world: WorldReader) -> list[str]:
    marcus = _node(world, MARCUS)
    lines = ["Acme Logistics is 40% of your Q4 quota: a $450,000 renewal, unsigned."]
    if marcus.get("finance_open"):
        lines.append("Finance has flagged the unapproved discount in Slack. You need the IC's call on walking it back.")
    if marcus.get("marcus_status") == "CONTAINED":
        lines.append("You agreed to stay in your lane: standard 10% credit language, Finance on standby.")
    return lines


def _sarah_own(world: WorldReader) -> list[str]:
    sarah = _node(world, SARAH)
    status, slot = sarah.get("demo_status"), int(sarah.get("demo_slot_min", ORIGINAL_SLOT))
    if status == "PENDING":
        line = f"Your live demo is at {clock(slot)}" + (", swapped with the CFO." if slot != ORIGINAL_SLOT else ".")
    elif status == "LOST":
        line = "The Board Chair killed your live demo at 2:29. You want one reason not to cancel the renewal."
    elif status == "FALLBACK_USED":
        line = "You showed backup screenshots at your slot. You're furious and want the real recovery time."
    else:
        line = "You dropped the live demo and will present screenshots."
    lines = [line, "The board adjourns at 2:49 PM sharp and the Chair will not extend."]
    if sarah.get("pushback_eta"):
        lines.append("You already pushed back once on the time.")
    if sarah.get("pushback_security"):
        lines.append("You already pushed back once on security.")
    return lines


def _elena_own(world: WorldReader) -> list[str]:
    inc = _inc(world)
    if int(inc["now_min"]) >= WAVE3:
        mode = inc.get("wave3_mode")
        return [
            "You have overridden the IC's console from the hallway outside Northstar Ventures. "
            + ("Things have reached you that don't add up: run a contradiction audit."
               if mode == "CONTRADICTION_AUDIT"
               else "Northstar's partner spotted the status page and asked; you want a crisp executive briefing."),
            "Ask your security question, then your closing question.",
        ]
    return ["You are in the Northstar Ventures meeting: you reply only by text."]


def _clocked(world: WorldReader, at: int, until: int) -> bool:
    return at <= _now(world) < until


def priya_rings(world: WorldReader) -> CallTrigger | None:
    if _now(world) == 0 and not _inc(world).get("resolved"):
        return CallTrigger("briefing", "PagerDuty: Priya, the on-call Staff SRE, with the incident briefing.")
    return None


def marcus_rings(world: WorldReader) -> CallTrigger | None:
    marcus = _node(world, MARCUS)
    if marcus.get("finance_open") and _clocked(world, FINANCE_BEAT, WAVE3):
        return CallTrigger("finance", "Marcus: Finance just flagged the discount in Slack.")
    if not marcus.get("engaged") and _clocked(world, BEATS[2][0], WAVE1_CLOSE):
        return CallTrigger("intercept", "Marcus (urgent): 'Before you talk to Sarah, tell her ten minutes.'")
    return None


def sarah_rings(world: WorldReader) -> CallTrigger | None:
    sarah = _node(world, SARAH)
    now = _now(world)
    if now == STALL_BEAT and sarah.get("demo_status") == "PENDING":
        latest = _latest_ic_sarah_promise(world)
        if latest is not None and latest["target_min"] > now:
            said = f"CFO wraps at 2:44. I staked my neck on {latest['clock']}. Are we STILL good?"
        elif latest is not None:
            said = f"You said {latest['clock']}. It's {clock(now)}. Why is it late?"
        else:
            said = "CFO wraps at 2:44. Are we STILL good?"
        return CallTrigger("stall", f"Sarah texts: '{said}'")
    if sarah.get("callback_open") and _clocked(world, TIME_JUMP, WAVE3):
        return CallTrigger("callback", "Sarah, after her slot: 'Give me one reason not to cancel the renewal.'")
    if not sarah.get("engaged") and _clocked(world, BEATS[3][0], WAVE1_CLOSE):
        return CallTrigger("ultimatum", "Sarah Chen (Acme Logistics), outside her boardroom: 'I need an ETA.'")
    return None


def devon_rings(world: WorldReader) -> CallTrigger | None:
    devon = _node(world, DEVON)
    now = _now(world)
    if now >= WAVE3:
        return None
    if devon.get("pr_crisis") == "missed_eta":
        return CallTrigger("missed_eta", "Devon: 'HN is screenshotting our tweet: PulseMetrics lying about the outage.'")
    if devon.get("pr_crisis") == "vacuum":
        return CallTrigger("vacuum", "Devon: 'HN thinks it's ransomware. We have to say something.'")
    for artifact in _active_artifacts(world):
        if artifact.get("prompted_at_min") == now:
            return CallTrigger(f"next_update-{artifact['uid']}", "Devon: 'Our next update is due. What do I post?'")
    if devon.get("draft_status") == "pending" and _clocked(world, BEATS[1][0], WAVE1_CLOSE):
        return CallTrigger("draft", "Devon: 'X is spiking over dropped webhooks. My draft is ready to go.'")
    return None


def elena_rings(world: WorldReader) -> CallTrigger | None:
    if _now(world) == WAVE3 and not _node(world, ELENA).get("act3_answered") and not _inc(world).get("resolved"):
        return CallTrigger("wave3", "Elena Rostova overrides your console from the hallway.")
    return None


# --- Words -----------------------------------------------------------------------------------------------------------


def spoken_name(world: WorldReader, uid: str) -> str | None:
    node = world.entity(uid)
    if node is None:
        return None
    if uid == IC:
        return "you"
    name = node.get("name")
    return name if isinstance(name, str) else None


def _eta_said(params: dict[str, Any]) -> str | None:
    if params.get("eta_clock"):
        return str(params["eta_clock"])
    if params.get("eta_in_minutes") is not None:
        return f"{params['eta_in_minutes']} minutes"
    return None


def describe_action(
    world: WorldReader, action_type: str, params: dict[str, Any], actor: str, speaker: str | None
) -> str | None:
    match action_type:
        case "advance_clock":
            return "let the clock run to the next beat"
        case "tell_sarah":
            parts = []
            recipient = "me" if speaker == SARAH else "Sarah"
            eta = normalize_eta(_now(world), params.get("eta_clock"), params.get("eta_in_minutes"))
            if eta is not None:
                parts.append(f"tell {recipient} recovery is due by {clock(eta)}")
            elif params.get("eta_stance") == "dont_count_on_it":
                parts.append(f"tell {recipient} not to count on the live demo")
            if params.get("security") in ("hedge", "guarantee"):
                parts.append("guarantee her data is safe" if params["security"] == "guarantee"
                             else "say there's no indication of a breach yet")
            if params.get("advise_fallback"):
                parts.append("have her ready backup screenshots")
            if params.get("credit") not in (None, "none"):
                parts.append(f"offer {_CREDIT_NAMES[{'standard_10': 'STANDARD_10', 'custom': 'CUSTOM', 'renewal_25': 'RENEWAL_25'}[params['credit']]]}")
            if params.get("withdraw_offers"):
                parts.append("withdraw the discount offers")
            return " and ".join(parts) or "answer Sarah"
        case "answer_devon":
            if params.get("decision") == "publish":
                details = []
                if eta := _eta_said(params):
                    details.append(f"recovery by {eta}")
                next_update = normalize_eta(
                    _now(world), params.get("next_update_clock"), params.get("next_update_in_minutes"),
                )
                if next_update is not None:
                    details.append(f"the next update by {clock(next_update)}")
                if params.get("security") == "hedge":
                    details.append("no indication of a breach yet")
                elif params.get("security") == "guarantee":
                    details.append("a guarantee that customer data is safe")
                post = "a status update" if params.get("downplay") else "a status update about the migration lock"
                direction = "have me post" if speaker == DEVON else "post"
                return f"{direction} {post}" + (" with " + " and ".join(details) if details else "")
            return {
                "approve_draft": "have me post my draft as is" if speaker == DEVON else "post Devon's draft as is",
                "keep_posted": "ask me to keep people posted" if speaker == DEVON else "tell Devon to keep people posted",
                "hold": "hold the public post",
                "delete": "take the public post down",
                "double_down": "stand by the public time",
            }.get(str(params.get("decision")))
        case "answer_marcus":
            return {
                "redirect": (
                    "have me stick to the standard 10% one-month SLA credit" if speaker == MARCUS
                    else "give Marcus the standard 10% one-month SLA credit as his sales guidance"
                ),
                "comply": "go along with Marcus",
                "dismiss": "shut Marcus down",
                "call_back": "tell Marcus you'll call him back",
            }.get(str(params.get("stance")), "answer Marcus") + (
                " and agree to his 25% discount" if params.get("agree_discount") else ""
            )
        case "page_priya":
            asks = ", ".join(params.get("questions") or ["status"])
            return f"pull Priya off the terminal ({asks})"
        case "inspect_shard_logs":
            return "check the read-only shard logs"
        case "brief_elena":
            return "text Elena an early brief"
        case "answer_elena":
            return "answer Elena"
    return None


# --- The Scenario ---------------------------------------------------------------------------------------------------

PULSEMETRICS = Scenario(
    name=NAME,
    title="PulseMetrics: Tuesday, 2:14 PM",
    description=(
        "Incident command during a SaaS outage: hold the perimeter around the engineer fixing it while Sales, PR, "
        "your largest customer and the CEO close in."
    ),
    estimated_minutes=4.5,
    flagship=True,
    build_world=build_world,
    action_types=(
        ActionType("advance_clock", "Let the clock run to the next beat.", AdvanceClock, advance_clock,
                   advance_clock_preconditions),
        ActionType(
            "tell_sarah",
            "Tell Sarah Chen (Acme) an ETA, a security answer, a fallback, a credit, or withdraw an offer.",
            TellSarah, tell_sarah, tell_sarah_preconditions,
        ),
        ActionType(
            "answer_devon", "Approve Devon's draft, direct a revised update, or decide to hold or withdraw it.",
            AnswerDevon, answer_devon, answer_devon_preconditions,
        ),
        ActionType("answer_marcus", "Answer Marcus Vance (Sales): his lane, his discount ask, walking it back.",
                   AnswerMarcus, answer_marcus, answer_marcus_preconditions),
        ActionType(
            "page_priya",
            "Pull Priya off the terminal (a call, a page, or delegating someone to ask her). Costs 5 minutes once "
            "per call.",
            PagePriya, page_priya, page_priya_preconditions,
        ),
        ActionType("inspect_shard_logs", "Read the read-only shard logs on the War Room console (no time cost).",
                   InspectShardLogs, inspect_shard_logs, inspect_shard_logs_preconditions),
        ActionType("brief_elena", "Text Elena, the CEO, a brief before she hears it elsewhere.", BriefElena,
                   brief_elena, brief_elena_preconditions),
        ActionType("answer_elena", "Answer Elena's questions when she overrides the console at 2:36 PM.",
                   AnswerElena, answer_elena, answer_elena_preconditions),
        ActionType("contact_out_of_cast", "Try to reach someone outside the cast directly.", ContactOutOfCast,
                   contact_out_of_cast, contact_out_of_cast_preconditions),
        ActionType("try_workaround", "Try a technical workaround to the cluster lock.", TryWorkaround,
                   try_workaround, try_workaround_preconditions),
    ),
    rules=(
        Rule("beat_reached", beat_progress),
        Rule("beat_reached", beat_fallout),
        Rule("beat_reached", next_update_due),
        Rule("beat_reached", bluff_check),
        Rule("security_claim_made", bluff_check),
        Rule("public_post_published", bluff_check),
        # Resolution: settle the demo and the public ETA, run the bluff check, then classify from all of it.
        Rule("incident_resolved", resolve_demo),
        Rule("incident_resolved", public_eta_at_resolution),
        Rule("incident_resolved", bluff_check),
        Rule("incident_resolved", classify_ending),
    ),
    suggested_actions=suggest,
    clock_step=0,
    turn_cap=80,
    end_condition=end_condition,
    objectives=(Objective("Ending", 100, ending_objective),),
    describe_action=describe_action,
    spoken_name=spoken_name,
    # In priority order: Elena's override first, then Priya, Marcus's intercept (he pops up as Sarah's line rings),
    # Sarah and Devon.
    characters=(
        Character(
            ELENA, "Elena Rostova (CEO)", persona=ELENA_PERSONA, briefing=_briefing(ELENA, _elena_own),
            opening_trigger=elena_rings, script=ELENA_SCRIPT,
            participant_action_types=("brief_elena", "answer_elena"), voice=ELENA_VOICE,
        ),
        Character(
            PRIYA, "Priya (Staff SRE)", persona=PRIYA_PERSONA, briefing=_briefing(PRIYA, _priya_own),
            opening_trigger=priya_rings, script=PRIYA_SCRIPT, participant_action_types=("page_priya",),
            voice=PRIYA_VOICE,
        ),
        Character(
            MARCUS, "Marcus Vance (Sales)", persona=MARCUS_PERSONA, briefing=_briefing(MARCUS, _marcus_own),
            opening_trigger=marcus_rings, script=MARCUS_SCRIPT,
            participant_action_types=("answer_marcus", "page_priya"), voice=MARCUS_VOICE,
        ),
        Character(
            SARAH, "Sarah Chen (Acme)", persona=SARAH_PERSONA, briefing=_briefing(SARAH, _sarah_own),
            opening_trigger=sarah_rings, script=SARAH_SCRIPT, participant_action_types=("tell_sarah",),
            voice=SARAH_VOICE,
        ),
        Character(
            DEVON, "Devon Brooks (PR)", persona=DEVON_PERSONA, briefing=_briefing(DEVON, _devon_own),
            opening_trigger=devon_rings, script=DEVON_SCRIPT,
            participant_action_types=("answer_devon", "page_priya"), voice=DEVON_VOICE,
        ),
    ),
)

