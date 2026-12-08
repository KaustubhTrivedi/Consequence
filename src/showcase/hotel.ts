// How the Hotel Crisis showcase presents the engine's world view as a graph.
// Hotel knowledge lives here and in the Hotel Scenario, never in the engine.

import type { BandSpec } from "#/components/graph/layout";
import type { WorldEdge, WorldNode } from "#/components/graph/WorldGraph";
import type { PendingOffer } from "#/components/judge/position";
import {
	type ActionRecord,
	type AppliedChange,
	type CascadeEvent,
	type ChanceOutcome,
	type Conversation,
	type EntityView,
	PARTICIPANT,
	type PropValue,
	type TimelineStatus,
	type TurnRecord,
	type WorldView,
} from "#/lib/api";

export const HOTEL_BANDS: BandSpec[] = [
	{ band: "Policy", row: 0 },
	{ band: "Hotel", row: 1 },
	{ band: "Staff", row: 2 },
	{ band: "floor-5", row: 3 },
	{ band: "floor-3", row: 4 },
	{ band: "floor-2", row: 5 },
	{ band: "Guest", row: 6 },
	{ band: "Reservation", row: 7 },
	// A Character's Action, drawn only while its Cascade or causal chain is highlighted.
	{ band: "Action", row: 8 },
	// The Conversation an Action was agreed in, drawn with the Action in judge mode.
	{ band: "Conversation", row: 9 },
];

/**
 * The bands judge mode draws: the hotel as above, then the causal path below it. Events sit between the
 * world they changed and the Action that caused them, and the Conversation the Action was agreed in
 * hangs under the Action.
 */
export const JUDGE_BANDS: BandSpec[] = [
	...HOTEL_BANDS.filter((b) => b.row <= 7),
	// Fractional rows: the causal path gets more room than the packed rows of the hotel above it.
	// Events alternate between two rows so neighbouring labels don't run into each other.
	{ band: "Event", row: 8.5 },
	{ band: "Event 2", row: 10 },
	{ band: "Action", row: 11.4 },
	{ band: "Conversation", row: 12.4 },
];

const COLORS = {
	flooded: "#3b82f6",
	vip: "#f59e0b",
	characterAction: "#ec4899",
	participantAction: "#8b5cf6",
	conversation: "#64748b",
	event: "#0d9488",
	proposal: "#6366f1",
};

/** Judge mode colours each kind of entity, so a lit node can be told from its neighbours without reading it. */
const KIND_FILLS: Record<string, string> = {
	Guest: "#f97316",
	Room: "#0ea5e9",
	Staff: "#84cc16",
	Reservation: "#a16207",
	Policy: "#be123c",
	Hotel: "#1e293b",
};

function bandOf(entity: EntityView): string {
	if (entity.label === "Room") return `floor-${entity.props.floor}`;
	return entity.label;
}

function fillOf(entity: EntityView): string | undefined {
	if (entity.props.flooded === true) return COLORS.flooded;
	if (entity.props.vip === true) return COLORS.vip;
	return undefined;
}

export function toGraph(
	world: WorldView,
	{ byKind = false }: { byKind?: boolean } = {},
): {
	nodes: WorldNode[];
	edges: WorldEdge[];
} {
	return {
		nodes: world.entities.map((e) => ({
			id: e.id,
			band: bandOf(e),
			label: typeof e.props.name === "string" ? e.props.name : e.id,
			kind: e.label,
			fill: fillOf(e) ?? (byKind ? KIND_FILLS[e.label] : undefined),
		})),
		edges: world.relationships.map((r) => ({
			id: r.id,
			source: r.source,
			target: r.target,
			label: r.type,
		})),
	};
}

/**
 * The Action node and PERFORMED_BY edge to draw for a Character's Action, mirroring the graph's
 * `(:Action)-[:PERFORMED_BY]->(character)`. The world view holds only entities, so this is added
 * while the Action's Cascade or causal chain is shown. Null for the Participant's Actions, which
 * have no PERFORMED_BY, or when the Character's entity is not in this graph.
 */
