// "What changed": right after a decision commits, what it did and which numbers moved, before and after.
// It stays until the next decision or until dismissed. It sits beside the call, never over it.

import { X } from "lucide-react";
import { type RefObject, useEffect, useMemo, useRef, useState } from "react";
import type { History, WorldView } from "#/lib/api";
import {
	type Behind,
	type decisionImpact,
	IMPACT_COPY,
	type DecisionImpact as Impact,
	type ImpactLine,
	isQuiet,
	MAX_PEOPLE_LINES,
} from "#/showcase/decisionImpact";

export function DecisionImpact({
	readImpact,
	actionId,
	history,
	world,
	unavailable,
	onBehind,
	focusAfterDismiss,
}: {
	/** The decision that just committed, or null before the first one. */
	readImpact: typeof decisionImpact;
	actionId: string | null;
	history: History | undefined;
	world: WorldView | undefined;
	/** The history or world couldn't be loaded. */
	unavailable: boolean;
	/** Asked to fetch a snapshot again when it is out of step with the other. */
	onBehind: (behind: Behind[]) => void;
	/**
	 * Where focus goes when the summary is dismissed: the open call's own focus target inside it when there is
	 * one, otherwise this element itself (give it tabIndex -1).
	 */
	focusAfterDismiss: RefObject<HTMLElement | null>;
}) {
	const reading = useMemo(
		() =>
			actionId && history && world
				? readImpact(actionId, history, world)
				: null,
		[readImpact, actionId, history, world],
	);
	// Each new pair of snapshots that is still out of step asks once for the one behind to be fetched again.
	const askAgain = useRef(onBehind);
	askAgain.current = onBehind;
	useEffect(() => {
		if (reading && !reading.ready) askAgain.current(reading.behind);
	}, [reading]);

	// A result the world's Turn number confirms can't change afterwards: it is kept, so a later refetch can't
	// blank it or have it announced again. An unconfirmed one follows the data until it is confirmed.
	const [kept, setKept] = useState<{ id: string; impact: Impact } | null>(null);
	if (actionId && reading?.ready && reading.verified && kept?.id !== actionId)
		setKept({ id: actionId, impact: reading.impact });
	const impact =
		actionId && kept?.id === actionId
			? kept.impact
			: reading?.ready
				? reading.impact
				: null;

	const [dismissed, setDismissed] = useState<string | null>(null);
	const open = actionId !== null && dismissed !== actionId;

	const dismiss = () => {
		setDismissed(actionId);
		// The dismiss button is about to go: focus moves to the call (or the play column), not to the page.
		const area = focusAfterDismiss.current;
		const call = area?.querySelector<HTMLElement>('section[tabindex="-1"]');
		(call ?? area)?.focus();
	};

	return (
		<section
			aria-label={open ? IMPACT_COPY.title : undefined}
			className={
				open
					? "relative overflow-hidden rounded border border-gray-300 bg-white px-3 py-2"
					: // Out of the layout but still in the accessibility tree, so the live region is ready.
						"sr-only"
			}
		>
			{/* The one live region, always mounted: the waiting line, then the summary, each heard once. */}
			{/* biome-ignore lint/a11y/useSemanticElements: <output> allows only phrasing content, and the summary holds a heading and a list */}
			<div role="status" aria-live="polite">
				{open &&
					(impact ? (
						<div key={actionId} className="impact-flash -mx-3 -my-2 px-3 py-2">
							<ImpactBody impact={impact} />
						</div>
					) : (
						<p className="pr-7 text-gray-600">
							{unavailable ? IMPACT_COPY.unavailable : IMPACT_COPY.pending}
						</p>
					))}
			</div>
			{open && (
				<button
					type="button"
					onClick={dismiss}
					aria-label={IMPACT_COPY.dismiss}
					className="absolute top-1.5 right-1.5 rounded p-1 text-gray-600 hover:bg-gray-100 hover:text-gray-900"
				>
					<X aria-hidden="true" size={16} />
				</button>
			)}
		</section>
	);
}

function ImpactBody({ impact }: { impact: Impact }) {
	const people = impact.people.slice(0, MAX_PEOPLE_LINES);
	const more = impact.people.length - people.length;
	return (
		<>
			<h2 className="pr-7 text-xs font-semibold uppercase tracking-wide text-gray-600">
				{IMPACT_COPY.title}
			</h2>
			{isQuiet(impact) ? (
				<p className="mt-1 text-gray-700">{IMPACT_COPY.quiet}</p>
			) : (
				<>
					{impact.happened && (
						<p className="mt-1 wrap-anywhere">
							<span className="font-medium">{IMPACT_COPY.happened}</span>{" "}
							{impact.happened}
						</p>
					)}
					{impact.facts.length + people.length > 0 && (
						<ul className="mt-1 space-y-0.5">
							{[...impact.facts, ...people].map((line) => (
								<Delta key={line.id} line={line} />
							))}
							{more > 0 && (
								<li className="text-gray-600">
									and {more} more {more === 1 ? "person" : "people"}
								</li>
							)}
						</ul>
					)}
				</>
			)}
		</>
	);
}

/** "Budget 5,000 → 3,800 (−1,200)": the change in words and numbers, never by colour alone. */
function Delta({ line }: { line: ImpactLine }) {
	return (
		<li className="wrap-anywhere text-gray-900">
			{line.label}{" "}
			<span className="tabular-nums">
				{line.from} <span aria-hidden="true">→</span>
				<span className="sr-only">to</span> {line.to}{" "}
				<span className="font-semibold">({line.change})</span>
			</span>
		</li>
	);
}
