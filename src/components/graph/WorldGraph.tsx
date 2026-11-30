// Renders the world graph with reagraph. WebGL, so it must only be loaded on
// the client: import it through ClientWorldGraph, never directly in a route.

import { useMemo } from "react";
import {
	GraphCanvas,
	type GraphEdge,
	type GraphNode,
	type InternalGraphPosition,
	lightTheme,
} from "reagraph";
import { type BandSpec, computeLayout, type LayoutNode } from "./layout";

export interface WorldNode extends LayoutNode {
	label: string;
	fill?: string;
}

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
	const graphEdges: GraphEdge[] = useMemo(
		() =>
			edges.map((e) => ({
				id: e.id,
				source: e.source,
				target: e.target,
				label: e.label,
			})),
		[edges],
	);

	const layoutOverrides = useMemo(
		() => ({
			getNodePosition: (id: string) => {
				const p = positions.get(id) ?? { x: 0, y: 0 };
				return { x: p.x, y: p.y, z: 1 } as InternalGraphPosition;
			},
		}),
		[positions],
	);

	return (
		<GraphCanvas
			nodes={graphNodes}
			edges={graphEdges}
			layoutType="custom"
			layoutOverrides={layoutOverrides}
			theme={lightTheme}
			labelType="all"
			edgeLabelPosition="natural"
			draggable={false}
			animated={false}
			selections={highlighted}
			actives={highlighted}
			onNodeClick={(node) => onNodeClick?.(node.id)}
		/>
	);
}
