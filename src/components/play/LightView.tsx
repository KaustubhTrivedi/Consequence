// The light view: what the trainee keeps an eye on while they talk. The clock, a few key facts, who is
// waiting (see CallQueue), who can be reached and the decisions made so far. No graph.

import type {
	CharacterAvailability,
	TimelineStatus,
	WorldView,
} from "#/lib/api";
import type { RoomState } from "#/showcase/hotel";
import type { Showcase } from "#/showcase/registry";

export function Clock({
	status,
	world,
	showcase,
}: {
	status: TimelineStatus;
	world?: WorldView;
	showcase: Showcase;
}) {
	const clock = showcase.clock?.(world) ?? {
		value: String(status.sim_time),
		unit: showcase.clockUnit,
	};
	return (
		<section
			aria-label="Clock"
			className="flex flex-wrap items-baseline gap-x-6 gap-y-1"
		>
			<p>
				<span className="text-3xl font-semibold tabular-nums">
					{clock.value}
				</span>{" "}
				<span className="text-gray-600">{clock.unit}</span>
			</p>
			{showcase.clockDetail && (
				<p className="text-gray-700">{showcase.clockDetail(status, world)}</p>
			)}
		</section>
	);
}

/** Lets time pass in a Scenario whose clock moves only when the Participant lets it. */
export function AdvanceClock({
	label,
	pending,
	failed,
	onAdvance,
}: {
	label: string;
	pending: boolean;
	failed: boolean;
	onAdvance: () => void;
}) {
	return (
		<div className="flex flex-wrap items-center gap-3">
			<button
				type="button"
				onClick={onAdvance}
				disabled={pending}
				className="rounded border border-gray-900 bg-white px-4 py-2 font-semibold hover:bg-gray-100 disabled:opacity-50"
			>
				{pending ? "The clock is running…" : label}
			</button>
			{failed && (
				<p role="alert" className="text-sm text-red-700">
					The clock couldn't move. Try again.
				</p>
			)}
		</div>
	);
}

export function Facts({ facts }: { facts: [string, string][] }) {
	return (
		<dl
			aria-label="Key facts"
			className="grid grid-cols-2 gap-3 @md:grid-cols-3"
		>
			{facts.map(([label, value]) => (
				<div key={label} className="rounded border bg-white px-3 py-2">
					<dt className="wrap-anywhere text-xs text-gray-600">{label}</dt>
					<dd className="text-xl font-semibold tabular-nums">{value}</dd>
				</div>
			))}
		</dl>
	);
}

/** One line for a room: who is in it, or that it is held, free or out of service. */
function roomLine(room: RoomState): { text: string; tone: string } {
	const guests = room.guests.join(", ");
	if (room.outOfService)
		return {
			text: guests ? `out of service, ${guests} still in` : "out of service",
			tone: "text-red-700",
		};
	if (guests) return { text: guests, tone: "text-gray-700" };
	if (room.reservedFor.length > 0)
		return {
			text: `held for ${room.reservedFor.join(", ")}`,
			tone: "text-amber-700",
		};
	return { text: "free", tone: "text-green-700" };
}

export function Rooms({ rooms }: { rooms: RoomState[] | undefined }) {
	return (
		<section aria-label="Rooms">
			<h2 className="text-xs font-semibold uppercase tracking-wide text-gray-600">
				Rooms
			</h2>
			{rooms === undefined ? (
				<p className="mt-1 text-gray-500">Loading…</p>
			) : (
				<ul className="mt-1 space-y-0.5">
					{rooms.map((room) => {
						const { text, tone } = roomLine(room);
						return (
							<li key={room.id} className="wrap-anywhere">
								<span className="font-medium">{room.name}</span>{" "}
								<span className={tone}>{text}</span>
							</li>
						);
					})}
				</ul>
			)}
		</section>
	);
}

export function Reachable({
	reachable,
	calling,
	onCall,
}: {
	reachable: CharacterAvailability[];
	/** The uid being called right now. */
	calling: string | null;
	onCall: (uid: string) => void;
}) {
	return (
		<section aria-label="People you can reach">
			<h2 className="text-xs font-semibold uppercase tracking-wide text-gray-600">
				People you can call
			</h2>
			<ul className="mt-1 flex flex-wrap gap-2">
				{reachable.map((c) => (
					<li key={c.uid}>
						<button
							type="button"
							disabled={!c.available || calling !== null}
							onClick={() => onCall(c.uid)}
							className="rounded border bg-white px-3 py-1.5 hover:bg-gray-100 disabled:bg-gray-50 disabled:text-gray-400"
						>
							{calling === c.uid ? `Calling ${c.name}…` : c.name}
						</button>
					</li>
				))}
			</ul>
		</section>
	);
}

export function Decisions({ sentences }: { sentences: string[] }) {
	return (
		<section aria-label="Decisions">
			<h2 className="text-xs font-semibold uppercase tracking-wide text-gray-600">
				Decisions so far
			</h2>
			{sentences.length === 0 ? (
				<p className="mt-1 text-gray-500">None yet.</p>
			) : (
				<ol className="mt-1 list-decimal space-y-1 pl-5">
					{sentences.map((s, i) => (
						// biome-ignore lint/suspicious/noArrayIndexKey: append-only list, one entry per Turn
						<li key={i} className="wrap-anywhere">
							{s}
						</li>
					))}
				</ol>
			)}
		</section>
	);
}
