// How the PulseMetrics showcase presents the engine's world view: the beat clock, the few facts an Incident
// Commander watches, and the graph's bands. Incident knowledge lives here and in the PulseMetrics Scenario only.

import type { BandSpec } from "#/components/graph/layout";
import type { WorldEdge, WorldNode } from "#/components/graph/WorldGraph";
import type { ActionRecord, EntityView, WorldView } from "#/lib/api";

export const SCENARIO = "pulsemetrics";
export const INCIDENT = "inc_pulse_01";

/** The fixed beat clock, as minutes after 2:14 PM (T+0). Recovery follows the last beat. */
export const BEATS = [0, 3, 5, 6, 10, 15, 16, 17, 18, 19, 22] as const;

/** Bands top to bottom: who is outside, the cast, the incident, what was promised or posted, and the fallout. */
export const PULSE_BANDS: BandSpec[] = [
	{ band: "Party", row: 0 },
	{ band: "Person", row: 1 },
	{ band: "Incident", row: 2 },
	{ band: "Promise", row: 3 },
	{ band: "Signal", row: 4 },
	{ band: "Action", row: 5 },
	{ band: "Conversation", row: 6 },
];

/** Judge mode: the world above, then the causal path below it, as in the Hotel showcase. */
export const PULSE_JUDGE_BANDS: BandSpec[] = [
	...PULSE_BANDS.filter((b) => b.row <= 4),
	{ band: "Event", row: 5.5 },
	{ band: "Event 2", row: 7 },
	{ band: "Action", row: 8.4 },
	{ band: "Conversation", row: 9.4 },
];

const BAND_OF: Record<string, string> = {
	Party: "Party",
	Person: "Person",
	Incident: "Incident",
	Shard: "Incident",
	Draft: "Promise",
	Promise: "Promise",
	Artifact: "Promise",
	Signal: "Signal",
	Scar: "Signal",
};

const COLORS = {
	scar: "#dc2626",
	bluff: "#f59e0b",
	signal: "#7c3aed",
	artifact: "#0ea5e9",
	promise: "#0d9488",
	retired: "#94a3b8",
};

/** Judge mode colours each kind of node, so a lit node can be told from its neighbours without reading it. */
const KIND_FILLS: Record<string, string> = {
	Person: "#84cc16",
	Party: "#64748b",
	Incident: "#1e293b",
	Shard: "#334155",
	Draft: "#a16207",
	Promise: COLORS.promise,
	Artifact: COLORS.artifact,
	Signal: COLORS.signal,
	Scar: COLORS.scar,
};

function fillOf(entity: EntityView, byKind: boolean): string | undefined {
	if (entity.props.is_bluff === true) return COLORS.bluff;
	if (entity.label === "Scar") return COLORS.scar;
	if (entity.label === "Signal") return COLORS.signal;
	const retired =
		entity.props.active === false || entity.props.status === "withdrawn";
	if (retired) return COLORS.retired;
	return byKind ? KIND_FILLS[entity.label] : undefined;
}

export function toGraph(
	world: WorldView,
	{ byKind = false }: { byKind?: boolean; hotel?: boolean } = {},
): { nodes: WorldNode[]; edges: WorldEdge[] } {
	return {
		nodes: world.entities.map((e) => ({
			id: e.id,
			band: BAND_OF[e.label] ?? e.label,
			label: typeof e.props.name === "string" ? e.props.name : e.id,
			kind: e.label,
			fill: fillOf(e, byKind),
		})),
		edges: world.relationships.map((r) => ({
			id: r.id,
			source: r.source,
			target: r.target,
			label: r.type,
		})),
	};
}

export const PULSE_LEGEND = [
	{ label: "Scar on the record", color: COLORS.scar },
	{ label: "Security bluff", color: COLORS.bluff },
	{ label: "Fallout signal", color: COLORS.signal },
	{ label: "Superseded or withdrawn", color: COLORS.retired },
] as const;

export const JUDGE_COPY = {
	location: "PulseMetrics",
	scenarioFallback: "PulseMetrics: Tuesday, 2:14 PM",
	title: "PulseMetrics · judge mode",
	intro:
		"The incident on the left, the graph that runs it on the right. Every promise, public post and piece of fallout is a node; each decision lights up the path it caused, and each scar links to what caused it.",
	start: "Take command",
	scenarioPane: "The war room",
	graphPane: "The incident graph",
	empty:
		"No decision yet. When one is made on the left, its consequences light up here.",
	loadingWorld: "Loading the incident graph…",
	legendNote:
		"Lit (green) nodes name their kind. With their edges they show the current call and the selected decision's causal path; everything else is dimmed.",
	staleWorld: "Original relationships removed from the live world:",
	callWith: "agreed in a call with",
};

export const PLAY_COPY = {
	title: "PulseMetrics: Tuesday, 2:14 PM",
	intro:
		"An automated migration has locked PulseMetrics' primary ingestion cluster. You're the Incident Commander: you don't write the fix, you hold the perimeter around Priya while Sales, PR, your biggest customer and the CEO close in. Talk to them in your own words. Time moves only when you let it.",
	start: "Take command",
	clockUnit: "Tuesday afternoon",
	factLabels: {
		rollback: "Rollback",
		sarah: "Sarah's demo",
		publicPost: "Public post",
	},
} as const;

