// What one decision changed, in the play screen's words: the first material effect of its Turn and the
// numbers it moved, before and after. Read from the Turn's recorded changes and the Timeline's world as it
// is now, so no extra API call is needed: the world before the Turn is the world now with the Turn's (and
// any later Turns') changes undone.

import type {
	AppliedChange,
	History,
	PropValue,
	RelationshipView,
	TurnRecord,
	WorldView,
} from "#/lib/api";
import { firstMaterialEffect, keyFacts, roomStates } from "#/showcase/hotel";

/** One number the decision moved. `from`, `to` and `change` are formatted for reading ("5,000", "−1,200"). */
export interface ImpactLine {
	/** Stable key: the fact's name, or the entity and property. */
	id: string;
	label: string;
	before: number;
	after: number;
	from: string;
	to: string;
	/** Signed difference with a real minus sign, so it is read out as "minus" rather than "dash". */
	change: string;
}

export interface DecisionImpact {
	/** The Turn the decision took. */
	turn: number;
	/** The summary of its first material effect, or null when all it did was move the clock on. */
	happened: string | null;
	/** Hotel-wide facts that moved. */
	facts: ImpactLine[];
	/** People whose satisfaction (guests) or fatigue (staff) moved. */
	people: ImpactLine[];
}

/** Which of the two separately fetched snapshots is out of date, so it can be fetched again. */
export type Behind = "world" | "history";

/**
 * Where working out a decision's impact stands. Not ready while the history and world don't describe the
 * same moment; `behind` names the snapshot to fetch again. `verified` is true when the world said which Turn
 * it shows and that Turn is the history's last, so the result can't change later; without that the result
 * rests on the world showing the last Turn's changes, and may be corrected by a later fetch.
 */
export type ImpactReading =
	| { ready: true; impact: DecisionImpact; verified: boolean }
	| { ready: false; behind: Behind[] };

/**
 * The Turn the world view shows (0 before any), when the API sends it. Read loosely so this works both
 * before and after `WorldView` declares the field.
 */
export function worldTurn(world: WorldView): number | undefined {
	const turn = (world as { turn?: unknown }).turn;
	return typeof turn === "number" ? turn : undefined;
}

/**
 * The impact of the decision with this Action id, once the history and the world describe the same moment:
 * the same Timeline, the history holding the decision's Turn, and the world showing the history's last
 * Turn (by its Turn number when the world says it; otherwise by showing that Turn's changes).
 */
export function decisionImpact(
	actionId: string,
	history: Pick<History, "timeline_id" | "turns">,
	world: WorldView,
): ImpactReading {
	if (history.timeline_id !== world.timeline_id)
		return { ready: false, behind: ["history", "world"] };
	const { turns } = history;
	const index = turns.findIndex((t) => t.action.id === actionId);
	const last = turns.length > 0 ? turns[turns.length - 1].number : 0;
	const shown = worldTurn(world);
	if (shown !== undefined && shown > last)
		return { ready: false, behind: ["history"] };
	if (index === -1) return { ready: false, behind: ["history"] };
	if (shown !== undefined && shown < last)
		return { ready: false, behind: ["world"] };
	if (shown === undefined && !worldReflects(world, turns[turns.length - 1]))
		return { ready: false, behind: ["world"] };

	const turn = turns[index];
	let after = world;
	for (const later of turns.slice(index + 1).reverse())
		after = undoTurn(after, later);
	const before = undoTurn(after, turn);

	const effect = firstMaterialEffect(turn.cascade);
	return {
		ready: true,
		verified: shown !== undefined,
		impact: {
			turn: turn.number,
			happened:
				effect && effect.type !== CLOCK_ADVANCED ? effect.summary : null,
			facts: factLines(before, after),
			people: peopleLines(turn, after),
		},
	};
}

/** True when the impact has nothing to show beyond the clock moving on. */
export function isQuiet(impact: DecisionImpact): boolean {
	return (
		impact.happened === null &&
		impact.facts.length === 0 &&
		impact.people.length === 0
	);
}

/** "−1,200" or "+5": the sign always written out, with a real minus sign. */
export function signed(delta: number): string {
	const size = Math.abs(delta).toLocaleString("en-US");
	return delta < 0 ? `−${size}` : `+${size}`;
}

/** The engine's Event type for the clock moving on at the end of every Turn. */
const CLOCK_ADVANCED = "clock_advanced";

/** The play screen's words for what moved. Hotel words stay here, out of the components. */
export const IMPACT_COPY = {
	title: "What changed",
	happened: "What happened:",
	quiet: "No visible change yet. The clock moved on.",
	pending: "Working out what changed…",
	unavailable: "What changed couldn't be loaded.",
	dismiss: "Dismiss what changed",
	facts: {
		budget: "Budget",
		reputation: "Reputation",
		roomsOut: "Rooms out of service",
		roomsFree: "Rooms free to offer",
		guestsStranded: "Guests stranded",
	},
	/** Per entity label, the property whose change says how a person is doing, and how to name it. */
	people: {
		Guest: { property: "satisfaction", word: "satisfaction" },
		Staff: { property: "fatigue", word: "fatigue" },
	} as Record<string, { property: string; word: string }>,
} as const;

/** Most people lines shown; a Cascade can touch every guest at once. */
export const MAX_PEOPLE_LINES = 4;

function line(
	id: string,
	label: string,
	before: number,
	after: number,
): ImpactLine {
	return {
		id,
		label,
		before,
		after,
		from: before.toLocaleString("en-US"),
		to: after.toLocaleString("en-US"),
		change: signed(after - before),
	};
}

