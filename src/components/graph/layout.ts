// Deterministic world-graph layout. Positions depend only on each node's
// `band` and its order within that band, so they never move between Turns.

export type Band = string;

export interface LayoutNode {
	id: string;
	band: Band;
}

export interface BandSpec {
	band: Band;
	/** Row in the layout grid, top (0) to bottom. */
	row: number;
}

export interface Point {
	x: number;
	y: number;
}

const COLUMN_GAP = 120;
const ROW_GAP = 160;

export function computeLayout(
	nodes: LayoutNode[],
	bands: BandSpec[],
): Map<string, Point> {
	const rowOf = new Map(bands.map((b) => [b.band, b.row]));
	const byBand = new Map<Band, string[]>();
	for (const node of nodes) {
		const ids = byBand.get(node.band) ?? [];
		ids.push(node.id);
		byBand.set(node.band, ids);
	}

	const positions = new Map<string, Point>();
	for (const [band, ids] of byBand) {
		const row = rowOf.get(band) ?? bands.length;
		const sorted = [...ids].sort();
		const width = (sorted.length - 1) * COLUMN_GAP;
		sorted.forEach((id, i) => {
			positions.set(id, { x: i * COLUMN_GAP - width / 2, y: -row * ROW_GAP });
		});
	}
	return positions;
}
