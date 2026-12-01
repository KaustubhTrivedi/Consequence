import {
	type Comparison,
	type DivergingEvent,
	PARTICIPANT,
	type TimelineNode,
} from "#/lib/api";

const signed = (n: number) => (n > 0 ? `+${n}` : String(n));
const tone = (n: number) =>
	n > 0 ? "text-green-700" : n < 0 ? "text-red-700" : "text-gray-500";

/**
 * Timeline B against Timeline A: the Score difference first, then the entities that ended up
 * different and the diverging Events behind them. Clicking an Event highlights what it touched.
 */
export function ComparePanel({
	comparison,
	nameOf,
	entityName,
	selectedEventId,
	onSelectEvent,
	onClose,
}: {
	comparison: Comparison;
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
	return (
		<section className="space-y-4 rounded border border-gray-300 bg-gray-50 p-3">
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
				<ul className="mt-2 space-y-1">
					{score.lines.map((line) => (
						<li key={line.objective} className="flex justify-between gap-2">
							<span>{line.objective}</span>
							<span className="font-mono">
								{line.a} → {line.b}{" "}
								<span className={tone(line.delta)}>({signed(line.delta)})</span>
							</span>
						</li>
					))}
				</ul>
			</div>

			<div>
				<h3 className="mb-1 font-medium">
					What ended up different
					<span className="ml-2 text-xs font-normal text-gray-500">
						shared up to turn {comparison.shared_turn}
					</span>
				</h3>
				{comparison.entities.length === 0 && (
					<p className="text-gray-500">The two worlds ended identical.</p>
				)}
				<ul className="space-y-2">
					{comparison.entities.map((e) => (
						<li key={e.id}>
							<p className="font-medium">{entityName(e.id)}</p>
							<ul className="text-xs text-gray-700">
								{e.properties.map((p) => (
									<li key={p.property}>
										{p.property.replaceAll("_", " ")}: {JSON.stringify(p.a)} (
										{a}) vs {JSON.stringify(p.b)} ({b})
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
						</li>
					))}
				</ul>
			</div>

			<div>
				<h3 className="mb-1 font-medium">What caused it</h3>
				{(
					[
						[a, comparison.events_a],
						[b, comparison.events_b],
					] as const
				).map(([name, events]) => (
					<div key={name} className="mb-2">
						<p className="text-xs uppercase tracking-wide text-gray-500">
							In {name}, after turn {comparison.shared_turn}
						</p>
						{events.length === 0 && (
							<p className="text-xs text-gray-500">Nothing different.</p>
						)}
						<ul>
							{events.map((event) => (
								<li key={event.id}>
									<button
										type="button"
										aria-pressed={event.id === selectedEventId}
										onClick={() =>
											onSelectEvent(event.id === selectedEventId ? null : event)
										}
										className={`w-full rounded px-2 py-1 text-left hover:bg-amber-50 ${event.id === selectedEventId ? "bg-amber-100" : ""}`}
									>
										<span className="text-xs text-gray-500">
											Turn {event.turn}
											{event.actor !== PARTICIPANT &&
												` (${entityName(event.actor)})`}
											:{" "}
										</span>
										{event.summary}
									</button>
								</li>
							))}
						</ul>
					</div>
				))}
			</div>
		</section>
	);
}
