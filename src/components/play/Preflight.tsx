// The technical pre-flight on the start screens (play at `/`, judge at `/judge`): can the server be reached,
// is voice on, is there a live model or only the script, and does the microphone pick the trainee up.
// Nothing here blocks the start button: each degraded mode has a fallback, which is spelled out next to it.

import { useQuery } from "@tanstack/react-query";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { fetchCapabilities } from "#/lib/api";
import { testMicrophoneLevel } from "#/lib/speech";
import { PREFLIGHT_COPY as COPY } from "#/showcase/hotel";

type Status = keyof typeof COPY.status;

type Mic =
	| { phase: "idle" }
	| { phase: "listening"; level: number }
	| { phase: "heard" }
	| { phase: "silent" }
	| { phase: "failed"; message: string };

// A peak this low means the device sent (near) silence: muted, or the wrong input.
const silentPeak = 0.01;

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
				<p>
					<span className="font-medium">{label}:</span> {children}
				</p>
			</div>
		</li>
	);
}

/** The checklist, then `children` (the start button) with the fallbacks that apply written beside it. */
export function Preflight({ children }: { children: ReactNode }) {
	const capabilities = useQuery({
		queryKey: ["capabilities"],
		queryFn: ({ signal }) => fetchCapabilities(signal),
		retry: 1,
	});
	const [mic, setMic] = useState<Mic>({ phase: "idle" });
	const micTest = useRef<AbortController | undefined>(undefined);
	// Leaving the screen mid-test (the shift started) releases the microphone at once.
	useEffect(() => () => micTest.current?.abort(), []);

	async function checkMicrophone() {
		const test = new AbortController();
		micTest.current = test;
		setMic({ phase: "listening", level: 0 });
		try {
			const peak = await testMicrophoneLevel(test.signal, (level) =>
				setMic({ phase: "listening", level }),
			);
			if (!test.signal.aborted)
				setMic({ phase: peak < silentPeak ? "silent" : "heard" });
		} catch (error) {
			if (!test.signal.aborted)
				setMic({ phase: "failed", message: micError(error) });
		} finally {
			if (micTest.current === test) micTest.current = undefined;
		}
	}

	const caps = capabilities.data;
	const offline = !caps && capabilities.isError && !capabilities.isFetching;

	const serverStatus: Status = caps
		? "ready"
		: offline
			? "unavailable"
			: "checking";
	const voiceStatus: Status = caps
		? caps.voice
			? "ready"
			: "unavailable"
		: serverStatus;
	const modelStatus: Status = caps
		? caps.character_llm
			? "ready"
			: "unavailable"
		: serverStatus;
	const micStatus: Status =
		mic.phase === "heard"
			? "ready"
			: mic.phase === "listening"
				? "checking"
				: mic.phase === "failed"
					? "unavailable"
					: "action";

	const pill = caps
		? `${caps.voice ? COPY.pill.voiceOn : COPY.pill.voiceOff} · ${caps.character_llm ? COPY.pill.live : COPY.pill.scripted}`
		: offline
			? COPY.pill.offline
			: COPY.pill.checking;

	const fallbacks: string[] = [];
	if (offline) fallbacks.push(COPY.fallback.offline);
	if (caps && !caps.voice) fallbacks.push(COPY.fallback.text);
	if (caps?.voice && mic.phase === "failed")
		fallbacks.push(COPY.fallback.noMic);
	if (caps && !caps.character_llm) fallbacks.push(COPY.fallback.scripted);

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
				<Item label={COPY.server.label} status={serverStatus}>
					{caps
						? COPY.server.ready
						: offline
							? COPY.server.down
							: COPY.server.checking}{" "}
					{offline && (
						<button
							type="button"
							onClick={() => void capabilities.refetch()}
							className="rounded border border-gray-300 px-2 py-0.5 hover:bg-gray-100"
						>
							{COPY.server.retry}
						</button>
					)}
				</Item>
				<Item label={COPY.voice.label} status={voiceStatus}>
					{caps
						? caps.voice
							? COPY.voice.on
							: COPY.voice.off
						: offline
							? COPY.voice.unknown
							: "…"}
				</Item>
				<Item label={COPY.model.label} status={modelStatus}>
					{caps
						? caps.character_llm
							? COPY.model.live
							: COPY.model.scripted
						: offline
							? COPY.model.unknown
							: "…"}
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
												: `${mic.message} ${COPY.mic.fallback}`}
							</span>
						</p>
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
						<div>
							<p className="text-gray-600">{COPY.practiceHeading}:</p>
							<ul className="list-disc pl-5 text-gray-800">
								{COPY.practiceLines.map((line) => (
									<li key={line}>“{line}”</li>
								))}
							</ul>
						</div>
					</div>
				</li>
			</ul>
			<div className="flex flex-wrap items-start gap-x-4 gap-y-2 pt-1">
				{children}
				{fallbacks.length > 0 && (
					<ul aria-live="polite" className="space-y-0.5 text-gray-700">
						{fallbacks.map((note) => (
							<li key={note}>{note}</li>
						))}
					</ul>
				)}
			</div>
		</section>
	);
}
