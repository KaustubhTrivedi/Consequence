// Where the judge is in the shift: the header over the graph, the Proposal a call has on the table, and
// merging the graph overlays that light the current exchange and the selected decision.

import type { WorldEdge, WorldNode } from "#/components/graph/WorldGraph";
import type {
	Conversation,
	PropValue,
	SayResult,
	TimelineStatus,
} from "#/lib/api";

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
 * The Proposal an exchange leaves open, or null. The exchange's own published Proposal is the one source:
 * the judge's verdict may describe an earlier read-back, or terms that are no longer valid (no Proposal
 * then). A read-back waiting for an answer, or an offer the trainee didn't commit to, stays open. A
 * committed one became a Turn (or was refused), so nothing is left open. Each exchange replaces the last
 * one's offers, so a reply without one closes any before it.
 */
export function pendingOffer(
	conversationId: string,
	result: Pick<SayResult, "proposal" | "commitment" | "ended">,
): PendingOffer | null {
	const offer = result.proposal;
	if (result.ended || !offer || result.commitment?.verdict === "committed")
		return null;
	return {
		conversationId,
		type: offer.type,
		params: offer.params,
		actor: offer.actor,
	};
}

/**
 * "Hotel Crisis, step 3 of 6": the Scenario and the decision the shift is on, out of its turn cap.
 * `fallback` names the Scenario when the API doesn't (an older server sends no `scenario`).
 */
export function positionHeader(
	status:
		| (Pick<TimelineStatus, "status" | "turn" | "turn_cap"> & {
				scenario?: string;
		  })
		| undefined,
	fallback: string,
): string | null {
	if (!status) return null;
	const { turn, turn_cap: cap } = status;
	const scenario = status.scenario || fallback;
	if (status.status === "ended")
		return `${scenario}, ended after step ${turn} of ${cap}`;
	return `${scenario}, step ${Math.min(turn + 1, cap)} of ${cap}`;
}

/** The call as the judge pane follows it: which call, with whom, ringing or open. */
export type LiveCall = Pick<Conversation, "id" | "character" | "status">;

/**
 * The call going on now, as the play pane shows it: a ringing call, else the call its card shows open. A
 * call the play pane has closed (hung up, or a reply that ended it) is over even while the server's last
 * word still has it open, and nothing is going on once the Timeline has ended.
 */
export function liveCall(
	current: Conversation | null | undefined,
	cards: Pick<Conversation, "id" | "character" | "status">[],
	ended: boolean,
): LiveCall | null {
	if (ended) return null;
	const call =
		current?.status === "ringing"
			? current
			: cards.find((card) => card.status === "open");
	return call
		? { id: call.id, character: call.character, status: call.status }
		: null;
}

/**
 * The ids lit on the graph: the current call's, and the ripple's stages up to the active one. An id a
 * later stage lights stays dark until that stage plays, even if the call would light it, so Replay and
 * Next stage never show a consequence early (the call reads the world after the decision).
 */
export function litIds(
	callIds: string[],
	stages: { highlight: string[] }[],
	active: number,
): string[] {
	const reached = stages.slice(0, active + 1).flatMap((s) => s.highlight);
	const reachedSet = new Set(reached);
	const later = new Set(
		stages
			.slice(active + 1)
			.flatMap((s) => s.highlight)
			.filter((id) => !reachedSet.has(id)),
	);
	return [...new Set([...callIds.filter((id) => !later.has(id)), ...reached])];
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
