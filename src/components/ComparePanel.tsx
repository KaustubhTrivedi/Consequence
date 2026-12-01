import { useMemo, useState } from "react";
import {
	type Comparison,
	type DivergingEvent,
	type EntityDifference,
	PARTICIPANT,
	type Score,
	type TimelineNode,
} from "#/lib/api";

const signed = (n: number) => (n > 0 ? `+${n}` : String(n));
const tone = (n: number) =>
	n > 0 ? "text-green-700" : n < 0 ? "text-red-700" : "text-gray-500";

/** How many differing entities show before "Show all". */
const VISIBLE_ENTITIES = 8;

/** A differing entity, with the Score objectives its diverging Events earned or cost points for. */
interface RankedEntity {
	entity: EntityDifference;
	/** Objectives whose Score changed between the Timelines and whose Events touched this entity. */
	objectives: { objective: string; delta: number }[];
}

/**
 * Order the differing entities by Score impact: an entity that explains a Score difference comes
 * before one that doesn't, the bigger the difference the earlier. Ties fall back to how much
 * diverged around the entity, then its id, so the order is stable.
 */
function rankEntities(
	comparison: Comparison,
	scoreA: Score | undefined,
	scoreB: Score | undefined,
): RankedEntity[] {
	const deltas = new Map(
		comparison.score.lines.map((l) => [l.objective, l.delta]),
	);
	const ranked = comparison.entities.map((entity) => {
		const found = new Map<string, number>();
		for (const [score, events] of [
			[scoreA, entity.events_a],
			[scoreB, entity.events_b],
		] as const) {
			for (const line of score?.lines ?? []) {
				const delta = deltas.get(line.objective) ?? 0;
				if (delta !== 0 && line.evidence.some((id) => events.includes(id))) {
					found.set(line.objective, delta);
				}
			}
		}
		const objectives = [...found]
			.map(([objective, delta]) => ({ objective, delta }))
			.sort((x, y) => Math.abs(y.delta) - Math.abs(x.delta));
		return { entity, objectives };
	});
	const impact = (r: RankedEntity) =>
		r.objectives.reduce((sum, o) => sum + Math.abs(o.delta), 0);
	const spread = (r: RankedEntity) =>
		r.entity.events_a.length + r.entity.events_b.length;
	return ranked.sort(
		(x, y) =>
			impact(y) - impact(x) ||
			spread(y) - spread(x) ||
			x.entity.id.localeCompare(y.entity.id),
	);
}

/**
 * Timeline B against Timeline A: the Score difference first, then the entities that ended up
 * different (most Score-relevant first, details on demand) and the diverging Events behind them.
 * Clicking an Event highlights what it touched.
 */
