import { useMutation } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { startRun } from "#/lib/api";
import { PlayView } from "./PlayView";

/** The play screen at `/`: the title, then the shift. The Timeline is in the URL so a reload keeps playing. */
export function PlayScreen({ timeline }: { timeline?: string }) {
	const navigate = useNavigate({ from: "/" });
	const start = useMutation({
		mutationFn: () => startRun(),
		onSuccess: (run) => navigate({ search: { timeline: run.timeline_id } }),
	});

	if (timeline)
		return (
			<main className="mx-auto max-w-5xl">
				{/* Keyed so a new shift starts with a clean screen. */}
				<PlayView
					key={timeline}
					timelineId={timeline}
					onPlayAgain={() => start.mutate()}
					playingAgain={start.isPending}
				/>
				{start.isError && (
					<p className="px-6 pb-6 text-red-700">
						Couldn't start a new shift: {start.error.message}
					</p>
				)}
			</main>
		);

	return (
		<main className="mx-auto flex min-h-screen max-w-xl flex-col justify-center gap-5 p-8">
			<h1 className="text-3xl font-semibold">The Linden Hotel</h1>
			<p className="text-gray-700">
				A pipe has burst above floor 2, and a VIP wedding party checks in within
				the hour. You're the trainee manager on duty. People will ring you with
				problems. Talk to them, and decide.
			</p>
			<button
				type="button"
				onClick={() => start.mutate()}
				disabled={start.isPending}
				className="self-start rounded bg-gray-900 px-5 py-2.5 text-white hover:bg-gray-700 disabled:opacity-50"
			>
				{start.isPending ? "Starting…" : "Start your shift"}
			</button>
			{start.isError && (
				<p className="text-red-700">Couldn't start: {start.error.message}</p>
			)}
		</main>
	);
}
