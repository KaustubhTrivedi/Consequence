"""Scoring a Timeline against the Scenario's Objectives, and storing the Score once the Timeline ends."""

from consequence.graph_store import Transaction
from consequence.history import highlight, read_history
from consequence.results import CascadeEvent, History, Score, ScoreLine, UnknownTimeline
from consequence.scenario import Scenario
from consequence.timelines import turn_count
from consequence.world import TimelineReader


def score(tx: Transaction, scenario: Scenario, timeline_id: str) -> Score:
    """Evaluate the Scenario's Objectives over the Timeline's world and full history (Branches included).

    While the Timeline is active the Score is provisional and nothing is stored. Once it has
    ended, its Score was stored as ScoreLine nodes evidenced by Events in the ending Turn's
    transaction, and this returns the stored Score.
    """
    rows = tx.execute("MATCH (t:Timeline {id: $t}) RETURN t.status AS status", {"t": timeline_id})
    if not rows:
        raise UnknownTimeline(timeline_id)
    ended = rows[0]["status"] == "ended"
    history = read_history(tx, timeline_id)
    events = {e.id: e for turn in history.turns for e in turn.cascade}
    if ended:
        stored = tx.execute(
            "MATCH (:Timeline {id: $t})-[:SCORED]->(s:ScoreLine) "
            "RETURN s.id AS id, s.objective AS objective, s.points AS points, s.max AS max, "
            "s.explanation AS explanation ORDER BY s.seq",
            {"t": timeline_id},
        )
        if stored:
            evidence: dict[str, list[str]] = {}
            for row in tx.execute(
                "MATCH (:Timeline {id: $t})-[:SCORED]->(s:ScoreLine)-[r:EVIDENCED_BY]->(e:Event) "
                "RETURN s.id AS id, e.id AS event ORDER BY s.seq, r.n",
                {"t": timeline_id},
            ):
                evidence.setdefault(row["id"], []).append(row["event"])
            lines = [
                _score_line(r["objective"], r["points"], r["max"], r["explanation"], evidence.get(r["id"], []), events)
                for r in stored
            ]
            return _score(timeline_id, lines, provisional=False)
    lines = evaluate(tx, scenario, timeline_id, history, events)
    if ended:
        # A store written before Scores were persisted when a Timeline ended.
        store_score(tx, timeline_id, lines)
    return _score(timeline_id, lines, provisional=not ended)


def evaluate(
    tx: Transaction, scenario: Scenario, timeline_id: str, history: History, events: dict[str, CascadeEvent]
) -> list[ScoreLine]:
    reader = TimelineReader(tx, timeline_id, turn_count(tx, timeline_id) * scenario.clock_step)
    lines = []
    for objective in scenario.objectives:
        result = objective.evaluate(reader, history)
        unknown = [i for i in result.evidence if i not in events]
        if unknown:
            raise ValueError(
                f"objective {objective.name!r} cites events not in the timeline's history: {', '.join(unknown)}"
            )
        points = min(objective.max_points, max(0, result.points))
        lines.append(
            _score_line(objective.name, points, objective.max_points, result.explanation, list(result.evidence), events)
        )
    return lines


def store_score(tx: Transaction, timeline_id: str, lines: list[ScoreLine]) -> None:
    for n, line in enumerate(lines, start=1):
        line_id = f"{timeline_id}-score-{n}"
        tx.execute(
            "MATCH (t:Timeline {id: $t}) CREATE (t)-[:SCORED]->(s:ScoreLine $props)",
            {
                "t": timeline_id,
                "props": {
                    "id": line_id, "seq": n, "objective": line.objective, "points": line.points,
                    "max": line.max, "explanation": line.explanation,
                },
            },
        )
        for k, event_id in enumerate(line.evidence):
            tx.execute(
                "MATCH (s:ScoreLine {id: $s}), (e:Event {id: $e}) CREATE (s)-[:EVIDENCED_BY {n: $k}]->(e)",
                {"s": line_id, "e": event_id, "k": k},
            )


def _score_line(
    objective: str, points: int, max_points: int, explanation: str, evidence: list[str], events: dict[str, CascadeEvent]
) -> ScoreLine:
    return ScoreLine(objective, points, max_points, explanation, evidence, highlight([events[i] for i in evidence]))


def _score(timeline_id: str, lines: list[ScoreLine], *, provisional: bool) -> Score:
    return Score(timeline_id, lines, sum(line.points for line in lines), sum(line.max for line in lines), provisional)
