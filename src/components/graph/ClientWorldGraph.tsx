import { ClientOnly } from "@tanstack/react-router";
import { lazy, Suspense } from "react";
import type { WorldGraphProps } from "./WorldGraph";

const WorldGraph = lazy(() => import("./WorldGraph"));

const placeholder = (
	<div className="flex h-full items-center justify-center text-sm text-gray-500">
		Loading graph…
	</div>
);

/** The world graph, rendered only in the browser (reagraph needs WebGL). */
export function ClientWorldGraph(props: WorldGraphProps) {
	return (
		<ClientOnly fallback={placeholder}>
			<Suspense fallback={placeholder}>
				<WorldGraph {...props} />
			</Suspense>
		</ClientOnly>
	);
}
