// The call queue as the play screen shows it: who is waiting, the floating indicator's summary, and when a new
// caller is announced (once) and pinged (only once audio is unlocked, and never while muted). No DOM or audio here.

import type { Calls, WaitingCharacter } from "#/lib/api";

/** One caller in the queue the indicator lists: ringing behind the current call, or on hold. */
export type QueueEntry = WaitingCharacter;

/**
 * The callers the indicator lists, in the order to offer them: ringing callers first (priority order, as the server
 * gives them), then calls on hold (the longest held first). The current call is never listed: an open call is the
 * one on screen, and a ringing current call has its own Answer/Decline on the stage. Empty once the shift has ended.
 */
export function queueEntries(
	calls: Pick<Calls, "waiting" | "held"> | undefined,
	ended = false,
): QueueEntry[] {
	if (!calls || ended) return [];
	return [
		...calls.waiting.filter((w) => w.status !== "held"),
		...(calls.held ?? []),
	];
}

/** What the floating indicator says at a glance: who is calling, and how many are waiting in all. */
export interface QueueSummary {
	/** The caller named on the indicator: the first ringing, else the first on hold. */
	who: string;
	/** Whether that caller is ringing (calling) or on hold. */
	calling: boolean;
	/** Every caller waiting, ringing or on hold. */
	count: number;
	/** The indicator's accessible name. */
	label: string;
}

export function queueSummary(entries: QueueEntry[]): QueueSummary | null {
	if (entries.length === 0) return null;
	const first = entries.find((e) => e.status === "ringing") ?? entries[0];
	const calling = first.status === "ringing";
	const count = entries.length;
	const lead = calling
		? `${first.name} is calling`
		: `${first.name} is on hold`;
	const label = `${lead}. ${waitingText(count)}.`;
	return { who: first.name, calling, count, label };
}

function waitingText(count: number): string {
	return count === 1 ? "1 call waiting" : `${count} calls waiting`;
}

/** How long a caller has waited, in the shift's minutes: the world's own count of Turns spent waiting. */
export function waitedText(entry: QueueEntry, minutesPerTurn: number): string {
	if (entry.impatience <= 0)
		return entry.status === "held" ? "on hold" : "just rang";
	const minutes = entry.impatience * minutesPerTurn;
	return entry.status === "held"
		? `on hold, kept waiting ${minutes} min`
		: `waiting ${minutes} min`;
}

/**
 * Tracks which ringing calls this screen has already heard about, so each new caller is announced once and pinged
 * once, however often the calls are re-read or the screen re-renders. A call that goes on hold and back is not new.
 * Calls are told apart by Conversation id; a caller who rings again later rings as a new call, with a new id.
 */
export class CallArrivals {
	private seen = new Set<string>();

	/**
	 * The ringing calls in `ringing` not seen before, in order; marks them seen. `ringing` holds every ringing call's
	 * id and name, the current one included (it rings on the stage).
	 */
	arrive(
		ringing: { id: string; name: string }[],
	): { id: string; name: string }[] {
		const fresh = ringing.filter((call) => !this.seen.has(call.id));
		for (const call of fresh) this.seen.add(call.id);
		return fresh;
	}
}

/**
 * The one polite announcement for new callers, or null when nobody new rang. `waiting` is how many callers wait in
 * all after they arrived (the indicator's count, so 0 when the only new caller rings on the stage).
 */
export function arrivalAnnouncement(
	fresh: { name: string }[],
	waiting: number,
): string | null {
	if (fresh.length === 0) return null;
	const names = fresh.map((c) => c.name);
	const who =
		names.length === 1
			? `${names[0]} is calling.`
			: `${names.slice(0, -1).join(", ")} and ${names.at(-1)} are calling.`;
	return waiting > 0 ? `${who} ${waitingText(waiting)}.` : who;
}

/**
 * Whether a ping may sound for new callers: only after a user gesture has unlocked audio (browsers block sound
 * before one), never while muted, and only when someone new rang.
 */
export function shouldPing(state: {
	unlocked: boolean;
	muted: boolean;
	arrivals: number;
}): boolean {
	return state.unlocked && !state.muted && state.arrivals > 0;
}

/** The browser storage key the ping's mute switch is kept under. */
export const MUTE_KEY = "consequence.callPing.muted";

/** Whether the ping is muted, as this browser last kept it. Unreadable or blocked storage: not muted. */
export function readMuted(
	storage: Pick<Storage, "getItem"> | undefined,
): boolean {
	try {
		return storage?.getItem(MUTE_KEY) === "1";
	} catch {
		return false;
	}
}

/** Keep the mute switch for next time, if storage allows. */
export function writeMuted(
	storage: Pick<Storage, "setItem"> | undefined,
	muted: boolean,
): void {
	try {
		storage?.setItem(MUTE_KEY, muted ? "1" : "0");
	} catch {
		// Storage blocked or full: the switch still works for this visit.
	}
}

/** Something focus can move to. */
export interface Focusable {
	readonly isConnected: boolean;
	focus(): void;
}

/**
 * Move focus to the first target still on the page: after a failed switch, the indicator's own button, else a stable
 * fallback (the play column) when the refresh removed the indicator (its last caller withdrew). Returns the target.
 */
export function focusFirstConnected(
	...targets: (Focusable | null | undefined)[]
): Focusable | null {
	const target = targets.find((t) => t?.isConnected) ?? null;
	target?.focus();
	return target;
}

/**
 * How a switch from the queue went. A failed one carries `refreshedAt`: the queue's read time once the switch's own
 * refresh had landed in the cache (data or error), which may not have rendered yet.
 */
export type SwitchOutcome =
	| { switched: true }
	| { switched: false; refreshedAt: number };

/**
 * After a failed switch, wait until the queue on screen (`renderedReadAt`, its read time as rendered) shows the
 * switch's own refresh (`refreshedAt`), then move focus to the first target still on the page. A mutation settles
 * before its refresh renders, and an unrelated earlier read is not that refresh, so focusing sooner could land on an
 * indicator the refresh is about to remove. Returns whether focus moved (the wait is over).
 */
export function focusOnceQueueShows(
	refreshedAt: number | null,
	renderedReadAt: number,
	...targets: (Focusable | null | undefined)[]
): boolean {
	if (refreshedAt === null || renderedReadAt < refreshedAt) return false;
	focusFirstConnected(...targets);
	return true;
}
