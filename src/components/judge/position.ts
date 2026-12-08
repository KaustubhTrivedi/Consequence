// Where the judge is in the shift: the header over the graph, the Proposal a call has on the table, and
// merging the graph overlays that light the current exchange and the selected decision.

import type { WorldEdge, WorldNode } from "#/components/graph/WorldGraph";
import type { PropValue, SayResult, TimelineStatus } from "#/lib/api";

/**
 * A Proposal still open in a call: the Character offered it, or read it back, and the trainee hasn't
 * committed to it. It lives only in the call (the graph records it once agreed), so the play screen
 * reports it as each exchange ends.
 */
export interface PendingOffer {
	conversationId: string;
	type: string;
	params: Record<string, PropValue>;
	actor: string;
}

/**
 * The Proposal an exchange leaves open, or null. A read-back waiting for an answer, or an offer the
 * trainee didn't commit to, stays open. A committed one became a Turn (or was refused), so nothing is
 * left open. Each exchange replaces the last one's offers, so a reply without one closes any before it.
 */
export function pendingOffer(
	conversationId: string,
	result: Pick<SayResult, "proposal" | "commitment" | "ended">,
): PendingOffer | null {
	if (result.ended) return null;
	const offer = result.commitment ?? result.proposal;
	if (!offer || result.commitment?.verdict === "committed") return null;
	return {
		conversationId,
		type: offer.type,
		params: offer.params,
		actor: offer.actor,
	};
}

/** "Hotel Crisis, step 3 of 6": the Scenario and the decision the shift is on, out of its turn cap. */
export function positionHeader(
	status:
		| Pick<TimelineStatus, "scenario" | "status" | "turn" | "turn_cap">
		| undefined,
): string | null {
	if (!status) return null;
	const { scenario, turn, turn_cap: cap } = status;
	if (status.status === "ended")
		return `${scenario}, ended after step ${turn} of ${cap}`;
	return `${scenario}, step ${Math.min(turn + 1, cap)} of ${cap}`;
}

/** Overlays drawn together, each node and edge once: the first part to draw an id keeps it. */
export function mergeGraphs(
	...parts: { nodes: WorldNode[]; edges: WorldEdge[] }[]
): { nodes: WorldNode[]; edges: WorldEdge[] } {
	const nodes = new Map<string, WorldNode>();
	const edges = new Map<string, WorldEdge>();
	for (const part of parts) {
		for (const node of part.nodes)
			if (!nodes.has(node.id)) nodes.set(node.id, node);
		for (const edge of part.edges)
			if (!edges.has(edge.id)) edges.set(edge.id, edge);
	}
	return { nodes: [...nodes.values()], edges: [...edges.values()] };
}
