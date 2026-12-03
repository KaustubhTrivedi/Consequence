// Deterministic world-graph layout: each band is a row, and nodes within a
// band are spaced by sorted id and centred. Positions depend only on the set
// of node ids and their bands, so changing highlights or properties never
// moves anything. Adding or removing a node in a band re-centres that band.

export interface LayoutNode {
	id: string;
	band: string;
}

export interface BandSpec {
	band: string;
	/** Row in the layout grid, top (0) to bottom. */
	row: number;
}

interface Point {
	x: number;
	y: number;
}

const COLUMN_GAP = 120;
const ROW_GAP = 160;

export function computeLayout(
	nodes: LayoutNode[],
	bands: BandSpec[],
	rowGap = ROW_GAP,
	columnGap = COLUMN_GAP,
): Map<string, Point> {
	const rowOf = new Map(bands.map((b) => [b.band, b.row]));
	const byBand = new Map<string, string[]>();
	for (const node of nodes) {
		if (!rowOf.has(node.band)) {
			throw new Error(`node ${node.id} has unknown band "${node.band}"`);
		}
		const ids = byBand.get(node.band) ?? [];
		ids.push(node.id);
		byBand.set(node.band, ids);
	}

	const positions = new Map<string, Point>();
	for (const [band, ids] of byBand) {
		const row = rowOf.get(band) as number;
		const sorted = [...ids].sort();
		const width = (sorted.length - 1) * columnGap;
		sorted.forEach((id, i) => {
			positions.set(id, { x: i * columnGap - width / 2, y: -row * rowGap });
		});
	}
	return positions;
}
