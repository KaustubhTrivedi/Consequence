// How the Hotel Crisis showcase presents the engine's world view as a graph.
// Hotel knowledge lives here and in the Hotel Scenario, never in the engine.

import type { BandSpec } from "#/components/graph/layout";
import type { WorldEdge, WorldNode } from "#/components/graph/WorldGraph";
import type { EntityView, WorldView } from "#/lib/api";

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