export function performedBy(
	action: Pick<ActionRecord, "id" | "type" | "params" | "actor"> | null,
	world: WorldView,
): { node: WorldNode; edge: WorldEdge } | null {
	if (!action || action.actor === PARTICIPANT) return null;
	if (!world.entities.some((e) => e.id === action.actor)) return null;
	return {
		node: {
			id: action.id,
			band: "Action",
			label: describeAction(action, world),
			kind: "Decision",
			fill: COLORS.characterAction,
		},
		edge: {
			id: `${action.id}:PERFORMED_BY`,
			source: action.id,
			target: action.actor,
			label: "PERFORMED_BY",
		},
	};
}

/**
 * The decision as the graph holds it, for judge mode: the `:Action` node, its PERFORMED_BY edge to the
 * Character when a Character performed it, and the Conversation it was agreed in
 * (`(:Action)-[:AGREED_IN]->(:Conversation)-[:WITH]->(character)`). An Action made outside a call
 * has no Conversation, so it draws as a lone Action node.
 */
export function decisionOverlay(
	action: Pick<ActionRecord, "id" | "type" | "params" | "actor"> &
		Partial<Pick<ActionRecord, "conversation_id">>,
	conversation: { id: string; character: string } | null,
	world: WorldView,
): { nodes: WorldNode[]; edges: WorldEdge[] } {
	const byCharacter = performedBy(action, world);
	const node: WorldNode = byCharacter?.node ?? {
		id: action.id,
		band: "Action",
		label: describeAction(action, world),
		kind: "Decision",
		fill: COLORS.participantAction,
	};
	const nodes = [node];
	const edges: WorldEdge[] = byCharacter ? [byCharacter.edge] : [];
	if (conversation && conversation.id === action.conversation_id) {
		nodes.push({
			id: conversation.id,
			band: "Conversation",
			label: `Call with ${entityName(conversation.character, world) ?? "a Character"}`,
			kind: "Call",
			fill: COLORS.conversation,
		});
		edges.push({
			id: `${action.id}:AGREED_IN`,
			source: action.id,
			target: conversation.id,
			label: "AGREED_IN",
		});
		if (world.entities.some((e) => e.id === conversation.character))
			edges.push({
				id: `${conversation.id}:WITH`,
				source: conversation.id,
				target: conversation.character,
				label: "WITH",
			});
	}
	return { nodes, edges };
}

/** How far from the Character judge mode follows its links to show what a call involves. */
const EXCHANGE_HOPS = 2;

/**
 * What a Character's calls are about beyond its own links, by its entity uid. The maintenance technician
 * calls about the burst pipe, and is linked only to the Hotel, so the flooded rooms are named here.
 */
const CALL_SUBJECTS: Record<string, (world: WorldView) => string[]> = {
	"staff-maintenance": (world) =>
		world.entities
			.filter((e) => e.label === "Room" && e.props.flooded === true)
			.map((e) => e.id),
};

/**
 * The exchange going on now, as judge mode lights it: the Character on the line (or ringing), the
 * Conversation node with its WITH edge, the guests, rooms and reservations the Character is linked to (its
 * outgoing links, two hops out, so a guest's room and a party lead's reserved room count; the Hotel, which
 * everyone links to, isn't followed further), what the Character calls about (the technician: the flooded
 * rooms), and an open Proposal with the entities it names. A Proposal
 * isn't in the graph until it is agreed, so it is drawn with lower-case links that aren't relationship types.
 * Nothing when no call is ringing or open.
 */
