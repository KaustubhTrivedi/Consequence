// Renders the world graph with reagraph. WebGL, so it must only be loaded on
// the client: import it through ClientWorldGraph, never directly in a route.

import { useEffect, useMemo, useRef } from "react";
import {
	GraphCanvas,
	type GraphCanvasRef,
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
	/**
	 * Node ids to bring into view whenever this set (or the node set) changes. Omitted: the camera is
	 * left alone after its first fit.
	 */
	focus?: string[];
	/** Distance between the rows of the layout. Smaller packs the graph into a short pane. */
	rowGap?: number;
	onNodeClick?: (id: string) => void;
}

export default function WorldGraph({
	nodes,
	edges,
	bands,
	highlighted,
	focus,
	rowGap,
	onNodeClick,
}: WorldGraphProps) {
	const graphRef = useRef<GraphCanvasRef>(null);
	const nodeIds = useMemo(() => new Set(nodes.map((n) => n.id)), [nodes]);
	const focusKey = focus
		? focus.filter((id) => nodeIds.has(id)).join("\n")
		: null;
	// biome-ignore lint/correctness/useExhaustiveDependencies: refit only when the focused set or the node set changes
	useEffect(() => {
		if (focusKey === null) return;
		// Wait a frame so reagraph has placed any node that was just added.
		const timer = setTimeout(() => {
			graphRef.current?.fitNodesInView(focusKey ? focusKey.split("\n") : [], {
				animated: false,
			});
		}, 50);
		return () => clearTimeout(timer);
	}, [focusKey, nodeIds]);

	const positions = useMemo(
		() => computeLayout(nodes, bands, rowGap),
		[nodes, bands, rowGap],
	);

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
			ref={graphRef}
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
