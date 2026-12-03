// How the Hotel Crisis showcase presents the engine's world view as a graph.
// Hotel knowledge lives here and in the Hotel Scenario, never in the engine.

import type { BandSpec } from "#/components/graph/layout";
import type { WorldEdge, WorldNode } from "#/components/graph/WorldGraph";
import {
	type ActionRecord,
	type AppliedChange,
	type ChanceOutcome,
	type EntityView,
	PARTICIPANT,
	type PropValue,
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

const COLORS = {
	flooded: "#3b82f6",
	vip: "#f59e0b",
	characterAction: "#ec4899",
	participantAction: "#8b5cf6",
	conversation: "#64748b",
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

export function toGraph(world: WorldView): {
	nodes: WorldNode[];
	edges: WorldEdge[];
} {
	return {
		nodes: world.entities.map((e) => ({
			id: e.id,
			band: bandOf(e),
			label: typeof e.props.name === "string" ? e.props.name : e.id,
			fill: fillOf(e),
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
		fill: COLORS.participantAction,
	};
	const nodes = [node];
	const edges: WorldEdge[] = byCharacter ? [byCharacter.edge] : [];
	if (conversation && conversation.id === action.conversation_id) {
		nodes.push({
			id: conversation.id,
			band: "Conversation",
			label: `Call with ${entityName(conversation.character, world) ?? "a Character"}`,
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

/** "You" for the Participant, otherwise the Character's entity name. */
export function actorName(actor: string, world: WorldView): string {
	if (actor === PARTICIPANT) return "You";
	return entityName(actor, world) ?? actor;
}

export const HOTEL_LEGEND = [
	{ label: "Flooded room", color: COLORS.flooded },
	{ label: "VIP wedding party", color: COLORS.vip },
	{ label: "Character's action", color: COLORS.characterAction },
];

/** The extra node kinds judge mode draws for the latest decision. */
export const JUDGE_LEGEND = [
	{ label: "Your decision (Action)", color: COLORS.participantAction },
	{ label: "Character's decision", color: COLORS.characterAction },
	{ label: "Call (Conversation)", color: COLORS.conversation },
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

/** The wording of the play screen: the title page, the clock and the key facts. Hotel words stay out of the components. */
export const PLAY_COPY = {
	title: "The Linden Hotel",
	intro:
		"A pipe has burst above floor 2, and a VIP wedding party checks in within the hour. You're the trainee manager on duty. People will ring you with problems. Talk to them, and decide.",
	start: "Start your shift",
	clockUnit: "min since the pipe burst",
	partyIn: (minutes: number) => `The wedding party arrives in ${minutes} min`,
	partyArrived: "The wedding party has arrived",
	factLabels: {
		budget: "Budget",
		roomsOut: "Rooms out of service",
		guestsStranded: "Guests stranded in flooded rooms",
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