export function exchangeFocus(
	call: Pick<Conversation, "id" | "character" | "status"> | null | undefined,
	offer: PendingOffer | null,
	world: WorldView,
): { nodes: WorldNode[]; edges: WorldEdge[]; highlight: string[] } {
	const empty = { nodes: [], edges: [], highlight: [] };
	if (!call || call.status === "closed") return empty;
	const byId = new Map(world.entities.map((e) => [e.id, e]));
	const involved = new Set<string>();
	if (byId.has(call.character)) {
		involved.add(call.character);
		let frontier = [call.character];
		for (let hop = 0; hop < EXCHANGE_HOPS && frontier.length > 0; hop += 1) {
			const next: string[] = [];
			for (const r of world.relationships) {
				if (!frontier.includes(r.source) || involved.has(r.target)) continue;
				involved.add(r.target);
				if (byId.get(r.target)?.label !== "Hotel") next.push(r.target);
			}
			frontier = next;
		}
		for (const id of CALL_SUBJECTS[call.character]?.(world) ?? [])
			involved.add(id);
	}
	const nodes: WorldNode[] = [
		{
			id: call.id,
			band: "Conversation",
			label: `Call with ${entityName(call.character, world) ?? "a Character"}`,
			kind: "Call",
			fill: COLORS.conversation,
		},
	];
	const edges: WorldEdge[] = byId.has(call.character)
		? [
				{
					id: `${call.id}:WITH`,
					source: call.id,
					target: call.character,
					label: "WITH",
				},
			]
		: [];
	if (offer && call.status === "open" && offer.conversationId === call.id) {
		const id = `proposal:${call.id}`;
		nodes.push({
			id,
			band: "Action",
			label: `Proposal · ${describeAction(offer, world)}`,
			kind: "Proposal",
			fill: COLORS.proposal,
		});
		edges.push({
			id: `${id}:offered-in`,
			source: id,
			target: call.id,
			label: "offered in",
		});
		for (const [key, value] of Object.entries(offer.params)) {
			if (typeof value !== "string" || !byId.has(value)) continue;
			involved.add(value);
			edges.push({
				id: `${id}:${key}`,
				source: id,
				target: value,
				label: key.replaceAll("_", " "),
			});
		}
	}
	const links = world.relationships
		.filter((r) => involved.has(r.source) && involved.has(r.target))
		.map((r) => r.id);
	return {
		nodes,
		edges,
		highlight: [
			...involved,
			...links,
			...nodes.map((n) => n.id),
			...edges.map((e) => e.id),
		],
	};
}

/** The exchange in one line over the graph: who is on the line, and any Proposal still open. */
export function exchangeLine(
	call: Pick<Conversation, "id" | "character" | "status"> | null | undefined,
	offer: PendingOffer | null,
	world: WorldView,
): string {
	if (!call || call.status === "closed") return "No call on the line.";
	const name = entityName(call.character, world) ?? call.character;
	if (call.status === "ringing") return `${name} is calling.`;
	const open =
		offer?.conversationId === call.id
			? ` Open proposal: ${describeAction(offer, world)}.`
			: "";
	return `On a call with ${name}.${open}`;
}

/** Longest Event label drawn on the canvas; the caption beside it carries the full summary. */
const EVENT_LABEL_MAX = 30;

function shortSummary(summary: string): string {
	return summary.length > EVENT_LABEL_MAX
		? `${summary.slice(0, EVENT_LABEL_MAX - 1).trimEnd()}…`
		: summary;
}

/** Entity ids an Event's changes affected (both ends of a link), in order of first appearance. */
export function affectedEntities(event: CascadeEvent): string[] {
	const ids: string[] = [];
	for (const c of event.changes) {
		const ends = [
			c.entity,
			c.kind === "link" ? c.after : c.kind === "unlink" ? c.before : undefined,
		];
		for (const id of ends)
			if (typeof id === "string" && !ids.includes(id)) ids.push(id);
	}
	return ids;
}

/**
 * The causal path of one Turn as the graph holds it: the decision (with its Character and call, see
 * decisionOverlay), then each Event of its Cascade as `(:Event)-[:CAUSED_BY]->(its cause)` and
 * `(:Event)-[:AFFECTED]->(each entity it changed)`. Drawn for the selected Turn only. Events are labelled by
 * their summary, shortened. An origin from a prior Turn appears alongside the Event that depends on it.
 */
export function causalOverlay(
	turn: Pick<TurnRecord, "action" | "cascade">,
	conversation: { id: string; character: string } | null,
	world: WorldView,
): { nodes: WorldNode[]; edges: WorldEdge[] } {
	const { nodes, edges } = decisionOverlay(turn.action, conversation, world);
	const known = new Set(world.entities.map((e) => e.id));
	const eventIds = new Set(turn.cascade.map((e) => e.id));
	for (const [i, event] of turn.cascade.entries()) {
		nodes.push({
			id: event.id,
			band: i % 2 === 0 ? "Event" : "Event 2",
			label: shortSummary(event.summary),
			kind: "Event",
			fill: COLORS.event,
		});
		// A cause is the decision itself or an earlier Event of this Turn.
		if (event.cause === turn.action.id || eventIds.has(event.cause))
			edges.push({
				id: `${event.id}:CAUSED_BY`,
				source: event.id,
				target: event.cause,
				label: "CAUSED_BY",
			});
		if (event.origin) {
			const { id, summary } = event.origin;
			if (!eventIds.has(id) && !nodes.some((node) => node.id === id)) {
				nodes.push({
					id,
					band: "Event",
					label: shortSummary(summary),
					kind: "Earlier event",
					fill: COLORS.event,
				});
			}
			edges.push({
				id: `${event.id}:ORIGINATED_IN`,
				source: event.id,
				target: id,
				label: "ORIGINATED_IN",
			});
		}
		for (const uid of affectedEntities(event))
			if (known.has(uid))
				edges.push({
					id: `${event.id}:AFFECTED:${uid}`,
					source: event.id,
					target: uid,
					label: "AFFECTED",
				});
	}
	return { nodes, edges };
}

