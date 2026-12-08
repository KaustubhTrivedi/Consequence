// The call queue on the play screen: a small floating indicator of who is calling and how many wait, which opens
// into the queue so the trainee can jump to any caller (the open call goes on hold) and back. A new caller is
// announced once, politely, and pinged once audio is unlocked, unless the ping is muted.

import { PhoneIncoming, Volume2, VolumeX } from "lucide-react";
import { type RefObject, useEffect, useId, useRef, useState } from "react";
import type { Conversation } from "#/lib/api";
import { CallPing } from "#/lib/callPing";
import {
	arrivalAnnouncement,
	CallArrivals,
	focusOnceQueueShows,
	type QueueEntry,
	queueSummary,
	readMuted,
	type SwitchOutcome,
	shouldPing,
	waitedText,
	writeMuted,
} from "#/lib/callQueue";

// One ping for the page, unlocked by a click or key press anywhere (browsers block sound before one). Every gesture
// asks again, cheaply, so a context the browser suspended later (a backgrounded tab) resumes on the next one.
const ping = typeof window === "undefined" ? null : new CallPing();
if (ping) {
	const unlock = () => void ping.unlock();
	window.addEventListener("pointerdown", unlock, true);
	window.addEventListener("keydown", unlock, true);
}

function localStore(): Storage | undefined {
	try {
		return window.localStorage;
	} catch {
		return undefined;
	}
}

/**
 * New callers, heard once: returns the latest announcement (changed only when someone new rings, so polls and
 * re-renders never repeat it), a counter that changes with it (to replay the indicator's ring), and the ping's mute
 * switch, kept in this browser.
 */
export function useCallAlerts(
	current: Conversation | null | undefined,
	entries: QueueEntry[],
	nameOf: (uid: string) => string,
) {
	const arrivals = useRef(new CallArrivals());
	const [announcement, setAnnouncement] = useState("");
	const [rings, setRings] = useState(0);
	const [muted, setMuted] = useState(false);
	const mutedNow = useRef(false);
	useEffect(() => {
		const kept = readMuted(localStore());
		mutedNow.current = kept;
		setMuted(kept);
	}, []);

	// Every ringing call, the one on the stage included: a call is new the first time it is seen ringing.
	const ringing = [
		...(current?.status === "ringing"
			? [{ id: current.id, name: nameOf(current.character) }]
			: []),
		...entries
			.filter((e) => e.status === "ringing")
			.map((e) => ({ id: e.conversation_id, name: e.name })),
	];
	const ringingKey = ringing.map((c) => c.id).join(",");
	const waiting = entries.length;
	// biome-ignore lint/correctness/useExhaustiveDependencies: only a change in who rings can bring someone new.
	useEffect(() => {
		const fresh = arrivals.current.arrive(ringing);
		const text = arrivalAnnouncement(fresh, waiting);
		if (text === null) return;
		// The same words for a later caller (a callback) still change the region's text, so it is heard again.
		setAnnouncement((prev) => (prev === text ? `${text} ` : text));
		setRings((n) => n + 1);
		if (
			ping &&
			shouldPing({
				unlocked: ping.unlocked,
				muted: mutedNow.current,
				arrivals: fresh.length,
			})
		)
			ping.play();
	}, [ringingKey]);

	function toggleMute() {
		const next = !mutedNow.current;
		mutedNow.current = next;
		setMuted(next);
		writeMuted(localStore(), next);
	}
	return { announcement, rings, muted, toggleMute };
}

/** The one polite live region for new callers. Always mounted, so a change of text is heard. */
export function CallAnnouncer({ text }: { text: string }) {
	return (
		<output aria-live="polite" className="sr-only">
			{text}
		</output>
	);
}