export function ComparePanel({
	comparison,
	scoreA,
	scoreB,
	nameOf,
	entityName,
	selectedEventId,
	onSelectEvent,
	onClose,
}: {
	comparison: Comparison;
	/** Each Timeline's Score, for tying differing entities to the objectives they explain. */
	scoreA?: Score;
	scoreB?: Score;
	nameOf: (timelineId: string) => TimelineNode["name"];
	entityName: (id: string) => string;
	selectedEventId: string | null;
	onSelectEvent: (event: DivergingEvent | null) => void;
	onClose: () => void;
}) {
	const { score } = comparison;
	const a = nameOf(comparison.a);
	const b = nameOf(comparison.b);
	const side = { a, b } as const;
	const [showAll, setShowAll] = useState(false);
	const ranked = useMemo(
		() => rankEntities(comparison, scoreA, scoreB),
		[comparison, scoreA, scoreB],
	);
	const shown = showAll ? ranked : ranked.slice(0, VISIBLE_ENTITIES);
	const eventsById = useMemo(
		() =>
			new Map(
				[...comparison.events_a, ...comparison.events_b].map((e) => [e.id, e]),
			),
		[comparison],
	);
	const changed = [...score.lines]
		.filter((l) => l.delta !== 0)
		.sort((x, y) => Math.abs(y.delta) - Math.abs(x.delta));
	const unchanged = score.lines.filter((l) => l.delta === 0);

	const eventButton = (event: DivergingEvent) => (
		<button
			type="button"
			aria-pressed={event.id === selectedEventId}
			onClick={() => onSelectEvent(event.id === selectedEventId ? null : event)}
			className={`w-full rounded px-2 py-1 text-left hover:bg-amber-50 ${event.id === selectedEventId ? "bg-amber-100" : ""}`}
		>
			<span className="text-xs text-gray-500">
				Turn {event.turn}
				{event.actor !== PARTICIPANT && ` (${entityName(event.actor)})`}:{" "}
			</span>
			{event.summary}
		</button>
	);

	return (
		<section className="space-y-3 rounded border border-gray-300 bg-gray-50 p-3">
			<div className="flex items-start justify-between gap-2">
				<h2 className="font-semibold">
					{b} vs {a}
				</h2>
				<button
					type="button"
					onClick={onClose}
					className="text-xs text-blue-700 underline"
				>
					Close comparison
				</button>
			</div>

			<div>
				<p className={`text-2xl font-bold ${tone(score.delta)}`}>
					{signed(score.delta)}
					<span className="ml-2 text-sm font-normal text-gray-600">
						{b} {score.total_b} vs {a} {score.total_a} (of {score.max})
						{score.provisional && ", provisional"}
					</span>
				</p>
				<ul className="mt-1 space-y-0.5">
					{changed.map((line) => (
						<li key={line.objective} className="flex justify-between gap-2">
							<span>{line.objective}</span>
							<span className="font-mono">
								{line.a} → {line.b}{" "}
								<span className={tone(line.delta)}>({signed(line.delta)})</span>
							</span>
						</li>
					))}
				</ul>
				{unchanged.length > 0 && (
					<p className="mt-1 text-xs text-gray-500">
						No change: {unchanged.map((l) => l.objective).join(", ")}
					</p>
				)}
			</div>

			<div>
				<h3 className="mb-1 font-medium">
					What ended up different
					<span className="ml-2 text-xs font-normal text-gray-500">
						{ranked.length} {ranked.length === 1 ? "entity" : "entities"},
						shared up to turn {comparison.shared_turn}
					</span>
				</h3>
				{ranked.length === 0 && (
					<p className="text-gray-500">The two worlds ended identical.</p>
				)}
				<ul className="divide-y divide-gray-200 rounded border border-gray-200 bg-white">
					{shown.map(({ entity: e, objectives }) => {
						const changes = e.properties.length + e.relationships.length;
						const events = [...e.events_a, ...e.events_b]
							.map((id) => eventsById.get(id))
							.filter((x): x is DivergingEvent => x !== undefined);
						return (
							<li key={e.id}>
								<details className="group">
									<summary className="flex cursor-pointer list-none items-center gap-2 px-2 py-1 hover:bg-amber-50 [&::-webkit-details-marker]:hidden">
										<span
											aria-hidden="true"
											className="text-xs text-gray-400 group-open:rotate-90"
										>
											▸
										</span>
										<span className="min-w-0 flex-1 truncate font-medium">
											{entityName(e.id)}
										</span>
										{objectives.slice(0, 2).map((o) => (
											<span
												key={o.objective}
												title={`${o.objective} ${signed(o.delta)}`}
												className={`shrink-0 rounded px-1 text-xs ${o.delta > 0 ? "bg-green-100 text-green-800" : "bg-red-100 text-red-800"}`}
											>
												<span aria-hidden="true">
													{o.objective.split(" ")[0]}{" "}
												</span>
												<span className="sr-only">{o.objective} </span>
												{signed(o.delta)}
											</span>
										))}
										<span className="shrink-0 text-xs text-gray-500">
											{changes} {changes === 1 ? "change" : "changes"}
										</span>
									</summary>
									<div className="space-y-1 border-t border-gray-100 bg-gray-50 px-2 py-1">
										{objectives.length > 0 && (
											<p className="text-xs text-gray-600">
												Explains{" "}
												{objectives
													.map((o) => `${o.objective} (${signed(o.delta)})`)
													.join(", ")}
											</p>
										)}
										<ul className="text-xs text-gray-700">
											{e.properties.map((p) => (
												<li key={p.property}>
													{p.property.replaceAll("_", " ")}:{" "}
													{JSON.stringify(p.a)} ({a}) vs {JSON.stringify(p.b)} (
													{b})
												</li>
											))}
											{e.relationships.map((r) => (
												<li key={`${r.only_in}-${r.id}`}>
													{entityName(r.source)}{" "}
													{r.type.replaceAll("_", " ").toLowerCase()}{" "}
													{entityName(r.target)}: only in {side[r.only_in]}
												</li>
											))}
										</ul>
										{events.length > 0 && (
											<ul>
												{events.map((event) => (
													<li key={event.id}>{eventButton(event)}</li>
												))}
											</ul>
										)}
									</div>
								</details>
							</li>
						);
					})}
				</ul>
				{ranked.length > VISIBLE_ENTITIES && (
					<button
						type="button"
						aria-expanded={showAll}
						onClick={() => setShowAll(!showAll)}
						className="mt-1 text-xs text-blue-700 underline"
					>
						{showAll
							? "Show fewer"
							: `Show ${ranked.length - VISIBLE_ENTITIES} more`}
					</button>
				)}
				{ranked.some((r) => r.objectives.length > 0) && (
					<p className="mt-1 text-xs text-gray-500">
						Most Score-relevant first. A badge names an Objective whose change
						this entity's diverging Events count toward, with that Objective's
						whole change; badges don't add up to the Score difference.
					</p>
				)}
			</div>

			<details>
				<summary className="cursor-pointer font-medium">
					What caused it
					<span className="ml-2 text-xs font-normal text-gray-500">
						{comparison.events_a.length} Events in {a},{" "}
						{comparison.events_b.length} in {b}
					</span>
				</summary>
				{(
					[
						[a, comparison.events_a],
						[b, comparison.events_b],
					] as const
				).map(([name, events]) => (
					<div key={name} className="mt-2">
						<p className="text-xs uppercase tracking-wide text-gray-500">
							In {name}, after turn {comparison.shared_turn}
						</p>
						{events.length === 0 && (
							<p className="text-xs text-gray-500">Nothing different.</p>
						)}
						<ul>
							{events.map((event) => (
								<li key={event.id}>{eventButton(event)}</li>
							))}
						</ul>
					</div>
				))}
			</details>
		</section>
	);
}