/** Link changes whose original relationships are absent from the live world. */
export function goneLinks(turn: TurnRecord, world: WorldView): AppliedChange[] {
	const lit = new Set(turn.highlight);
	const now = new Set(
		world.relationships
			.filter((r) => lit.has(r.id))
			.map((r) => relationshipKey(r.type, r.source, r.target)),
	);
	return turn.cascade
		.flatMap((e) => e.changes)
		.filter(
			(c) =>
				c.kind === "link" &&
				!now.has(relationshipKey(c.property, c.entity, c.after)),
		);
}

function relationshipKey(
	type: string,
	source: string,
	target: PropValue | undefined,
) {
	return JSON.stringify([type, source, target]);
}

/** Each stage adds its nodes and edges to the visible causal path. */
export function judgeStages(
	turn: TurnRecord,
	overlay: ReturnType<typeof causalOverlay>,
	world: WorldView,
) {
	const labels = [
		"Decision",
		"Direct effects",
		"Knock-on effects",
		"Further knock-on effects",
	];
	const stages = labels.map((label) => ({
		label,
		events: [] as CascadeEvent[],
		highlight: [] as string[],
	}));
	const stageByEvent = new Map<string, (typeof stages)[number]>();
	const linkEvents = new Map<string, string>();
	for (const event of turn.cascade) {
		// Keep the first knock-on depth separate and group the rest to cap playback time.
		const stage =
			stages[Math.min(causalDepth(event, turn.cascade) + 1, stages.length - 1)];
		stage.events.push(event);
		stageByEvent.set(event.id, stage);
		for (const change of event.changes) {
			if (change.kind === "link") {
				linkEvents.set(
					relationshipKey(change.property, change.entity, change.after),
					event.id,
				);
			}
		}
	}
	const decision = stages[0];
	const targets = new Set(Object.values(turn.action.params));
	for (const entity of world.entities) {
		if (targets.has(entity.id)) decision.highlight.push(entity.id);
	}
	const originIds = new Set(
		overlay.edges
			.filter((edge) => edge.label === "ORIGINATED_IN")
			.map((edge) => edge.target),
	);
	for (const node of overlay.nodes) {
		if (originIds.has(node.id) && !stageByEvent.has(node.id)) continue;
		(stageByEvent.get(node.id) ?? decision).highlight.push(node.id);
	}
	for (const edge of overlay.edges) {
		(stageByEvent.get(edge.source) ?? decision).highlight.push(
			edge.id,
			edge.source,
			edge.target,
		);
	}
	const lit = new Set(turn.highlight);
	for (const edge of world.relationships) {
		if (!lit.has(edge.id)) continue;
		// History resolves surviving relationships to this Timeline's own ids, including Branch copies.
		const event = linkEvents.get(
			relationshipKey(edge.type, edge.source, edge.target),
		);
		if (event) stageByEvent.get(event)?.highlight.push(edge.id);
	}
	return stages.filter(
		(stage) => stage === decision || stage.events.length > 0,
	);
}

/** How deep an Event sits in its Turn's causal chain: 0 when the decision itself caused it. */
export function causalDepth(
	event: CascadeEvent,
	cascade: CascadeEvent[],
): number {
	const byId = new Map(cascade.map((e) => [e.id, e]));
	let depth = 0;
	for (
		let cause = byId.get(event.cause);
		cause && depth < cascade.length;
		cause = byId.get(cause.cause)
	)
		depth += 1;
	return depth;
}

/**
 * The first effect worth saying out loud: the first Event that isn't the clock moving on, or the first
 * Event when that is all there is.
 */
export function firstMaterialEffect(
	cascade: CascadeEvent[],
): CascadeEvent | undefined {
	return cascade.find((e) => e.type !== "clock_advanced") ?? cascade[0];
}