export function CallQueueIndicator({
	focusFallback,
	queueReadAt,
	entries,
	minutesPerTurn,
	onLine,
	onLineWith,
	rings,
	muted,
	onToggleMute,
	onSwitch,
	onDecline,
	onHangUp,
	busyId,
	error,
}: {
	/** Where focus goes after a failed switch if the indicator has gone (its last caller withdrew). */
	focusFallback?: RefObject<HTMLElement | null>;
	/** When the queue was last read (data or error): focus after a failed switch waits for the next read. */
	queueReadAt: number;
	entries: QueueEntry[];
	minutesPerTurn: number;
	/** Whether the trainee is on a call, and with whom: switching puts that call on hold. */
	onLine: boolean;
	onLineWith: string | null;
	rings: number;
	muted: boolean;
	onToggleMute: () => void;
	/** Switch to a waiting call; a failed switch says when its own queue refresh landed. */
	onSwitch: (entry: QueueEntry) => Promise<SwitchOutcome>;
	onDecline: (entry: QueueEntry) => void;
	onHangUp: (entry: QueueEntry) => void;
	/** The call a switch, decline or hang-up is under way for. */
	busyId: string | null;
	error: string | null;
}) {
	const [open, setOpen] = useState(false);
	const panel = useId();
	const toggle = useRef<HTMLButtonElement>(null);
	const summary = queueSummary(entries);
	// After a failed switch: when its own queue refresh landed. Focus moves once the queue on screen shows it.
	const [refocusAt, setRefocusAt] = useState<number | null>(null);
	useEffect(() => {
		if (
			focusOnceQueueShows(
				refocusAt,
				queueReadAt,
				toggle.current,
				focusFallback?.current,
			)
		)
			setRefocusAt(null);
	}, [refocusAt, queueReadAt, focusFallback]);
	// biome-ignore lint/correctness/useExhaustiveDependencies: close the list once nobody is left in it.
	useEffect(() => {
		if (!summary) setOpen(false);
	}, [summary === null]);
	// Escape closes the open list and returns focus to the indicator.
	useEffect(() => {
		if (!open) return;
		function onKey(event: KeyboardEvent) {
			if (event.key !== "Escape") return;
			setOpen(false);
			toggle.current?.focus();
		}
		window.addEventListener("keydown", onKey);
		return () => window.removeEventListener("keydown", onKey);
	}, [open]);
	if (!summary) return null;

	return (
		<div className="fixed bottom-4 left-4 z-40 flex max-w-[calc(100vw-2rem)] flex-col-reverse items-start gap-2">
			<button
				ref={toggle}
				type="button"
				aria-expanded={open}
				aria-controls={panel}
				aria-label={summary.label}
				onClick={() => setOpen((o) => !o)}
				className="flex items-center gap-2 rounded-full border-2 border-gray-900 bg-white py-2 pr-3 pl-2 shadow-lg hover:bg-gray-50"
			>
				<span
					// Replays the short ring each time a new caller arrives; still under reduced motion.
					key={rings}
					className={`flex h-8 w-8 items-center justify-center rounded-full ${summary.calling ? "call-ring bg-gray-900 text-white" : "bg-amber-100 text-amber-900"}`}
					aria-hidden="true"
				>
					<PhoneIncoming size={16} />
				</span>
				<span
					className="wrap-anywhere text-left text-sm font-medium"
					aria-hidden="true"
				>
					{summary.calling ? summary.who : `${summary.who} (on hold)`}
				</span>
				<span
					className="rounded-full bg-gray-900 px-2 py-0.5 text-xs font-semibold tabular-nums text-white"
					aria-hidden="true"
				>
					{summary.count}
				</span>
			</button>
			{open && (
				<section
					id={panel}
					aria-label="Calls waiting"
					className="w-80 max-w-full rounded border bg-white p-3 shadow-xl"
				>
					<div className="flex items-center gap-2">
						<h2 className="text-xs font-semibold uppercase tracking-wide text-gray-600">
							Calls waiting
						</h2>
						<button
							type="button"
							aria-pressed={muted}
							onClick={onToggleMute}
							className="ml-auto flex items-center gap-1 rounded border px-2 py-0.5 text-xs hover:bg-gray-100"
						>
							{muted ? (
								<VolumeX size={14} aria-hidden="true" />
							) : (
								<Volume2 size={14} aria-hidden="true" />
							)}
							{muted ? "Ping muted" : "Mute ping"}
						</button>
					</div>
					<QueueList
						entries={entries}
						minutesPerTurn={minutesPerTurn}
						onLine={onLine}
						onLineWith={onLineWith}
						onSwitch={async (entry) => {
							// The list stays open until the switch lands: on failure focus returns to the indicator
							// (or the play column if the switch's refresh removed it) once that refresh has
							// rendered, and the error shows in the list.
							const outcome = await onSwitch(entry);
							if (outcome.switched) setOpen(false);
							else setRefocusAt(outcome.refreshedAt);
						}}
						onDecline={onDecline}
						onHangUp={onHangUp}
						busyId={busyId}
					/>
					{error && <p className="mt-2 text-sm text-red-700">{error}</p>}
				</section>
			)}
		</div>
	);
}

/** The queue as a list with its actions: shared by the floating indicator and the light view's "Waiting" list. */
export function QueueList({
	entries,
	minutesPerTurn,
	onLine,
	onLineWith,
	onSwitch,
	onDecline,
	onHangUp,
	busyId,
}: {
	entries: QueueEntry[];
	minutesPerTurn: number;
	onLine: boolean;
	onLineWith: string | null;
	/** Resolves false if the switch failed. */
	onSwitch: (entry: QueueEntry) => unknown;
	onDecline: (entry: QueueEntry) => void;
	onHangUp: (entry: QueueEntry) => void;
	busyId: string | null;
}) {
	const holding = onLine && onLineWith ? ` and put ${onLineWith} on hold` : "";
	return (
		<ul className="mt-2 space-y-3">
			{entries.map((entry) => {
				const busy = busyId !== null;
				const held = entry.status === "held";
				return (
					<li key={entry.conversation_id} className="wrap-anywhere">
						<p>
							<span className="font-medium">{entry.name}</span>{" "}
							<span
								className={
									entry.impatience > 2 ? "text-red-700" : "text-gray-600"
								}
							>
								({waitedText(entry, minutesPerTurn)})
							</span>
						</p>
						{entry.opening_reason && (
							<p className="text-sm text-gray-600">{entry.opening_reason}</p>
						)}
						<div className="mt-1 flex flex-wrap gap-2">
							<button
								type="button"
								disabled={busy}
								onClick={() => onSwitch(entry)}
								aria-label={`${held ? "Resume" : "Answer"} ${entry.name}${holding}`}
								className="rounded bg-gray-900 px-3 py-1 text-sm text-white hover:bg-gray-700 disabled:opacity-50"
							>
								{busyId === entry.conversation_id
									? "Connecting…"
									: held
										? "Resume"
										: "Answer"}
							</button>
							<button
								type="button"
								disabled={busy}
								onClick={() => (held ? onHangUp(entry) : onDecline(entry))}
								aria-label={`${held ? "Hang up on" : "Decline"} ${entry.name}`}
								className="rounded border px-3 py-1 text-sm hover:bg-gray-100 disabled:opacity-50"
							>
								{held ? "Hang up" : "Decline"}
							</button>
						</div>
					</li>
				);
			})}
		</ul>
	);
}
