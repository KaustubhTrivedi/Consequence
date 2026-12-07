import { useEffect, useState, useSyncExternalStore } from "react";

const MOTION_QUERY = "(prefers-reduced-motion: reduce)";
const STAGE_MS = 1_150;

function subscribeToMotion(onChange: () => void) {
	const media = window.matchMedia(MOTION_QUERY);
	media.addEventListener("change", onChange);
	return () => media.removeEventListener("change", onChange);
}

function reducedMotion() {
	return window.matchMedia(MOTION_QUERY).matches;
}

export function useCascadePlayback(turnId: string | null, stageCount: number) {
	const reduced = useSyncExternalStore(
		subscribeToMotion,
		reducedMotion,
		() => false,
	);
	const [playback, setPlayback] = useState<{
		turnId: string | null;
		reduced: boolean;
		index: number | null;
		auto: boolean;
	}>({
		turnId,
		reduced,
		index: reduced ? null : 0,
		auto: !reduced,
	});
	if (playback.turnId !== turnId || playback.reduced !== reduced) {
		// A new Turn starts fresh. A motion preference change stops any current playback.
		const auto = playback.turnId !== turnId && !reduced;
		setPlayback({ turnId, reduced, index: auto ? 0 : null, auto });
	}
	const last = Math.max(0, stageCount - 1);
	const active = Math.min(playback.index ?? last, last);

	useEffect(() => {
		if (reduced || !playback.auto || active >= last) return;
		const timer = setTimeout(() => {
			setPlayback((current) =>
				current === playback ? { ...current, index: active + 1 } : current,
			);
		}, STAGE_MS);
		return () => clearTimeout(timer);
	}, [active, last, playback, reduced]);

	return {
		active,
		atEnd: active === last,
		reducedMotion: reduced,
		replay: () => setPlayback({ turnId, reduced, index: 0, auto: !reduced }),
		next: () =>
			setPlayback({
				turnId,
				reduced,
				index: Math.min(active + 1, last),
				auto: false,
			}),
		showAll: () => setPlayback({ turnId, reduced, index: null, auto: false }),
	};
}