/** "2:39 PM" for 25 minutes after 2:14 PM. */
export function clockAt(minute: number): string {
	const total = 14 * 60 + 14 + minute;
	const hour = Math.floor(total / 60) % 24;
	const mins = total % 60;
	const hour12 = hour % 12 || 12;
	return `${hour12}:${String(mins).padStart(2, "0")} ${hour >= 12 ? "PM" : "AM"}`;
}

function incident(world?: WorldView): EntityView | undefined {
	return world?.entities.find((e) => e.id === INCIDENT);
}

function num(value: unknown): number | undefined {
	return typeof value === "number" ? value : undefined;
}

/** The beat clock read off the Incident node: the minute it stands at, or undefined before the world loads. */
export function nowMinute(world?: WorldView): number | undefined {
	return num(incident(world)?.props.now_min);
}

/** The light view's clock: the Incident's clock time, never the engine's (it keeps no clock for this Scenario). */
export function pulseClock(world?: WorldView): { value: string; unit: string } {
	const props = incident(world)?.props;
	const value = typeof props?.clock === "string" ? props.clock : "–";
	return { value, unit: PLAY_COPY.clockUnit };
}

/** The next beat's clock time, or null once the last beat has been reached. */
export function nextBeat(world?: WorldView): number | null {
	const now = nowMinute(world);
	if (now === undefined) return null;
	return BEATS.find((minute) => minute > now) ?? null;
}

/** What the clock control says: run to the next beat, or let Wave 3 end and jump to recovery. */
export function advanceLabel(world?: WorldView): string {
	if (incident(world)?.props.resolved === true) return "Recovered";
	const next = nextBeat(world);
	return next === null
		? "Let Elena go: jump to recovery"
		: `Let the clock run to ${clockAt(next)}`;
}

/** What the clock detail line says: where the rollback bar stands. */
export function pulseDetail(world?: WorldView): string {
	const props = incident(world)?.props;
	if (!props) return "";
	if (props.resolved === true) return "Ingestion recovered";
	return `Rollback ${String(props.rollback_status ?? "")}`.trim();
}

const DEMO_STATES: Record<string, string> = {
	PENDING: "Live",
	LIVE_BUFFER: "Ran live",
	LIVE_RAZOR_EDGE: "Ran live at 2:44",
	FALLBACK_USED: "Screenshots",
	DROPPED_PADDED: "Dropped",
	DROPPED_HONEST: "Dropped",
	LOST: "Killed",
};

/** The three facts the IC can actually see: the rollback bar, Sarah's demo slot, and what is posted publicly. */
export function keyFacts(world?: WorldView): [string, string][] {
	const labels = PLAY_COPY.factLabels;
	const props = incident(world)?.props;
	if (!world || !props) return Object.values(labels).map((l) => [l, "–"]);
	const sarah = world.entities.find((e) => e.id === "sarah")?.props;
	const status = String(sarah?.demo_status ?? "PENDING");
	const slot = num(sarah?.demo_slot_min);
	const demo =
		status === "PENDING" && slot !== undefined
			? `${DEMO_STATES.PENDING} at ${clockAt(slot)}`
			: (DEMO_STATES[status] ?? status);
	const post = world.entities.find(
		(e) => e.label === "Artifact" && e.props.active === true,
	);
	const posted = post
		? typeof post.props.clock === "string"
			? `ETA ${post.props.clock}`
			: "Live, no ETA"
		: "Nothing yet";
	return [
		[labels.rollback, `${num(props.progress_pct) ?? 0}%`],
		[labels.sarah, demo],
		[labels.publicPost, posted],
	];
}

const ACTIONS: Record<
	string,
	(params: ActionRecord["params"]) => string | undefined
> = {
	advance_clock: () => "let the clock run",
	tell_sarah: (p) =>
		p.eta_clock
			? `told Sarah ${String(p.eta_clock)}`
			: p.eta_in_minutes !== undefined && p.eta_in_minutes !== null
				? `told Sarah ${String(p.eta_in_minutes)} minutes`
				: "answered Sarah",
	answer_devon: (p) =>
		p.decision === "approve_draft"
			? "posted Devon's draft"
			: p.decision === "hold"
				? "held the public post"
				: `public post: ${String(p.decision).replaceAll("_", " ")}`,
	answer_marcus: (p) =>
		p.stance && p.stance !== "none"
			? `Marcus: ${String(p.stance).replaceAll("_", " ")}`
			: "answered Marcus",
	page_priya: () => "pulled Priya off the terminal",
	inspect_shard_logs: () => "checked the shard logs",
	brief_elena: () => "texted Elena",
	answer_elena: () => "answered Elena",
};

/** A recorded Action in the IC's words, for the decisions list and the graph's Action nodes. */
export function describeAction(
	action: Pick<ActionRecord, "type" | "params">,
	_world?: WorldView,
): string {
	return (
		ACTIONS[action.type]?.(action.params) ?? action.type.replaceAll("_", " ")
	);
}
