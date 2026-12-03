// The right half of judge mode: the live world graph of one Timeline, with the latest decision's
// Cascade lit up as a causal path and a caption that ties it to what happened on the left.

import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { ClientWorldGraph } from "#/components/graph/ClientWorldGraph";
import {
	type CascadeEvent,
	fetchConversation,
	fetchHistory,
	fetchWorld,
} from "#/lib/api";
import {
	actorName,
	decisionOverlay,
	describeAction,
	HOTEL_BANDS,
	HOTEL_LEGEND,
	JUDGE_LEGEND,
	toGraph,
} from "#/showcase/hotel";

/**
 * Entity and relationship ids a Cascade touched, in causal order without repeats. The same rule as the
 * API's `highlight`, applied to the Cascade each Turn already carries in /history, so every Turn can be
 * lit, whoever committed it.
 */
export function cascadeHighlight(cascade: CascadeEvent[]): string[] {
	const seen = new Set<string>();
	const ids: string[] = [];
	for (const event of cascade) {
		for (const c of event.changes) {
			const touched =
				c.kind === "set"
					? [c.entity]
					: c.kind === "link"
						? [c.entity, c.relationship_id, c.after]
						: [c.entity, c.before];
			for (const id of touched) {
				if (typeof id === "string" && !seen.has(id)) {
					seen.add(id);
					ids.push(id);
				}
			}
		}
	}
	return ids;
}

// These share the play screen's query keys, so the play view's own refresh after each Turn re-reads them too.
const playKey = (timelineId: string) => ["play", timelineId];

