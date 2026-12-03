import type { Score, TimelineStatus } from "#/lib/api";

/** The end of the shift: how it ended and the Score in plain words. No debrief. */
export function ShiftSummary({
	status,
	score,
	scoreFailed,
	onPlayAgain,
	playingAgain,
}: {
	status: TimelineStatus;
	score: Score | undefined;
	scoreFailed: boolean;
	onPlayAgain?: () => void;
	playingAgain?: boolean;
}) {
	return (
		<section
			aria-label="End of shift"
			className="rounded border bg-white p-4 sm:p-6"
		>
			<h2 className="text-xl font-semibold">Your shift is over</h2>
			{status.end_reason && (
				<p className="mt-1 text-gray-700">{status.end_reason}</p>
			)}
			{score ? (
				<>
					<p className="mt-4 text-lg">
						You scored{" "}
						<span className="font-semibold tabular-nums">{score.total}</span>{" "}
						out of <span className="tabular-nums">{score.max}</span>.
					</p>
					<ul className="mt-3 space-y-2">
						{score.lines.map((line) => (
							<li key={line.objective}>
								<span className="font-medium">{line.objective}</span>{" "}
								<span className="tabular-nums text-gray-700">
									{line.points} of {line.max}
								</span>
								<p className="text-gray-600">{line.explanation}</p>
							</li>
						))}
					</ul>
				</>
			) : scoreFailed ? (
				<p className="mt-4 text-red-700">The score couldn't be loaded.</p>
			) : (
				<p className="mt-4 text-gray-600">Adding up your score…</p>
			)}
			{onPlayAgain && (
				<button
					type="button"
					disabled={playingAgain}
					onClick={onPlayAgain}
					className="mt-5 rounded bg-gray-900 px-4 py-2 text-white hover:bg-gray-700 disabled:opacity-50"
				>
					{playingAgain ? "Starting…" : "Play again"}
				</button>
			)}
		</section>
	);
}
