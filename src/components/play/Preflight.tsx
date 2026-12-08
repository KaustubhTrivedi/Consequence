// The technical pre-flight on the start screens (play at `/play`, judge at `/judge`): can the server be reached,
// is voice on, is there a live model or only the script, and does the microphone pick the trainee up.
// Nothing here blocks the start button: each degraded mode has a fallback, which is spelled out next to it.

import { useQuery } from "@tanstack/react-query";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { type Capabilities, fetchCapabilities } from "#/lib/api";
import { testMicrophoneLevel } from "#/lib/speech";
import { PREFLIGHT_COPY as COPY } from "./preflightCopy";

type Status = keyof typeof COPY.status;

type Mic =
	| { phase: "idle" }
	| { phase: "listening"; level: number }
	| { phase: "heard" }
	| { phase: "silent" }
	| { phase: "failed"; message: string };

// Peak raw RMS below this is (near) silence: muted, too far away, or the wrong input. Quiet speech is ~0.01+.
const heardRms = 0.005;
// A capabilities check that hangs this long counts as a failure, so the screen never sits on "Checking".
const capabilitiesTimeoutMs = 5_000;

function fetchCapabilitiesWithin(signal: AbortSignal) {
	const deadline = new AbortController();
	const timer = window.setTimeout(
		() =>
			deadline.abort(
				new DOMException("Capabilities timed out.", "TimeoutError"),
			),
		capabilitiesTimeoutMs,
	);
	const cancel = () => deadline.abort(signal.reason);
	signal.addEventListener("abort", cancel, { once: true });
	return fetchCapabilities(deadline.signal).finally(() => {
		window.clearTimeout(timer);
		signal.removeEventListener("abort", cancel);
	});
}

function micError(error: unknown) {
	// Same wording as the live call's microphone (ConversationVoice).
	if (error instanceof DOMException && error.name === "NotAllowedError")
		return COPY.mic.denied;
	if (error instanceof DOMException && error.name === "NotFoundError")
		return COPY.mic.missing;
	if (error instanceof Error && !(error instanceof DOMException))
		return error.message;
	return COPY.mic.failed;
}

function voiceText(caps: Capabilities) {
	if (caps.character_llm)
		return caps.voice ? COPY.voice.live : COPY.voice.liveOff;
	return caps.voice ? COPY.voice.scripted : COPY.voice.scriptedOff;
}

const statusStyles: Record<Status, string> = {
	ready: "border-green-700 text-green-800",
	checking: "border-gray-400 text-gray-600",
	unavailable: "border-red-700 text-red-800",
	action: "border-amber-600 text-amber-800",
};

function StatusBadge({ status }: { status: Status }) {
	return (
		<span
			className={`inline-block w-28 shrink-0 rounded border px-2 py-0.5 text-center text-xs font-medium ${statusStyles[status]}`}
		>
			{COPY.status[status]}
		</span>
	);
}

function Item({
	label,
	status,
	children,
}: {
	label: string;
	status: Status;
	children: ReactNode;
}) {
	return (
		<li className="flex gap-3">
			<StatusBadge status={status} />
			<div className="min-w-0 space-y-2">
				<span className="font-medium">{label}:</span> {children}
			</div>
		</li>
	);
}

