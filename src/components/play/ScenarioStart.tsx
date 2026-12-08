import { Link } from "@tanstack/react-router";
import type { useScenarioSession } from "#/components/scenarioSession";
import { Preflight } from "./Preflight";

export function ScenarioStart({
	mode,
	session,
}: {
	mode: "play" | "judge" | "dev";
	session: ReturnType<typeof useScenarioSession>;
}) {
	const { selection, showcase, start, waitingForCatalog } = session;
	const copy = mode === "judge" ? showcase.judge : showcase.play;
	const title = copy?.title || selection?.title;
	const button = (
		<button
			type="button"
			onClick={() => start.mutate(session.name)}
			disabled={start.isPending}
			className="self-start rounded bg-gray-900 px-5 py-2.5 text-white hover:bg-gray-700 disabled:opacity-50"
		>
			{start.isPending ? "Starting…" : copy?.start || "Start scenario"}
		</button>
	);
	return (
		<main className="mx-auto flex min-h-screen max-w-xl flex-col justify-center gap-5 p-5 sm:p-8">
			<Link to="/" className="self-start text-sm font-semibold underline">
				All scenarios
			</Link>
			{selection ? (
				<>
					<h1 className="text-3xl font-semibold">
						{title}
						{mode === "judge" && !copy?.title ? " · judge mode" : ""}
					</h1>
					<p className="text-gray-700">
						{mode === "judge" && !copy?.title
							? selection.description
							: copy?.intro || selection.description}
					</p>
					{mode === "judge" && !copy?.title && (
						<p className="text-gray-700">{copy?.intro}</p>
					)}
					{mode === "dev" ? (
						button
					) : (
						<Preflight practiceLines={showcase.practiceLines}>
							{button}
						</Preflight>
					)}
					{start.isError && (
						<p role="alert" className="text-red-700">
							{start.error.message}
						</p>
					)}
				</>
			) : (
				<output>
					{waitingForCatalog
						? "Loading scenario…"
						: "This scenario is unavailable."}
				</output>
			)}
		</main>
	);
}
