// Spike for Consequence-aa5.2: reagraph with a deterministic layout and a
// highlighted path, using static hotel-shaped data. Remove once the real
// world view (Consequence-aa5.3) replaces it.

import { createFileRoute } from "@tanstack/react-router";
import { useState } from "react";
import { ClientWorldGraph } from "#/components/graph/ClientWorldGraph";
import type { BandSpec } from "#/components/graph/layout";
import type { WorldEdge, WorldNode } from "#/components/graph/WorldGraph";

export const Route = createFileRoute("/spike/graph")({ component: SpikeGraph });

const bands: BandSpec[] = [
	{ band: "policy", row: 0 },
	{ band: "hotel", row: 1 },
	{ band: "staff", row: 2 },
	{ band: "room", row: 3 },
	{ band: "guest", row: 4 },
	{ band: "reservation", row: 5 },
];

const FLOODED = "#60a5fa";
const VIP = "#f59e0b";

const nodes: WorldNode[] = [
	{ id: "hotel", band: "hotel", label: "Hotel" },
	{ id: "p-norefund", band: "policy", label: "No refunds" },
	{ id: "p-overtime", band: "policy", label: "Overtime cap 10h" },
	{ id: "s-manager", band: "staff", label: "Duty manager" },
	{ id: "s-desk", band: "staff", label: "Front desk" },
	{ id: "s-housekeeping", band: "staff", label: "Housekeeper" },
	{ id: "s-maintenance", band: "staff", label: "Maintenance" },
	...["201", "202", "203", "204"].map((n) => ({
		id: `r-${n}`,
		band: "room",
		label: `Room ${n}`,
		fill: FLOODED,
	})),
	...["301", "302", "303", "501"].map((n) => ({
		id: `r-${n}`,
		band: "room",
		label: n === "501" ? "Suite 501" : `Room ${n}`,
	})),
	{ id: "g-lee", band: "guest", label: "Lee family" },
	{ id: "g-ana", band: "guest", label: "Ana" },
	{ id: "g-okafor", band: "guest", label: "Mr. Okafor" },
	{ id: "g-duarte", band: "guest", label: "Ms. Duarte" },
	{ id: "g-vip", band: "guest", label: "VIP lead", fill: VIP },
	{ id: "g-vip2", band: "guest", label: "VIP guest", fill: VIP },
	{ id: "g-vip3", band: "guest", label: "VIP guest", fill: VIP },
	{ id: "res-1", band: "reservation", label: "Res 202", fill: VIP },
	{ id: "res-2", band: "reservation", label: "Res 203", fill: VIP },
	{ id: "res-3", band: "reservation", label: "Res 204", fill: VIP },
];

const edges: WorldEdge[] = [
	{ id: "e-lee", source: "g-lee", target: "r-203", label: "STAYS_IN" },
	{ id: "e-ana", source: "g-ana", target: "r-204", label: "STAYS_IN" },
	{ id: "e-okafor", source: "g-okafor", target: "r-301", label: "STAYS_IN" },
	{ id: "e-duarte", source: "g-duarte", target: "r-302", label: "STAYS_IN" },
	{ id: "e-h1", source: "g-vip", target: "res-1", label: "HOLDS" },
	{ id: "e-h2", source: "g-vip2", target: "res-2", label: "HOLDS" },
	{ id: "e-h3", source: "g-vip3", target: "res-3", label: "HOLDS" },
	{ id: "e-res1", source: "res-1", target: "r-202", label: "RESERVED" },
	{ id: "e-res2", source: "res-2", target: "r-203", label: "RESERVED" },
	{ id: "e-res3", source: "res-3", target: "r-204", label: "RESERVED" },
	...["manager", "desk", "housekeeping", "maintenance"].map((s) => ({
		id: `e-w-${s}`,
		source: `s-${s}`,
		target: "hotel",
		label: "WORKS_AT",
	})),
	{ id: "e-p1", source: "hotel", target: "p-norefund" },
	{ id: "e-p2", source: "hotel", target: "p-overtime" },
];

// Two candidate Cascades to switch between, to check highlight changes
// don't move anything.
const paths: Record<string, string[]> = {
	none: [],
	"Relocate Lees": [
		"g-lee",
		"e-lee",
		"r-203",
		"e-res2",
		"res-2",
		"e-h2",
		"g-vip2",
	],
	"Call contractor": [
		"s-maintenance",
		"e-w-maintenance",
		"hotel",
		"r-201",
		"r-202",
		"r-203",
		"r-204",
	],
};

function SpikeGraph() {
	const [path, setPath] = useState("none");
	const [clicked, setClicked] = useState<string | null>(null);

	return (
		<div className="flex h-screen flex-col">
			<div className="flex items-center gap-2 border-b p-3 text-sm">
				<span className="font-semibold">reagraph spike</span>
				{Object.keys(paths).map((name) => (
					<button
						key={name}
						type="button"
						data-path={name}
						onClick={() => setPath(name)}
						className={`rounded border px-2 py-1 ${path === name ? "bg-gray-900 text-white" : ""}`}
					>
						{name}
					</button>
				))}
				<span className="ml-auto" data-testid="clicked">
					{clicked ?? "click a node"}
				</span>
			</div>
			<div className="relative flex-1">
				<ClientWorldGraph
					nodes={nodes}
					edges={edges}
					bands={bands}
					highlighted={paths[path]}
					onNodeClick={setClicked}
				/>
			</div>
		</div>
	);
}