/** The checklist, then `children` (the start button) with the fallbacks that apply written beside it. */
export function Preflight({
	children,
	practiceLines,
}: {
	children: ReactNode;
	practiceLines?: readonly string[];
}) {
	const capabilities = useQuery({
		queryKey: ["capabilities"],
		queryFn: ({ signal }) => fetchCapabilitiesWithin(signal),
		retry: 1,
		// Try the request even when the browser says it's offline, so the check fails visibly instead of pausing.
		networkMode: "always",
	});
	// Once Retry has been offered it stays put, so keyboard focus survives a check that runs or fails again.
	const [retryShown, setRetryShown] = useState(false);
	const [mic, setMic] = useState<Mic>({ phase: "idle" });
	const micTest = useRef<AbortController | undefined>(undefined);
	// Leaving the screen mid-test (the shift started) releases the microphone at once.
	useEffect(() => () => micTest.current?.abort(), []);

	async function checkMicrophone() {
		const test = new AbortController();
		micTest.current = test;
		setMic({ phase: "listening", level: 0 });
		try {
			const peakRms = await testMicrophoneLevel(test.signal, (level) =>
				setMic({ phase: "listening", level }),
			);
			if (!test.signal.aborted)
				setMic({ phase: peakRms < heardRms ? "silent" : "heard" });
		} catch (error) {
			if (!test.signal.aborted)
				setMic({ phase: "failed", message: micError(error) });
		} finally {
			if (micTest.current === test) micTest.current = undefined;
		}
	}

	// The latest attempt decides: a failed or paused check is unreachable even with older data in the cache.
	const fetching = capabilities.fetchStatus === "fetching";
	const server: "up" | "checking" | "down" =
		capabilities.fetchStatus === "paused"
			? "down"
			: capabilities.status === "success"
				? "up"
				: capabilities.status === "error" && !fetching
					? "down"
					: "checking";
	const showRetry = retryShown || server === "down";
	useEffect(() => {
		if (server === "down") setRetryShown(true);
	}, [server]);
	// Current only after a successful latest check; otherwise the cache is at most "last known".
	const caps = server === "up" ? capabilities.data : undefined;
	const lastKnown = server === "up" ? undefined : capabilities.data;

	function retry() {
		// Ignore repeat presses while a check is already running.
		if (fetching) return;
		void capabilities.refetch();
	}

	const followServer: Status = server === "down" ? "unavailable" : "checking";
	const voiceStatus: Status = caps
		? caps.voice
			? "ready"
			: "unavailable"
		: followServer;
	const modelStatus: Status = caps
		? caps.character_llm
			? "ready"
			: "unavailable"
		: followServer;
	const micStatus: Status =
		mic.phase === "heard"
			? "ready"
			: mic.phase === "listening"
				? "checking"
				: mic.phase === "failed"
					? "unavailable"
					: "action";

	function unknownText(current: string | undefined) {
		if (current) return current;
		if (server === "checking") return "…";
		return COPY.unknown;
	}
	const voiceLine = unknownText(
		caps ? voiceText(caps) : lastKnown && COPY.lastKnown(voiceText(lastKnown)),
	);
	const modelLine = unknownText(
		caps
			? caps.character_llm
				? COPY.model.live
				: COPY.model.scripted
			: lastKnown &&
					COPY.lastKnown(
						lastKnown.character_llm ? COPY.model.live : COPY.model.scripted,
					),
	);

	const pill = caps
		? caps.character_llm
			? COPY.pill.live(caps.voice)
			: COPY.pill.scripted(caps.voice)
		: server === "down"
			? COPY.pill.offline
			: COPY.pill.checking;

	const fallbacks: string[] = [];
	if (server === "down") fallbacks.push(COPY.fallback.offline);
	if (caps?.character_llm) {
		if (!caps.voice) fallbacks.push(COPY.fallback.text);
		else if (mic.phase === "failed") fallbacks.push(COPY.fallback.noMic);
	}
	if (caps && !caps.character_llm)
		fallbacks.push(COPY.fallback.scripted(caps.voice));

	return (
		<section aria-labelledby="preflight-heading" className="space-y-4 text-sm">
			<div className="flex flex-wrap items-center gap-3">
				<h2 id="preflight-heading" className="text-base font-semibold">
					{COPY.heading}
				</h2>
				<output className="rounded-full bg-gray-100 px-3 py-0.5 text-xs font-medium text-gray-800">
					{pill}
				</output>
			</div>
			<ul className="space-y-3">
				<Item
					label={COPY.server.label}
					status={
						server === "up"
							? "ready"
							: server === "down"
								? "unavailable"
								: "checking"
					}
				>
					{/* Always mounted, so each result of a check or Retry is announced. */}
					<span aria-live="polite">
						{server === "up"
							? COPY.server.ready
							: server === "down"
								? COPY.server.down
								: COPY.server.checking}
					</span>{" "}
					{showRetry && (
						<button
							type="button"
							onClick={retry}
							// Not `disabled`: a disabled button drops keyboard focus mid-check.
							aria-disabled={fetching}
							className="rounded border border-gray-300 px-2 py-0.5 hover:bg-gray-100 aria-disabled:opacity-50"
						>
							{server === "up" ? COPY.server.recheck : COPY.server.retry}
						</button>
					)}
				</Item>
				<Item label={COPY.voice.label} status={voiceStatus}>
					{voiceLine}
				</Item>
				<Item label={COPY.model.label} status={modelStatus}>
					{modelLine}
				</Item>
				<li className="flex gap-3">
					<StatusBadge status={micStatus} />
					<div className="min-w-0 space-y-2">
						<p>
							<span className="font-medium">{COPY.mic.label}:</span>{" "}
							<span aria-live="polite">
								{mic.phase === "idle"
									? COPY.mic.idle
									: mic.phase === "listening"
										? COPY.mic.listening
										: mic.phase === "heard"
											? COPY.mic.heard
											: mic.phase === "silent"
												? COPY.mic.silent
												: `${mic.message} ${caps?.character_llm === false ? "" : COPY.mic.fallback}`.trim()}
							</span>
						</p>
						{caps?.character_llm === false && (
							<p className="text-gray-600">{COPY.mic.notUsed}</p>
						)}
						<div className="flex items-center gap-3">
							<button
								type="button"
								onClick={() => void checkMicrophone()}
								disabled={mic.phase === "listening"}
								className="rounded border border-gray-300 px-3 py-1 hover:bg-gray-100 disabled:opacity-50"
							>
								{mic.phase === "idle" ? COPY.mic.check : COPY.mic.again}
							</button>
							{mic.phase === "listening" && (
								// A native meter: no animation of its own, so reduced motion needs nothing extra.
								<meter
									aria-label={COPY.mic.level}
									min={0}
									max={1}
									value={mic.level}
									className="h-3 w-40"
								/>
							)}
						</div>
						<p className="text-gray-600">{COPY.headphones}</p>
						{practiceLines?.length ? (
							<div>
								<p className="text-gray-600">Lines to practise:</p>
								<ul className="list-disc pl-5 text-gray-800">
									{practiceLines.map((line) => (
										<li key={line}>“{line}”</li>
									))}
								</ul>
							</div>
						) : null}
					</div>
				</li>
			</ul>
			<div className="flex flex-wrap items-start gap-x-4 gap-y-2 pt-1">
				{children}
				{/* Always mounted, so a fallback that appears after a check is announced. */}
				<ul aria-live="polite" className="space-y-0.5 text-gray-700">
					{fallbacks.map((note) => (
						<li key={note}>{note}</li>
					))}
				</ul>
			</div>
		</section>
	);
}
