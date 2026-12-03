// The right half of judge mode: the live world graph of one Timeline, with the selected decision shown as
// a causal path (the Action, the Events it caused, the entities they changed) and a caption that ties it to
// what happened on the left.

import { useQuery } from "@tanstack/react-query";
import { useMemo, useRef, useState } from "react";
import { ClientWorldGraph } from "#/components/graph/ClientWorldGraph";
import {
	type Conversation,
	fetchConversation,
	fetchHistory,
	fetchWorld,
	type TurnRecord,
	type WorldView,
} from "#/lib/api";
import {
	actorName,
	causalDepth,
	causalOverlay,
	describeAction,
	describeChange,
	firstMaterialEffect,
	goneLinks,
	JUDGE_BANDS,
	JUDGE_COPY,
	JUDGE_LEGEND,
	toGraph,
} from "#/showcase/hotel";

// These share the play screen's query keys, so the play view's own refresh after each Turn re-reads them too.
const playKey = (timelineId: string) => ["play", timelineId];

/** What the graph and caption show: read together, so the two always describe the same moment. */
interface Shown {
	world: WorldView;
	turns: TurnRecord[];
	index: number;
	conversation: Conversation | null;
}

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
	// Pinned to an earlier Turn, or null to follow the newest one as it commits.
	const [pinned, setPinned] = useState<number | null>(null);
	const liveIndex =
		pinned !== null && pinned < turns.length - 1 ? pinned : turns.length - 1;
	const liveTurn = liveIndex >= 0 ? turns[liveIndex] : null;

	const conversationId = liveTurn?.action.conversation_id ?? null;
	const conversation = useQuery({
		queryKey: [...playKey(timelineId), "conversation", conversationId],
		queryFn: () => fetchConversation(conversationId as string),
		enabled: conversationId !== null,
		// A call's character never changes, so one read serves the shift.
		staleTime: Number.POSITIVE_INFINITY,
	});

	// The graph and caption change together: while a new world, history or call is on its way, the
	// previous view stays, so the canvas never shows one Turn's path over another Turn's world.
	const settled =
		world.data !== undefined &&
		history.data !== undefined &&
		!world.isFetching &&
		!history.isFetching &&
		(conversationId === null ||
			conversation.data?.id === conversationId ||
			conversation.isError);
	const shownRef = useRef<Shown | null>(null);
	if (settled)
		shownRef.current = {
			world: world.data as WorldView,
			turns,
			index: liveIndex,
			conversation:
				conversationId !== null && conversation.data?.id === conversationId
					? conversation.data
					: null,
		};
	const shown = shownRef.current;

	const turn = shown && shown.index >= 0 ? shown.turns[shown.index] : null;
	const following = shown ? shown.index === shown.turns.length - 1 : true;

	const overlay = useMemo(
		() =>
			shown && turn
				? causalOverlay(
						turn,
						shown.conversation
							? {
									id: shown.conversation.id,
									character: shown.conversation.character,
								}
							: null,
						shown.world,
					)
				: null,
		[shown, turn],
	);
	const highlighted = useMemo(() => {
		if (!shown || !turn || !overlay) return [];
		const known = new Set([
			...shown.world.entities.map((e) => e.id),
			...shown.world.relationships.map((r) => r.id),
		]);
		return [
			...overlay.nodes.map((n) => n.id),
			// Each overlay edge with the nodes it reaches, so every link of the path shows its far end.
			...overlay.edges.flatMap((e) => [e.id, e.source, e.target]),
			// The server's own ids for what this Turn changed, already resolved to this Timeline's edges.
			...turn.highlight.filter((id) => known.has(id)),
		];
	}, [shown, turn, overlay]);
	const graph = useMemo(() => {
		if (!shown) return null;
		const base = toGraph(shown.world, { byKind: true });
		const lit = new Set(highlighted);
		// A lit node names its kind, so colour is never the only cue.
		const nodes = [...base.nodes, ...(overlay?.nodes ?? [])].map((n) =>
			lit.has(n.id) && n.kind && !n.label.startsWith(n.kind)
				? { ...n, label: `${n.kind} · ${n.label}` }
				: n,
		);
		return { nodes, edges: [...base.edges, ...(overlay?.edges ?? [])] };
	}, [shown, overlay, highlighted]);
	const focusIds = useMemo(() => {
		const nodes = new Set(graph?.nodes.map((n) => n.id));
		return highlighted.filter((id) => nodes.has(id));
	}, [graph, highlighted]);

	const sentence =
		turn && shown
			? (sentences[turn.action.id] ??
				`${actorName(turn.action.actor, shown.world)}: ${describeAction(turn.action, shown.world)}`)
			: null;
	const first = turn ? firstMaterialEffect(turn.cascade) : undefined;
	const gone = turn && shown ? goneLinks(turn.cascade, shown.world) : [];

	return (
		<div className="flex h-full min-h-0 flex-col">
			<section
				aria-label="Selected decision"
				className="flex flex-col gap-2 border-b bg-white px-4 py-3"
			>
				{shown && turn && sentence ? (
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
									disabled={shown.index <= 0}
									onClick={() => setPinned(shown.index - 1)}
									className="rounded border px-2 py-0.5 hover:bg-gray-100 disabled:opacity-40"
								>
									◀
								</button>
								<span className="tabular-nums text-gray-600">
									{shown.index + 1} / {shown.turns.length}
								</span>
								<button
									type="button"
									aria-label="Later decision"
									disabled={following}
									// Reaching the newest Turn follows again, so the next decision is shown as it commits.
									onClick={() =>
										setPinned(
											shown.index + 1 >= shown.turns.length - 1
												? null
												: shown.index + 1,
										)
									}
									className="rounded border px-2 py-0.5 hover:bg-gray-100 disabled:opacity-40"
								>
									▶
								</button>
								{!following && (
									<button
										type="button"
										onClick={() => setPinned(null)}
										className="rounded bg-gray-900 px-2 py-0.5 text-white hover:bg-gray-700"
									>
										Latest
									</button>
								)}
							</span>
						</div>
						<p className="text-lg font-semibold leading-snug">{sentence}</p>
						{first && (
							<p className="text-sm font-medium text-teal-800">
								→ {first.summary}
							</p>
						)}
						<p className="text-sm text-gray-600">
							{turn.cascade.length}{" "}
							{turn.cascade.length === 1 ? "consequence" : "consequences"}
							{shown.conversation
								? ` · ${JUDGE_COPY.callWith} ${actorName(shown.conversation.character, shown.world)}`
								: ""}
						</p>
						{turn.cascade.length > 0 && (
							<ol
								aria-label="Consequences"
								className="flex max-h-28 flex-col gap-0.5 overflow-y-auto text-sm text-gray-700"
							>
								{turn.cascade.map((event) => (
									<li
										key={event.id}
										style={{
											paddingLeft: `${Math.min(causalDepth(event, turn.cascade), 4) * 14}px`,
										}}
									>
										<span className="text-gray-400">
											{causalDepth(event, turn.cascade) > 0 ? "↳ " : "• "}
										</span>
										{event.summary}
									</li>
								))}
							</ol>
						)}
						{gone.length > 0 && (
							<p className="text-xs text-amber-800">
								{JUDGE_COPY.staleWorld}{" "}
								{gone.map((c) => describeChange(c, shown.world)).join("; ")}.
							</p>
						)}
					</>
				) : (
					<p className="text-sm text-gray-600">
						{history.isPending ? "Loading…" : JUDGE_COPY.empty}
					</p>
				)}
			</section>
			<div className="relative min-h-[26rem] flex-1">
				{world.isPending && (
					<p className="p-4 text-gray-500">{JUDGE_COPY.loadingWorld}</p>
				)}
				{world.isError && !shown && (
					<p className="p-4 text-red-700">
						Couldn't load the world: {world.error.message}
					</p>
				)}
				{graph && (
					<ClientWorldGraph
						nodes={graph.nodes}
						edges={graph.edges}
						bands={JUDGE_BANDS}
						highlighted={highlighted}
						// Zoom to the lit path so its labels are readable; with no decision, show the whole hotel.
						focus={focusIds}
						// With a decision selected, only its path keeps its labels.
						dimUnlit
						// Labels are small next to the default row gap: tight rows let the zoom make them readable.
						rowGap={30}
						columnGap={100}
					/>
				)}
			</div>
			<ul
				aria-label="Legend"
				className="flex flex-wrap gap-x-4 gap-y-1 border-t bg-white px-4 py-2 text-xs"
			>
				{JUDGE_LEGEND.map((item) => (
					<li key={item.label} className="flex items-center gap-1">
						<span
							className="inline-block h-3 w-3 rounded-full"
							style={{ background: item.color }}
						/>
						{item.label}
					</li>
				))}
				<li className="flex items-center gap-1 text-gray-600">
					{JUDGE_COPY.legendNote}
				</li>
			</ul>
		</div>
	);
}
