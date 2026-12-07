import type { History, WorldView } from "#/lib/api";

/** A world and its history must describe the same committed Turn. */
export function matchJudgeSnapshot(
	timelineId: string,
	world: WorldView | undefined,
	history: History | undefined,
) {
	if (
		world?.timeline_id !== timelineId ||
		history?.timeline_id !== timelineId ||
		world.turn !== (history.turns.at(-1)?.number ?? 0)
	) {
		return null;
	}
	return { world, turns: history.turns };
}

export function snapshotRetryTarget(
	worldTurn: number | undefined,
	historyTurn: number | undefined,
	attempts: number,
) {
	if (attempts >= 10) return null;
	if (
		worldTurn === undefined ||
		historyTurn === undefined ||
		worldTurn === historyTurn
	)
		return "both";
	return worldTurn < historyTurn ? "world" : "history";
}