export function JudgeGraph({
	timelineId,
	sentences,
}: {
	timelineId: string;
	/** The decisions' own sentences by Action id, as the trainee heard them. */
	sentences: Record<string, string>;
}) {
	const world = useQuery({
		queryKey: [...playKey(timelineId), "world"],
		queryFn: () => fetchWorld(timelineId),
	});
	const history = useQuery({
		queryKey: [...playKey(timelineId), "history"],
		queryFn: () => fetchHistory(timelineId),
	});
	const turns = history.data?.turns ?? [];
	// Following the latest Turn, or stepped back to an earlier one.
	const [stepped, setStepped] = useState<number | null>(null);
	const index =
		stepped !== null && stepped < turns.length ? stepped : turns.length - 1;
	const following = index === turns.length - 1;
	const turn = index >= 0 ? turns[index] : null;

	const conversationId = turn?.action.conversation_id ?? null;
	const conversation = useQuery({
		queryKey: [...playKey(timelineId), "conversation", conversationId],
		queryFn: () => fetchConversation(conversationId as string),
		enabled: conversationId !== null,
		// A call's character never changes, so one read serves the shift.
		staleTime: Number.POSITIVE_INFINITY,
	});

	const overlay = useMemo(
		() =>
			world.data && turn
				? decisionOverlay(
						turn.action,
						conversation.data
							? {
									id: conversation.data.id,
									character: conversation.data.character,
								}
							: null,
						world.data,
					)
				: null,
		[world.data, turn, conversation.data],
	);
	const graph = useMemo(() => {
		if (!world.data) return null;
		const base = toGraph(world.data);
		return overlay
			? {
					nodes: [...base.nodes, ...overlay.nodes],
					edges: [...base.edges, ...overlay.edges],
				}
			: base;
	}, [world.data, overlay]);
	const highlighted = useMemo(() => {
		if (!world.data || !turn || !overlay) return [];
		// A step back may name a link a later Turn removed: light only what the graph has.
		const known = new Set([
			...world.data.entities.map((e) => e.id),
			...world.data.relationships.map((r) => r.id),
		]);
		const cascade = cascadeHighlight(turn.cascade).filter((id) =>
			known.has(id),
		);
		return [
			...overlay.nodes.map((n) => n.id),
			// Each overlay edge with the Character it reaches, so PERFORMED_BY and WITH show their far end.
			...overlay.edges.flatMap((e) => [e.id, e.source, e.target]),
			...cascade,
		];
	}, [world.data, turn, overlay]);

	const focusIds = useMemo(() => {
		const nodes = new Set(graph?.nodes.map((n) => n.id));
		return highlighted.filter((id) => nodes.has(id));
	}, [graph, highlighted]);

	const sentence = turn
		? (sentences[turn.action.id] ??
			(world.data
				? `${actorName(turn.action.actor, world.data)}: ${describeAction(turn.action, world.data)}`
				: turn.action.type.replaceAll("_", " ")))
		: null;

	return (
		<div className="flex h-full min-h-0 flex-col">
			<section
				aria-label="Latest decision"
				className="flex flex-col gap-2 border-b bg-white px-4 py-3"
			>
				{turn && sentence ? (
					<>
						<div className="flex flex-wrap items-center gap-x-3 gap-y-1">
							<p className="text-xs font-semibold uppercase tracking-wide text-gray-500">
								{following ? "Latest decision" : "Earlier decision"} · Turn{" "}
								{turn.number}
							</p>
							<span className="ml-auto flex items-center gap-1 text-xs">
								<button
									type="button"
									aria-label="Earlier decision"
									disabled={index <= 0}
									onClick={() => setStepped(index - 1)}
									className="rounded border px-2 py-0.5 hover:bg-gray-100 disabled:opacity-40"
								>
									◀
								</button>
								<span className="tabular-nums text-gray-600">
									{index + 1} / {turns.length}
								</span>
								<button
									type="button"
									aria-label="Later decision"
									disabled={following}
									onClick={() => setStepped(index + 1)}
									className="rounded border px-2 py-0.5 hover:bg-gray-100 disabled:opacity-40"
								>
									▶
								</button>
								{!following && (
									<button
										type="button"
										onClick={() => setStepped(null)}
										className="rounded bg-gray-900 px-2 py-0.5 text-white hover:bg-gray-700"
									>
										Latest
									</button>
								)}
							</span>
						</div>
						<p className="font-medium">{sentence}</p>
						<p className="text-sm text-gray-600">
							{turn.cascade.length}{" "}
							{turn.cascade.length === 1 ? "consequence" : "consequences"}
							{conversation.data && world.data
								? ` · agreed in a call with ${actorName(conversation.data.character, world.data)}`
								: ""}
						</p>
						{turn.cascade.length > 0 && (
							<ol className="flex max-h-24 list-decimal flex-col gap-0.5 overflow-y-auto pl-5 text-sm text-gray-700">
								{turn.cascade.map((event) => (
									<li key={event.id}>{event.summary}</li>
								))}
							</ol>
						)}
					</>
				) : (
					<p className="text-sm text-gray-600">
						{history.isPending
							? "Loading…"
							: "No decision yet. When one is made on the left, its consequences light up here."}
					</p>
				)}
			</section>
			<div className="relative min-h-[26rem] flex-1">
				{world.isPending && (
					<p className="p-4 text-gray-500">Loading the hotel graph…</p>
				)}
				{world.isError && (
					<p className="p-4 text-red-700">
						Couldn't load the world: {world.error.message}
					</p>
				)}
				{graph && (
					<ClientWorldGraph
						nodes={graph.nodes}
						edges={graph.edges}
						bands={HOTEL_BANDS}
						highlighted={highlighted}
						// Zoom to the lit path so its labels are readable; with no decision, show the whole hotel.
						focus={focusIds}
						// Half the width of the screen is a short pane: tighter rows keep the labels readable.
						rowGap={90}
					/>
				)}
			</div>
			<ul
				aria-label="Legend"
				className="flex flex-wrap gap-x-4 gap-y-1 border-t bg-white px-4 py-2 text-xs"
			>
				{[
					...HOTEL_LEGEND.filter((i) => i.label !== "Character's action"),
					...JUDGE_LEGEND,
				].map((item) => (
					<li key={item.label} className="flex items-center gap-1">
						<span
							className="inline-block h-3 w-3 rounded-full"
							style={{ background: item.color }}
						/>
						{item.label}
					</li>
				))}
				<li className="flex items-center gap-1 text-gray-600">
					Green glow = the decision's Cascade
				</li>
			</ul>
		</div>
	);
}
