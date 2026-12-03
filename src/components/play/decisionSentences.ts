// The decisions' own sentences (what the trainee heard), kept for the tab's session so a reload doesn't swap
// them for the dry fallback wording. The play screen writes them; judge mode reads the same copy.

/** Where one shift's sentences, by Action id, are kept. */
export const decisionsStoreKey = (timelineId: string) =>
	`consequence:decisions:${timelineId}`;

/** The saved sentences for this shift, or none when nothing was saved or storage is blocked. */
export function readSavedSentences(timelineId: string): Record<string, string> {
	try {
		const saved = sessionStorage.getItem(decisionsStoreKey(timelineId));
		return saved ? JSON.parse(saved) : {};
	} catch {
		return {};
	}
}
