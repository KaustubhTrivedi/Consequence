// Renders the world graph with reagraph. WebGL, so it must only be loaded on
// the client: import it through ClientWorldGraph, never directly in a route.

import { useEffect, useMemo, useRef } from "react";
import {
	GraphCanvas,
	type GraphCanvasRef,
	type GraphEdge,
	type GraphNode,
	type InternalGraphPosition,
	lightTheme,
	type Theme,
} from "reagraph";
import { type BandSpec, computeLayout, type LayoutNode } from "./layout";

export interface WorldNode extends LayoutNode {
	label: string;
	fill?: string;
	/** What kind of thing this is ("Guest", "Event"…), for views that label lit nodes by kind. */
	kind?: string;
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
	/** Distance between the columns of a row. Smaller makes the labels larger once the graph is fitted to the pane. */
	columnGap?: number;
	/**
	 * Hide the labels of everything off the highlighted path while a path is highlighted, so the path
	 * reads on its own. Omitted: every label stays.
	 */
	dimUnlit?: boolean;
	onNodeClick?: (id: string) => void;
}

/**
 * For views that dim everything off a highlighted path: the dimmed surroundings stay readable (reagraph's
 * light theme fades them to 10-20%), and lit labels are dark rather than the light active green.
 */
const DIM_THEME: Theme = {
	...lightTheme,
	node: {
		...lightTheme.node,
		inactiveOpacity: 0.45,
		label: {
			...lightTheme.node.label,
			color: "#1e293b",
			activeColor: "#064e3b",
		},
	},
	edge: {
		...lightTheme.edge,
		inactiveOpacity: 0.35,
		label: {
			...lightTheme.edge.label,
			color: "#1e293b",
			activeColor: "#064e3b",
		},
	},
};

export default function WorldGraph({
	nodes,
	edges,
	bands,
	highlighted,
	focus,
	rowGap,
	columnGap,
	dimUnlit,
	onNodeClick,
}: WorldGraphProps) {
	const graphRef = useRef<GraphCanvasRef>(null);
	// Keyed on the ids, so a rebuilt node list with the same nodes doesn't refit the camera.
	const nodeKey = nodes
		.map((n) => n.id)
		.sort()
		.join("\n");
	const nodeIds = useMemo(() => new Set(nodeKey.split("\n")), [nodeKey]);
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
	}, [focusKey, nodeKey]);

	const positions = useMemo(
		() => computeLayout(nodes, bands, rowGap, columnGap),
		[nodes, bands, rowGap, columnGap],
	);

	const hideUnlit = dimUnlit === true && highlighted.length > 0;
	const lit = useMemo(() => new Set(highlighted), [highlighted]);
	const graphNodes: GraphNode[] = useMemo(
		() =>
			nodes.map((n) => ({
				id: n.id,
				// reagraph decides label visibility itself, so an unlit label is blanked instead.
				label: hideUnlit && !lit.has(n.id) ? "" : n.label,
				fill: n.fill,
			})),
		[nodes, hideUnlit, lit],
	);
	const graphEdges: GraphEdge[] = useMemo(
		() =>
			hideUnlit
				? edges.map((e) => (lit.has(e.id) ? e : { ...e, label: "" }))
				: edges,
		[edges, hideUnlit, lit],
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
			edges={graphEdges}
			layoutType="custom"
			layoutOverrides={layoutOverrides}
			theme={dimUnlit ? DIM_THEME : lightTheme}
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