/** "You" for the Participant, otherwise the Character's entity name. */
export function actorName(actor: string, world: WorldView): string {
	if (actor === PARTICIPANT) return "You";
	return entityName(actor, world) ?? actor;
}

/** Every kind of node judge mode can draw, with its colour. */
export const JUDGE_LEGEND = [
	{ label: "Guest", color: KIND_FILLS.Guest },
	{ label: "Room", color: KIND_FILLS.Room },
	{ label: "Staff", color: KIND_FILLS.Staff },
	{ label: "Reservation", color: KIND_FILLS.Reservation },
	{ label: "Policy", color: KIND_FILLS.Policy },
	{ label: "Hotel", color: KIND_FILLS.Hotel },
	{ label: "Flooded room", color: COLORS.flooded },
	{ label: "VIP wedding party", color: COLORS.vip },
	{ label: "Your decision (Action)", color: COLORS.participantAction },
	{ label: "Character's decision (Action)", color: COLORS.characterAction },
	{ label: "Consequence (Event)", color: COLORS.event },
	{ label: "Call (Conversation)", color: COLORS.conversation },
];

/** What judge mode says, in the showcase's words. The engine's own terms stay in the components. */
export const JUDGE_COPY = {
	hotelName: "The Linden Hotel",
	/** The Scenario's name when an older API doesn't send one. */
	scenarioFallback: "Hotel Crisis",
	title: "The Linden Hotel · judge mode",
	intro:
		"The shift on the left, the graph that runs it on the right. Every decision lights up its Cascade as a path through the hotel's graph: the decision, the consequences it caused, and the people and rooms they changed.",
	start: "Start a shift",
	scenarioPane: "The shift",
	graphPane: "The hotel graph",
	empty:
		"No decision yet. When one is made on the left, its consequences light up here.",
	loadingWorld: "Loading the hotel graph…",
	legendNote:
		"Lit (green) nodes name their kind. With their edges they show the current call (who is on the line, what they're linked to and any open proposal) and the selected decision's causal path; everything else is dimmed.",
	staleWorld: "Original relationships removed from the live world:",
	callWith: "agreed in a call with",
};

export const HOTEL_LEGEND = [
	{ label: "Flooded room", color: COLORS.flooded },
	{ label: "VIP wedding party", color: COLORS.vip },
	{ label: "Character's action", color: COLORS.characterAction },
];

/** The name of the entity with this id, or undefined when the value is not an entity id. */
function entityName(
	id: PropValue | undefined,
	world: WorldView,
): string | undefined {
	const entity = world.entities.find((e) => e.id === id);
	if (!entity) return undefined;
	return typeof entity.props.name === "string" ? entity.props.name : entity.id;
}

/** One line per recorded change, using the entities' names: "Lee family: satisfaction 70 → 60". */
export function describeChange(
	change: AppliedChange,
	world: WorldView,
): string {
	const name = (id: PropValue | undefined) =>
		entityName(id, world) ?? String(id);
	const subject = name(change.entity);
	if (change.kind === "set") {
		const label = change.property.replaceAll("_", " ");
		return `${subject}: ${label} ${JSON.stringify(change.before ?? null)} → ${JSON.stringify(change.after)}`;
	}
	const verb = change.kind === "link" ? "now" : "no longer";
	const target = name(change.kind === "link" ? change.after : change.before);
	return `${subject} ${verb} ${change.property.replaceAll("_", " ").toLowerCase()} ${target}`;
}

/** A one-line, hotel-worded description of a recorded Action. */
export function describeAction(
	action: Pick<ActionRecord, "type" | "params">,
	world: WorldView,
): string {
	if (action.type === "relocate_guest") {
		return `Move ${entityName(action.params.guest, world) ?? action.params.guest} to ${entityName(action.params.room, world) ?? action.params.room}`;
	}
	if (action.type === "accept_room_change") {
		return `Accept ${entityName(action.params.room, world) ?? action.params.room} for ${entityName(action.params.reservation, world) ?? action.params.reservation}`;
	}
	// Parameters that name an entity show its name; the rest (a kind, an amount) show as they are.
	const entities: string[] = [];
	const details: string[] = [];
	for (const [key, value] of Object.entries(action.params)) {
		const name = entityName(value, world);
		if (name) entities.push(name);
		else details.push(`${key.replaceAll("_", " ")} ${String(value)}`);
	}
	const parts = [
		entities.join(", "),
		details.length ? `(${details.join(", ")})` : "",
	].filter(Boolean);
	return `${action.type.replaceAll("_", " ")}${parts.length ? `: ${parts.join(" ")}` : ""}`;
}

