// Judge mode's view of the call queue: the callers kept waiting (ringing or on hold) stay lit on the graph, beside
// the selected decision's ripple, and a caption says how long each has waited. Their impatience is the world's own:
// each Turn a caller waits is a `caller_waiting` Event in the ripple, raising the Character's `impatience`.

import type { QueueEntry } from "#/lib/callQueue";

/** The graph ids of the callers waiting: each one's Character entity, if the graph draws it. */
export function queueIds(entries: QueueEntry[], drawn: Set<string>): string[] {
	return [...new Set(entries.map((e) => e.uid))].filter((uid) =>
		drawn.has(uid),
	);
}

/**
 * The ids lit on the graph: the ripple's stages up to the active one, then the waiting callers. A caller a later
 * stage lights stays dark until that stage plays, so Replay and Next stage never show its consequence early.
 */
export function litWithQueue(
	stages: { highlight: string[] }[],
	active: number,
	callers: string[],
): string[] {
	const reached = stages.slice(0, active + 1).flatMap((s) => s.highlight);
	const reachedSet = new Set(reached);
	const later = new Set(
		stages
			.slice(active + 1)
			.flatMap((s) => s.highlight)
			.filter((id) => !reachedSet.has(id)),
	);
	return [...new Set([...reached, ...callers.filter((id) => !later.has(id))])];
}

/**
 * The calls read at the Turn the graph shows, or null while the two reads disagree (one landed before the other):
 * so the waiting callers and their impatience never run ahead of, or lag, the ripple on screen. Calls from an older
 * server, with no Turn, are taken as they are.
 */
export function callsAtTurn<T extends { turn?: number }>(
	calls: T | undefined,
	turn: number | undefined,
): T | null {
	if (!calls || turn === undefined) return null;
	return calls.turn === undefined || calls.turn === turn ? calls : null;
}

/** "Kept waiting: Lee family 20 min, Maintenance technician on hold 10 min", or null when nobody waits. */
export function queueCaption(
	entries: QueueEntry[],
	minutesPerTurn: number,
): string | null {
	if (entries.length === 0) return null;
	const parts = entries.map((e) => {
		const minutes = e.impatience * minutesPerTurn;
		const held = e.status === "held" ? " on hold" : "";
		return minutes > 0
			? `${e.name}${held} ${minutes} min`
			: `${e.name}${held}, just now`;
	});
	return `Kept waiting: ${parts.join(", ")}`;
}

/** Whether the queue was read at an earlier Turn than the graph shows: then it should be read again. */
export function callsBehind(
	callsTurn: number | undefined,
	shownTurn: number | undefined,
): boolean {
	return (
		callsTurn !== undefined && shownTurn !== undefined && callsTurn < shownTurn
	);
}

/** How many times one Turn gap between the queue and the graph is read again before waiting for the next change. */
export const CALLS_REFETCHES_PER_GAP = 2;

/** One Turn gap (queue read at `callsTurn`, graph at `shownTurn`) and how many reads it has had. */
export interface CallsRefetch {
	gap: string;
	attempts: number;
}

/**
 * Whether to read the queue again, and the gap's new count if so: only while it is behind the graph, not already
 * fetching, not failing (an outage waits for the next ordinary refresh), and at most CALLS_REFETCHES_PER_GAP times
 * for the same gap.
 */
export function nextCallsRefetch(
	last: CallsRefetch | null,
	state: {
		callsTurn: number | undefined;
		shownTurn: number | undefined;
		fetching: boolean;
		failed: boolean;
	},
): CallsRefetch | null {
	if (state.fetching || state.failed) return null;
	if (!callsBehind(state.callsTurn, state.shownTurn)) return null;
	const gap = `${state.callsTurn}:${state.shownTurn}`;
	const attempts = last?.gap === gap ? last.attempts : 0;
	if (attempts >= CALLS_REFETCHES_PER_GAP) return null;
	return { gap, attempts: attempts + 1 };
}
