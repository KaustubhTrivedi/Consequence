// Renders the world graph with reagraph. WebGL, so it must only be loaded on
// the client: import it through ClientWorldGraph, never directly in a route.

import { useMemo } from "react";
import {
	GraphCanvas,
	type GraphNode,
	type InternalGraphPosition,
	lightTheme,
} from "reagraph";
import { type BandSpec, computeLayout, type LayoutNode } from "./layout";

export interface WorldNode extends LayoutNode {
	label: string;
	fill?: string;
}

/** Structurally a reagraph GraphEdge, so it is passed through as is. */
export interface WorldEdge {
	id: string;
	source: string;
	target: string;
	label?: string;
}

export interface WorldGraphProps {
	nodes: WorldNode[];
	edges: WorldEdge[];
	bands: BandSpec[];
	/** Node and edge ids on the highlighted path. */
	highlighted: string[];
	onNodeClick?: (id: string) => void;
}

export default function WorldGraph({
	nodes,
	edges,
	bands,
	highlighted,
	onNodeClick,
}: WorldGraphProps) {
	const positions = useMemo(() => computeLayout(nodes, bands), [nodes, bands]);

	const graphNodes: GraphNode[] = useMemo(
		() => nodes.map((n) => ({ id: n.id, label: n.label, fill: n.fill })),
		[nodes],
	);
	const layoutOverrides = useMemo(
		() => ({
			getNodePosition: (id: string) => {
				const p = positions.get(id);
				if (!p) throw new Error(`no layout position for node ${id}`);
				// reagraph only reads x, y and z from a custom layout.
				return { x: p.x, y: p.y, z: 1 } as InternalGraphPosition;
			},
		}),
		[positions],
	);

	return (
		<GraphCanvas
			nodes={graphNodes}
			edges={edges}
			layoutType="custom"
			layoutOverrides={layoutOverrides}
			theme={lightTheme}
			labelType="all"
			// Self-hosted Inter (SIL OFL 1.1), public/fonts/Inter-OFL.txt; avoids reagraph's CDN default.
			labelFontUrl="/fonts/inter-latin-400-normal.woff"
			edgeLabelPosition="natural"
			draggable={false}
			animated={false}
			selections={highlighted}
			actives={highlighted}
			onNodeClick={(node) => onNodeClick?.(node.id)}
		/>
	);
}
