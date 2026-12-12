import type { BandSpec } from "#/components/graph/layout";
import type { WorldNode } from "#/components/graph/WorldGraph";
import type { TimelineStatus, WorldView } from "#/lib/api";
import { decisionImpact } from "#/showcase/decisionImpact";
import * as hotel from "#/showcase/hotel";
import * as pulse from "#/showcase/pulsemetrics";
import { DEFAULT_SCENARIO } from "#/showcase/scenarios";

export interface Showcase {
	play?: {
		title: string;
		intro: string;
		start: string;
	};
	judge: Record<keyof typeof hotel.JUDGE_COPY, string>;
	practiceLines?: readonly string[];
	clockUnit: string;
	clockDetail?: (status: TimelineStatus, world?: WorldView) => string;
	/** The clock read off the world, for a Scenario that keeps its own (the engine's minutes stay at 0). */
	clock?: (world?: WorldView) => { value: string; unit: string };
	/** A control that lets time pass, for a Scenario whose clock moves only when the Participant lets it. */
	advance?: { type: string; label: (world?: WorldView) => string };
	clockStep: number;
	facts?: (world?: WorldView) => [label: string, value: string][];
	rooms?: typeof hotel.roomStates;
	decisionImpact?: typeof decisionImpact;
	graph: typeof hotel.toGraph;
	graphBands: (nodes: WorldNode[], judge?: boolean) => BandSpec[];
	legend: (judge?: boolean) => readonly { label: string; color: string }[];
	describeAction: typeof hotel.describeAction;
	exchangeFocus: typeof hotel.exchangeFocus;
}

const generic: Showcase = {
	judge: {
		location: "",
		scenarioFallback: "Scenario",
		title: "",
		intro:
			"Play the scenario alongside its live graph. Each decision highlights the consequences it caused.",
		start: "Start scenario",
		scenarioPane: "Scenario",
		graphPane: "Live graph",
		empty: hotel.JUDGE_COPY.empty,
		loadingWorld: "Loading graph…",
		legendNote: hotel.JUDGE_COPY.legendNote,
		staleWorld: hotel.JUDGE_COPY.staleWorld,
		callWith: hotel.JUDGE_COPY.callWith,
	},
	clockUnit: "simulated minutes elapsed",
	clockStep: 1,
	graph: (world) => hotel.toGraph(world, { hotel: false }),
	graphBands: (nodes) =>
		[...new Set(nodes.map((node) => node.band))]
			.sort()
			.map((band, row) => ({ band, row })),
	legend: () => [],
	describeAction: hotel.describeRecordedAction,
	exchangeFocus: (call, offer, world) =>
		hotel.exchangeFocus(call, offer, world, false),
};

export const showcases: ReadonlyMap<string, Showcase> = new Map([
	[
		DEFAULT_SCENARIO,
		{
			play: hotel.PLAY_COPY,
			judge: hotel.JUDGE_COPY,
			practiceLines: hotel.PRACTICE_LINES,
			clockUnit: hotel.PLAY_COPY.clockUnit,
			clockDetail: hotel.hotelClock,
			clockStep: hotel.MINUTES_PER_TURN,
			facts: (world) => {
				const facts = world && hotel.keyFacts(world);
				const labels = hotel.PLAY_COPY.factLabels;
				return [
					[labels.budget, facts ? facts.budget.toLocaleString("en-US") : "–"],
					[labels.roomsOut, facts ? String(facts.roomsOut) : "–"],
					[labels.guestsStranded, facts ? String(facts.guestsStranded) : "–"],
				];
			},
			rooms: hotel.roomStates,
			decisionImpact,
			graph: hotel.toGraph,
			graphBands: (_nodes, judge) =>
				judge ? hotel.JUDGE_BANDS : hotel.HOTEL_BANDS,
			legend: (judge) => (judge ? hotel.JUDGE_LEGEND : hotel.HOTEL_LEGEND),
			describeAction: hotel.describeAction,
			exchangeFocus: hotel.exchangeFocus,
		},
	],
	[
		pulse.SCENARIO,
		{
			play: pulse.PLAY_COPY,
			judge: pulse.JUDGE_COPY,
			clockUnit: pulse.PLAY_COPY.clockUnit,
			clockDetail: (_status, world) => pulse.pulseDetail(world),
			clock: pulse.pulseClock,
			advance: { type: "advance_clock", label: pulse.advanceLabel },
			clockStep: 0,
			facts: pulse.keyFacts,
			graph: pulse.toGraph,
			graphBands: (_nodes, judge) =>
				judge ? pulse.PULSE_JUDGE_BANDS : pulse.PULSE_BANDS,
			legend: () => pulse.PULSE_LEGEND,
			describeAction: pulse.describeAction,
			exchangeFocus: (call, offer, world) =>
				hotel.exchangeFocus(call, offer, world, false),
		},
	],
]);

export function getShowcase(name: string) {
	return showcases.get(name) ?? generic;
}
