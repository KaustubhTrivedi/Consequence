// How the Hotel Crisis showcase presents the engine's world view as a graph.
// Hotel knowledge lives here and in the Hotel Scenario, never in the engine.

import type { BandSpec } from "#/components/graph/layout";
import type { WorldEdge, WorldNode } from "#/components/graph/WorldGraph";
import type {
	ActionRecord,
	AppliedChange,
	EntityView,
	PropValue,
	WorldView,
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
];

const COLORS = {
	flooded: "#3b82f6",
	vip: "#f59e0b",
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

export const HOTEL_LEGEND = [
	{ label: "Flooded room", color: COLORS.flooded },
	{ label: "VIP wedding party", color: COLORS.vip },
];

/** One line per recorded change, using the entities' names: "Lee family: satisfaction 70 → 60". */
export function describeChange(
	change: AppliedChange,
	world: WorldView,
): string {
	const name = (id: PropValue | undefined) => {
		const entity = world.entities.find((e) => e.id === id);
		return typeof entity?.props.name === "string"
			? entity.props.name
			: String(id);
	};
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
	const name = (id: PropValue | undefined) => {
		const entity = world.entities.find((e) => e.id === id);
		return typeof entity?.props.name === "string"
			? entity.props.name
			: String(id);
	};
	if (action.type === "relocate_guest") {
		return `Move ${name(action.params.guest)} to ${name(action.params.room)}`;
	}
	const params = Object.values(action.params).map(name).join(", ");
	return `${action.type.replaceAll("_", " ")}${params ? `: ${params}` : ""}`;
}