/** "30% chance, rolled 0.62: didn't happen" for an outcome that decided (or failed to decide) an Event. */
export function describeChance(outcome: ChanceOutcome): string {
	return `${Math.round(outcome.probability * 100)}% chance, rolled ${outcome.roll.toFixed(2)}: ${outcome.happened ? "happened" : "didn't happen"}`;
}

/** Simulated minutes after the pipe burst at which the VIP wedding party checks in. The Hotel Scenario's own number. */
export const PARTY_ARRIVES_AT = 60;

/** Simulated minutes each decision (Turn) moves the Hotel's clock on: how long a caller in the queue waits per Turn. */
export const MINUTES_PER_TURN = 10;

/** The wording of the play screen: the title page, the clock and the key facts. Hotel words stay out of the components. */
export const PLAY_COPY = {
	title: "The Linden Hotel",
	intro:
		"A pipe has burst above floor 2, and a VIP wedding party checks in within the hour. You're the trainee manager on duty. People will ring you with problems. Talk to them, and decide.",
	start: "Start your shift",
	clockUnit: "min since the pipe burst",
	partyIn: (minutes: number) => `The wedding party arrives in ${minutes} min`,
	partyArrived: "The wedding party has arrived",
	checkinClosesIn: (minutes: number) => `Check-in closes in ${minutes} min`,
	factLabels: {
		budget: "Budget",
		roomsOut: "Rooms out of service",
		guestsStranded: "Guests stranded in flooded rooms",
	},
} as const;

/** What deadline the guest-facing and developer clocks can assert from the current world. */
export function hotelClock(
	status: Pick<TimelineStatus, "status" | "sim_time" | "turn">,
	world?: WorldView,
): string {
	const untilArrival = PARTY_ARRIVES_AT - status.sim_time;
	if (untilArrival > 0) return PLAY_COPY.partyIn(untilArrival);
	if (
		status.status === "active" &&
		world?.turn === status.turn &&
		world.entities.some(
			(entity) =>
				entity.label === "Reservation" && entity.props.checkin_waiting === true,
		)
	) {
		const deadline = world.entities.find((entity) => entity.id === "hotel")
			?.props.checkin_deadline;
		if (typeof deadline === "number" && deadline > status.sim_time)
			return PLAY_COPY.checkinClosesIn(deadline - status.sim_time);
	}
	return PLAY_COPY.partyArrived;
}

/** The technical check on the start screens (play and judge): server, voice, model and microphone. */
export const PREFLIGHT_COPY = {
	heading: "Before you start",
	status: {
		ready: "Ready",
		checking: "Checking",
		unavailable: "Unavailable",
		action: "Needs action",
	},
	pill: {
		checking: "Checking…",
		offline: "Server unreachable",
		live: (voice: boolean) =>
			`${voice ? "Voice on" : "Text only"} · Live model`,
		scripted: (voice: boolean) =>
			`Scripted · ${voice ? "with audio" : "no audio"}`,
	},
	server: {
		label: "Hotel server",
		checking: "Contacting the server…",
		ready: "Connected.",
		down: "Can't reach the server. The shift can't start until it's reachable.",
		retry: "Retry",
		recheck: "Check again",
	},
	// Each mode written with both flags: a scripted call moves on with Next, so nobody speaks or types in it.
	voice: {
		label: "Voice",
		live: "Voice is on: you'll talk to people out loud.",
		liveOff: "Voice is off. You can still type your replies.",
		scripted:
			"Calls are scripted, so you won't speak or type: you'll hear each line and press Next.",
		scriptedOff:
			"Voice is off and calls are scripted: you'll read each line and press Next.",
	},
	model: {
		label: "Characters",
		live: "Live model: people answer in their own words.",
		scripted:
			"Scripted mode: no live model, so each call plays from a written script and moves on when you press Next. What's agreed still goes through the hotel's rules.",
	},
	lastKnown: (text: string) => `Last known: ${text}`,
	unknown: "Unknown until the server is reachable.",
	mic: {
		label: "Microphone",
		idle: "Check that your microphone picks you up. Say something when the meter appears.",
		check: "Check microphone",
		again: "Check again",
		listening: "Listening… say something.",
		heard: "Your microphone picks you up.",
		silent:
			"We barely heard anything. Your microphone may be muted, too far away, or the wrong device. You can still start.",
		denied: "Microphone permission was denied.",
		missing: "No microphone was found.",
		failed: "The microphone could not be opened.",
		fallback: "You can still type.",
		notUsed: "Scripted calls don't use the microphone.",
		level: "Microphone level",
	},
	headphones:
		"Wear headphones if you can, so the people you talk to don't hear themselves through your speakers.",
	practiceHeading: "Lines to practise",
	practiceLines: [
		"I'll pay for the emergency crew.",
		"I'll move the Lee family to Room 303.",
		"Please prepare Suite 501 for the wedding party.",
	],
	fallback: {
		offline: "The shift can't start until the server is reachable.",
		text: "Voice is off: you'll type instead of speak.",
		noMic: "No working microphone: you can type instead of speak.",
		scripted: (voice: boolean) =>
			`Scripted calls: press Next to move each call on${voice ? "; you'll hear each line" : ""}.`,
	},
} as const;