function hotelNumbers(world: WorldView): Record<string, number> {
	const facts = keyFacts(world);
	const hotel = world.entities.find((e) => e.label === "Hotel");
	const reputation = hotel?.props.reputation;
	return {
		budget: facts.budget,
		...(typeof reputation === "number" ? { reputation } : {}),
		roomsOut: facts.roomsOut,
		roomsFree: roomStates(world).filter(
			(r) =>
				!r.outOfService && r.guests.length === 0 && r.reservedFor.length === 0,
		).length,
		guestsStranded: facts.guestsStranded,
	};
}

function factLines(before: WorldView, after: WorldView): ImpactLine[] {
	const was = hotelNumbers(before);
	const now = hotelNumbers(after);
	return (
		Object.entries(IMPACT_COPY.facts) as [
			keyof typeof IMPACT_COPY.facts,
			string,
		][]
	)
		.filter(
			([key]) =>
				was[key] !== undefined &&
				now[key] !== undefined &&
				was[key] !== now[key],
		)
		.map(([key, label]) => line(key, label, was[key], now[key]));
}

/** Each person's first recorded value and last, over the Turn's changes, in order of first change. */
function peopleLines(turn: TurnRecord, world: WorldView): ImpactLine[] {
	const byId = new Map(world.entities.map((e) => [e.id, e]));
	const moved = new Map<
		string,
		{ label: string; before: number; after: number }
	>();
	for (const change of changesOf(turn)) {
		if (change.kind !== "set") continue;
		const entity = byId.get(change.entity);
		if (!entity) continue;
		const watched = IMPACT_COPY.people[entity.label];
		if (!watched || watched.property !== change.property) continue;
		if (typeof change.before !== "number" || typeof change.after !== "number")
			continue;
		const name =
			typeof entity.props.name === "string" ? entity.props.name : entity.id;
		const key = `${entity.id}:${change.property}`;
		const seen = moved.get(key);
		moved.set(key, {
			label: `${name} ${watched.word}`,
			before: seen ? seen.before : change.before,
			after: change.after,
		});
	}
	return [...moved.entries()]
		.filter(([, m]) => m.before !== m.after)
		.map(([key, m]) => line(key, m.label, m.before, m.after));
}

function changesOf(turn: Pick<TurnRecord, "cascade">): AppliedChange[] {
	return turn.cascade.flatMap((e) => e.changes);
}

const same = (a: PropValue | undefined, b: PropValue | undefined) =>
	JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

const linkKey = (type: string, source: string, target: PropValue | undefined) =>
	`${type}|${source}|${String(target)}`;

/**
 * Whether the world shows the end state of this Turn's changes. False while the world was fetched before the
 * Turn committed, so its "before" would be worked out from the wrong starting point.
 */
export function worldReflects(
	world: WorldView,
	turn: Pick<TurnRecord, "cascade"> | undefined,
): boolean {
	if (!turn) return true;
	const props = new Map<
		string,
		{ entity: string; property: string; value: PropValue | undefined }
	>();
	const links = new Map<string, boolean>();
	for (const c of changesOf(turn)) {
		if (c.kind === "set")
			props.set(`${c.entity}:${c.property}`, {
				entity: c.entity,
				property: c.property,
				value: c.after,
			});
		else if (c.kind === "link")
			links.set(linkKey(c.property, c.entity, c.after), true);
		else if (c.kind === "unlink")
			links.set(linkKey(c.property, c.entity, c.before), false);
	}
	const entities = new Map(world.entities.map((e) => [e.id, e]));
	for (const { entity, property, value } of props.values()) {
		const now = entities.get(entity);
		if (now && !same(now.props[property], value)) return false;
	}
	const present = new Set(
		world.relationships.map((r) => linkKey(r.type, r.source, r.target)),
	);
	for (const [key, linked] of links)
		if (present.has(key) !== linked) return false;
	return true;
}

/** The world as it was before this Turn: its changes undone, last first. */
export function undoTurn(
	world: WorldView,
	turn: Pick<TurnRecord, "cascade">,
): WorldView {
	const entities = world.entities.map((e) => ({ ...e, props: { ...e.props } }));
	const byId = new Map(entities.map((e) => [e.id, e]));
	let relationships: RelationshipView[] = [...world.relationships];
	const created = new Set<string>();
	for (const c of changesOf(turn).reverse()) {
		if (c.kind === "create") {
			created.add(c.entity);
		} else if (c.kind === "set") {
			const entity = byId.get(c.entity);
			if (!entity) continue;
			if (c.before === undefined || c.before === null)
				delete entity.props[c.property];
			else entity.props[c.property] = c.before;
		} else if (c.kind === "link") {
			// The link's own relationship when the world still has its id, otherwise one with the same ends
			// (a Branch's copy of the world gives its relationships new ids).
			const key = linkKey(c.property, c.entity, c.after);
			let at = relationships.findIndex((r) => r.id === c.relationship_id);
			if (at === -1)
				at = relationships.findIndex(
					(r) => linkKey(r.type, r.source, r.target) === key,
				);
			if (at !== -1) relationships = relationships.filter((_, i) => i !== at);
		} else if (typeof c.before === "string") {
			relationships.push({
				id: c.relationship_id ?? `undone:${c.property}:${c.entity}:${c.before}`,
				type: c.property,
				source: c.entity,
				target: c.before,
			});
		}
	}
	return {
		...world,
		entities: entities.filter((e) => !created.has(e.id)),
		relationships,
	};
}
