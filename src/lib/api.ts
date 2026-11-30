// Client for the Consequence HTTP API. Types mirror the engine's views.

import { env } from "#/env";

export type PropValue = string | number | boolean | null | PropValue[];

export interface EntityView {
	id: string;
	label: string;
	props: Record<string, PropValue>;
}

export interface RelationshipView {
	id: string;
	type: string;
	source: string;
	target: string;
}

export interface WorldView {
	timeline_id: string;
	entities: EntityView[];
	relationships: RelationshipView[];
}

export interface RunStarted {
	run_id: string;
	timeline_id: string;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
	// Only requests with a body declare JSON, so plain GETs skip the CORS preflight.
	const headers: HeadersInit = init?.body
		? { "Content-Type": "application/json" }
		: {};
	const response = await fetch(`${env.VITE_API_URL}${path}`, {
		...init,
		headers,
	});
	if (!response.ok) {
		throw new Error(
			`${init?.method ?? "GET"} ${path} failed: ${response.status}`,
		);
	}
	return response.json() as Promise<T>;
}

export function startRun(seed = 1): Promise<RunStarted> {
	return request("/runs", { method: "POST", body: JSON.stringify({ seed }) });
}

export function fetchWorld(timelineId: string): Promise<WorldView> {
	return request(`/timelines/${encodeURIComponent(timelineId)}/world`);
}
