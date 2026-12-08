import { Link } from "@tanstack/react-router";
import { ArrowRight, Clock3, GitFork, RotateCw } from "lucide-react";
import { DEFAULT_SCENARIO, scenarioCards } from "#/showcase/scenarios";
import { useScenarioCatalog } from "./scenarioSession";

const linkStyle =
	"inline-flex min-h-11 items-center gap-2 rounded-md px-4 font-semibold focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-gray-900";

export function ScenarioHome() {
	const catalog = useScenarioCatalog();
	const cards = scenarioCards(catalog);
	const loading = catalog.isPending && catalog.errorUpdateCount === 0;
	const showRetry = catalog.isError || (catalog.isPending && !loading);

	return (
		<main className="mx-auto max-w-5xl px-5 py-12 sm:px-8 sm:py-20">
			<header className="max-w-2xl">
				<h1 className="text-4xl font-bold tracking-tight sm:text-7xl">
					Consequence
				</h1>
				<p className="mt-4 max-w-xl text-lg text-gray-700">
					A graph-native consequence engine. Make decisions in a live scenario,
					or follow how they ripple through the graph in judge mode.
				</p>
			</header>
			<section aria-labelledby="scenario-heading" className="mt-12">
				<h2 id="scenario-heading" className="mb-4 text-xl font-semibold">
					Choose a scenario
				</h2>
				{showRetry && (
					<div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-amber-700/30 bg-amber-50 px-4 py-3 text-sm text-amber-950">
						<output>
							{catalog.isFetching
								? "Retrying the scenario catalog…"
								: "Couldn't reach the scenario catalog."}
						</output>
						<button
							type="button"
							onClick={() => {
								if (!catalog.isFetching) void catalog.refetch();
							}}
							aria-disabled={catalog.isFetching}
							className={`${linkStyle} border border-amber-800/40 bg-white text-amber-950 hover:bg-amber-100 aria-disabled:opacity-60`}
						>
							<RotateCw size={15} aria-hidden="true" />
							{catalog.isFetching ? "Retrying…" : "Retry"}
						</button>
					</div>
				)}
				{loading && <output className="sr-only">Loading scenarios…</output>}
				<ul
					aria-busy={catalog.isPending || catalog.isFetching}
					className="grid gap-4 sm:grid-cols-2"
				>
					{catalog.isPending &&
						["first", "second"].map((slot) => (
							<li
								key={slot}
								aria-hidden="true"
								className="min-h-60 animate-pulse rounded-xl border border-gray-200 bg-gray-100/80 motion-reduce:animate-none"
							/>
						))}
					{cards.map(({ scenario, available }) => {
						const minutes = scenario.estimated_minutes;
						return (
							<li
								key={available ? scenario.name : "coming-soon"}
								className={`flex min-h-60 min-w-0 flex-col gap-5 rounded-xl border p-5 sm:p-6 ${scenario.flagship ? "border-teal-900/25 bg-teal-50/80" : "border-gray-300 bg-white/80"}`}
							>
								<div className="flex flex-wrap items-center justify-between gap-2 text-sm text-gray-700">
									{scenario.flagship && (
										<span className="font-semibold">Flagship scenario</span>
									)}
									{scenario.name === DEFAULT_SCENARIO && !scenario.flagship && (
										<span className="font-semibold">Quick demo</span>
									)}
									{minutes !== null && (
										<span className="inline-flex items-center gap-1.5">
											<Clock3 size={15} aria-hidden="true" />
											{Number.isInteger(minutes)
												? `About ${minutes} min`
												: `${Math.floor(minutes)}–${Math.ceil(minutes)} min`}
										</span>
									)}
								</div>
								<div className="flex-1">
									<h3 className="wrap-anywhere text-2xl font-semibold">
										{scenario.title}
									</h3>
									<p className="mt-2 text-gray-700">{scenario.description}</p>
								</div>
								{available ? (
									<div className="flex flex-wrap gap-2">
										<Link
											to="/play"
											search={{ scenario: scenario.name }}
											aria-label={`Play ${scenario.title}`}
											className={`${linkStyle} bg-gray-900 text-white hover:bg-gray-700`}
										>
											Play <ArrowRight size={16} aria-hidden="true" />
										</Link>
										<Link
											to="/judge"
											search={{ scenario: scenario.name }}
											aria-label={`Open ${scenario.title} in judge mode`}
											className={`${linkStyle} border border-gray-400 bg-white text-gray-900 hover:bg-gray-100`}
										>
											<GitFork size={16} aria-hidden="true" /> Judge mode
										</Link>
									</div>
								) : (
									<p className="flex min-h-11 items-center text-sm font-semibold text-teal-900">
										Coming soon
									</p>
								)}
							</li>
						);
					})}
				</ul>
			</section>
		</main>
	);
}
