import { createFileRoute, Link } from "@tanstack/react-router";

export const Route = createFileRoute("/")({ component: Home });

function Home() {
	return (
		<main className="p-8">
			<h1 className="text-xl font-semibold">Play screen coming soon</h1>
			<p className="mt-2">
				<Link to="/dev" className="underline">
					Open the developer view
				</Link>
			</p>
		</main>
	);
}