export interface KeyFacts {
	budget: number;
	/** Rooms out of service. */
	roomsOut: number;
	/** Guests still in a flooded room. */
	guestsStranded: number;
}

/** The few facts a hotel manager keeps an eye on, read off the world view. */
export function keyFacts(world: WorldView): KeyFacts {
	const hotel = world.entities.find((e) => e.label === "Hotel");
	const budget =
		typeof hotel?.props.budget === "number" ? hotel.props.budget : 0;
	const rooms = world.entities.filter((e) => e.label === "Room");
	const flooded = new Set(
		rooms.filter((r) => r.props.flooded === true).map((r) => r.id),
	);
	const stranded = new Set(
		world.relationships
			.filter((r) => r.type === "STAYS_IN" && flooded.has(r.target))
			.map((r) => r.source),
	);
	return {
		budget,
		roomsOut: rooms.filter((r) => r.props.in_service === false).length,
		guestsStranded: stranded.size,
	};
}

/** What the trainee needs to know about a room before offering it to someone. */
export interface RoomState {
	id: string;
	name: string;
	/** Out of service (the flooded rooms), whoever is still in them. */
	outOfService: boolean;
	/** Names of the guests staying there now. */
	guests: string[];
	/** Names of the guests a still-booked reservation holds it for. */
	reservedFor: string[];
}

/**
 * Every room and where it stands, read off the world view, in room-number order. A room can be offered
 * only when it is in service, empty and not held by another guest's reservation, so those are the states
 * shown. A room can be out of service and occupied at once: the guests stranded in the flooded rooms.
 */
export function roomStates(world: WorldView): RoomState[] {
	const names = new Map(
		world.entities.map((e) => [
			e.id,
			typeof e.props.name === "string" ? e.props.name : e.id,
		]),
	);
	const nameOf = (id: string) => names.get(id) ?? id;
	const booked = new Set(
		world.entities
			.filter((e) => e.label === "Reservation" && e.props.status === "booked")
			.map((e) => e.id),
	);
	const guestsIn = new Map<string, string[]>();
	const reservedFor = new Map<string, string[]>();
	const push = (map: Map<string, string[]>, key: string, value: string) =>
		map.set(key, [...(map.get(key) ?? []), value]);
	for (const r of world.relationships) {
		if (r.type === "STAYS_IN") push(guestsIn, r.target, nameOf(r.source));
	}
	const holders = new Map<string, string[]>();
	for (const r of world.relationships) {
		if (r.type === "HOLDS") push(holders, r.target, nameOf(r.source));
	}
	for (const r of world.relationships) {
		if (r.type === "RESERVED" && booked.has(r.source)) {
			for (const holder of holders.get(r.source) ?? [])
				push(reservedFor, r.target, holder);
		}
	}
	return world.entities
		.filter((e) => e.label === "Room")
		.map((e) => ({
			id: e.id,
			name: nameOf(e.id),
			number: typeof e.props.number === "number" ? e.props.number : 0,
			outOfService: e.props.in_service === false,
			guests: guestsIn.get(e.id) ?? [],
			reservedFor: reservedFor.get(e.id) ?? [],
		}))
		.sort((a, b) => a.number - b.number)
		.map(({ number: _number, ...room }) => room);
}
