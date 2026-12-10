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
	turn: number;
	entities: EntityView[];
	relationships: RelationshipView[];
}

/** Where a Timeline stands: its clock (minutes), Turns taken and left, and why it ended. */
export interface TimelineStatus {
	timeline_id: string;
	status: "active" | "ended";
	sim_time: number;
	turn: number;
	turn_cap: number;
	turns_remaining: number;
	end_reason: string | null;
	run_id: string;
	/** The Scenario this Timeline plays, by its title. */
	scenario: string;
	scenario_name?: string;
	clock_step?: number;
}

export interface ScenarioSummary {
	name: string;
	title: string;
	description: string;
	estimated_minutes: number | null;
	flagship: boolean;
}

/** The actor of every Action the Participant performs. A Character acts under its entity uid. */
export const PARTICIPANT = "participant";

export interface RunStarted {
	run_id: string;
	timeline_id: string;
}

/** A failed API call. `detail` is the server's message when it sent one. */
export class ApiError extends Error {
	constructor(
		readonly status: number,
		message: string,
		readonly detail?: string,
		/** A stable machine-readable reason, where the route gives one (switch on this, never on `detail`). */
		readonly code?: string,
	) {
		super(message);
	}
}

async function requestResponse(path: string, init?: RequestInit) {
	// Only requests with a body declare JSON, so plain GETs skip the CORS preflight.
	const headers: HeadersInit = init?.body
		? { "Content-Type": "application/json" }
		: {};
	const response = await fetch(`${env.VITE_API_URL}${path}`, {
		...init,
		headers,
	});
	if (!response.ok) {
		const body = await response.json().catch(() => null);
		throw new ApiError(
			response.status,
			`${init?.method ?? "GET"} ${path} failed: ${response.status}`,
			typeof body?.detail === "string" ? body.detail : undefined,
			typeof body?.code === "string" ? body.code : undefined,
		);
	}
	return response;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
	return (await requestResponse(path, init)).json() as Promise<T>;
}

export interface Capabilities {
	voice: boolean;
	character_llm: boolean;
}

export function fetchCapabilities(signal: AbortSignal): Promise<Capabilities> {
	return request("/capabilities", { signal });
}

export function mintSpeechToken(
	signal: AbortSignal,
): Promise<{ token: string }> {
	return request("/speech/token", { method: "POST", signal });
}

export function synthesizeSpeech(
	conversationId: string,
	text: string,
	signal: AbortSignal,
): Promise<Response> {
	return requestResponse("/speech/synthesize", {
		method: "POST",
		body: JSON.stringify({ conversation_id: conversationId, text }),
		signal,
	});
}

function mediaEvent(target: EventTarget, name: string, signal: AbortSignal) {
	signal.throwIfAborted();
	return new Promise<void>((resolve, reject) => {
		const listeners = new AbortController();
		const options = { signal: listeners.signal };
		target.addEventListener(
			name,
			() => {
				listeners.abort();
				resolve();
			},
			options,
		);
		target.addEventListener(
			"error",
			() => {
				listeners.abort();
				reject(new Error("Could not decode the reply audio."));
			},
			options,
		);
		signal.addEventListener(
			"abort",
			() => {
				listeners.abort();
				reject(signal.reason);
			},
			options,
		);
	});
}

/** Feed MP3 to the decoder as it arrives, or use the same response as a Blob. */
export async function loadSpeech(
	response: Response,
	setSource: (source: Blob | MediaSource) => void,
	start: () => void,
	signal: AbortSignal,
) {
	signal.throwIfAborted();
	const mp3 = "audio/mpeg";
	if (response.body && globalThis.MediaSource?.isTypeSupported(mp3)) {
		const media = new MediaSource();
		let buffer: SourceBuffer | undefined;
		try {
			setSource(media);
			await mediaEvent(media, "sourceopen", signal);
			buffer = media.addSourceBuffer(mp3);
		} catch {
			signal.throwIfAborted();
			// Some browsers report support but cannot create an MP3 buffer.
		}
		if (buffer) {
			const reader = response.body.getReader();
			let started = false;
			try {
				for (;;) {
					const { value, done } = await reader.read();
					signal.throwIfAborted();
					if (done) break;
					buffer.appendBuffer(value);
					await mediaEvent(buffer, "updateend", signal);
					if (!started) {
						signal.throwIfAborted();
						started = true;
						start();
					}
				}
				if (!started) throw new Error("The speech response was empty.");
				media.endOfStream();
			} finally {
				reader.releaseLock();
			}
			return;
		}
	}
	const blob = await response.blob();
	signal.throwIfAborted();
	setSource(blob);
	start();
}

export function fetchScenarios(
	signal: AbortSignal,
): Promise<ScenarioSummary[]> {
	return request("/scenarios", { signal });
}

export function startRun(scenario: string, seed = 1): Promise<RunStarted> {
	return request("/runs", {
		method: "POST",
		body: JSON.stringify({ scenario, seed }),
	});
}

export function fetchTimeline(timelineId: string): Promise<TimelineStatus> {
	return request(`/timelines/${encodeURIComponent(timelineId)}`);
}

export function fetchWorld(timelineId: string): Promise<WorldView> {
	return request(`/timelines/${encodeURIComponent(timelineId)}/world`);
}

export interface SuggestedAction {
	type: string;
	params: Record<string, PropValue>;
	label: string;
}

export interface AppliedChange {
	/** `create`: a new entity, its label in `property` and its initial props as JSON in `after`. */
	kind: "set" | "link" | "unlink" | "create";
	entity: string;
	property: string;
	before: PropValue | undefined;
	after: PropValue | undefined;
	relationship_id: string | null;
}

/** A seeded chance an Event depended on: its probability, the roll and whether it came off. */
export interface ChanceOutcome {
	label: string;
	probability: number;
	roll: number;
	happened: boolean;
}

export interface CascadeEvent {
	id: string;
	type: string;
	summary: string;
	cause: string;
	origin?: { id: string; summary: string };
	changes: AppliedChange[];
	/** Empty for a deterministic Event. */
	chance: ChanceOutcome[];
}

export interface Accepted {
	status: "accepted";
	turn: number;
	action_id: string;
	cascade: CascadeEvent[];
	/** Entity and relationship ids on the Cascade, in causal order. */
	highlight: string[];
	/** Simulated minutes elapsed after this Turn. */
	sim_time: number;
	ended: boolean;
	end_reason: string | null;
	/** Who performed the Action: PARTICIPANT or a Character's entity uid. */
	actor: string;
}

/** An Action the world refused: the world is unchanged and the attempt is on record. */
export interface Rejected {
	status: "rejected";
	action_id: string;
	reasons: string[];
	actor: string;
}

export type ActionResult = Accepted | Rejected;

export function fetchSuggestions(
	timelineId: string,
): Promise<SuggestedAction[]> {
	return request(`/timelines/${encodeURIComponent(timelineId)}/suggestions`);
}

/**
 * Submit an Action. `actor` defaults to the Participant; a Character's entity uid submits as that Character.
 * `conversationId` links it to the Conversation it was agreed in, and `offerId` names the Proposal card being
 * confirmed there.
 */
export function submitAction(
	timelineId: string,
	action: Pick<SuggestedAction, "type" | "params">,
	inputText?: string | null,
	actor?: string,
	conversationId?: string,
	offerId?: string,
): Promise<ActionResult> {
	return request(`/timelines/${encodeURIComponent(timelineId)}/actions`, {
		method: "POST",
		body: JSON.stringify({
			...action,
			input_text: inputText,
			actor,
			conversation_id: conversationId,
			offer_id: offerId,
		}),
	});
}

export interface ActionRecord {
	id: string;
	type: string;
	params: Record<string, PropValue>;
	input_text: string | null;
	/** Who performed it: PARTICIPANT or a Character's entity uid. */
	actor: string;
	/** The Conversation it was agreed in, or null. */
	conversation_id: string | null;
}

export interface RejectedRecord extends ActionRecord {
	reasons: string[];
}

export interface TurnRecord {
	number: number;
	action: ActionRecord;
	cascade: CascadeEvent[];
	/** Rejected Actions attempted after the previous Turn and before this one. */
	rejected_before: RejectedRecord[];
	/** Entity and relationship ids on this Turn's Cascade, in causal order, as this Timeline's world has them. */
	highlight: string[];
}

export interface History {
	timeline_id: string;
	turns: TurnRecord[];
	/** Rejected Actions attempted after the last Turn. */
	rejected_after: RejectedRecord[];
}

export interface Explanation {
	event_id: string;
	action: ActionRecord;
	/** Events from the one the Action started down to `event_id`. */
	chain: CascadeEvent[];
	/** Entity and relationship ids on the chain, in causal order. */
	highlight: string[];
}

export function fetchHistory(timelineId: string): Promise<History> {
	return request(`/timelines/${encodeURIComponent(timelineId)}/history`);
}

export function fetchExplanation(eventId: string): Promise<Explanation> {
	return request(`/events/${encodeURIComponent(eventId)}/explain`);
}

/** The Translator's reading of free text. Nothing is submitted until the Participant confirms. */
export interface Proposal {
	status: "proposal";
	type: string;
	params: Record<string, PropValue>;
	paraphrase: string;
}

export interface CannotMap {
	status: "cannot_map";
	message: string;
}

export type TranslateResult = Proposal | CannotMap;

export function translateText(
	timelineId: string,
	text: string,
): Promise<TranslateResult> {
	return request(`/timelines/${encodeURIComponent(timelineId)}/translate`, {
		method: "POST",
		body: JSON.stringify({ text }),
	});
}

export interface TimelineNode {
	id: string;
	name: string;
	parent_id: string | null;
	/** The Turn this Branch was forked after; null for the Run's first Timeline. */
	fork_turn: number | null;
	status: "active" | "ended";
	turn: number;
	end_reason: string | null;
}

/** A Run's Timelines in creation order, linked by parent_id into a tree. */
export interface RunView {
	run_id: string;
	scenario: string;
	seed: number;
	timelines: TimelineNode[];
}

export interface BranchCreated {
	run_id: string;
	timeline_id: string;
	parent_id: string;
	at_turn: number;
}

export function fetchRun(runId: string): Promise<RunView> {
	return request(`/runs/${encodeURIComponent(runId)}`);
}

export function forkTimeline(
	timelineId: string,
	atTurn: number,
): Promise<BranchCreated> {
	return request(`/timelines/${encodeURIComponent(timelineId)}/fork`, {
		method: "POST",
		body: JSON.stringify({ at_turn: atTurn }),
	});
}

/** One Objective's result: points, why, and the Events behind them. */
export interface ScoreLine {
	objective: string;
	points: number;
	max: number;
	explanation: string;
	/** Ids of the Events that earned or cost these points. */
	evidence: string[];
	/** Entity and relationship ids those Events touched, in causal order. */
	highlight: string[];
}

/** The Timeline's Score by Objective. Provisional while the Timeline is active. */
export interface Score {
	timeline_id: string;
	lines: ScoreLine[];
	total: number;
	max: number;
	provisional: boolean;
}

export function fetchScore(timelineId: string): Promise<Score> {
	return request(`/timelines/${encodeURIComponent(timelineId)}/score`);
}

/** One Objective in both compared Timelines. `delta` is B minus A. */
export interface ScoreDelta {
	objective: string;
	a: number;
	b: number;
	delta: number;
	max: number;
}

export interface ScoreDifference {
	total_a: number;
	total_b: number;
	delta: number;
	max: number;
	/** True if either Timeline is still running. */
	provisional: boolean;
	lines: ScoreDelta[];
}

export interface PropertyDifference {
	property: string;
	a: PropValue | null;
	b: PropValue | null;
}

/** A relationship one Timeline has and the other lacks; `id` is its id in that Timeline. */
export interface RelationshipDifference {
	type: string;
	source: string;
	target: string;
	only_in: "a" | "b";
	id: string;
}

export interface EntityDifference {
	id: string;
	label: string;
	properties: PropertyDifference[];
	relationships: RelationshipDifference[];
	/** Ids of the diverging Events in each Timeline that touched this entity. */
	events_a: string[];
	events_b: string[];
}

export interface DivergingEvent {
	id: string;
	turn: number;
	type: string;
	summary: string;
	/** The differing entities this Event touched. */
	entities: string[];
	highlight: string[];
	/** Who performed the Action that started this Event's Turn. */
	actor: string;
}

/** Timeline B against Timeline A: the Score difference first, then the graph difference. */
export interface Comparison {
	a: string;
	b: string;
	run_id: string;
	/** The last Turn both Timelines share; 0 if they diverge from the start. */
	shared_turn: number;
	score: ScoreDifference;
	entities: EntityDifference[];
	events_a: DivergingEvent[];
	events_b: DivergingEvent[];
	/** Ids to highlight in A's and B's graph (entities, and relationships only that side has). */
	highlight_a: string[];
	highlight_b: string[];
}

export function fetchComparison(a: string, b: string): Promise<Comparison> {
	return request(
		`/compare?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`,
	);
}

/** A Character the Participant can call: the entity it speaks for, and its name. */
export interface CharacterSummary {
	uid: string;
	name: string;
}

/** The speaker of the engine's notes in a Transcript, such as why an agreed Action was refused. */
export const SYSTEM = "system";

/** One line of a Conversation. `speaker` is PARTICIPANT, the Character's entity uid, or SYSTEM. */
export interface TranscriptLine {
	speaker: string;
	text: string;
	/**
	 * Set only on a scripted Character line that offered an agreement: "offered" until its card is confirmed,
	 * then the engine's outcome, saved with the line so it survives the next exchange and a reload.
	 */
	agreement?: "offered" | "agreed" | "not_agreed";
	/** The refusal's reasons, when the agreement was not agreed. */
	refusal?: string;
}

/** The note beside a line whose agreement wasn't carried out, with the saved refusal reason if there is one. */
export function notAgreedText(refusal?: string): string {
	return refusal ? `Not agreed: ${refusal}` : "Not agreed.";
}

/**
 * Whether a saved line offered an agreement that wasn't carried out: refused, or offered but never confirmed
 * (`pending`: the offer may still be being confirmed, so it isn't counted yet).
 */
export function notAgreed(line: TranscriptLine, pending: boolean): boolean {
	return (
		line.agreement === "not_agreed" ||
		(line.agreement === "offered" && !pending)
	);
}

/** A Conversation between the Participant and one Character. Talking takes no Turn and changes nothing. */
export interface Conversation {
	id: string;
	timeline_id: string;
	/** The Character's entity uid. */
	character: string;
	/** "participant", or "scenario" when a Character rang. */
	opened_by: string;
	/** Why the Character rang. Null for a call the Participant placed. */
	opening_reason: string | null;
	/**
	 * A call the Scenario rings stays "ringing" until it is answered (open), declined or withdrawn (closed). An open
	 * call goes "held" when the trainee switches to another, and opens again when resumed.
	 */
	status: "ringing" | "open" | "held" | "closed";
	/** "answered", "declined", "missed" (the Timeline ended while it rang) or "withdrawn" (its reason passed). Null while ringing. */
	outcome: string | null;
	close_reason: string | null;
	/** Plain text on what was agreed and what is still open, fixed when the call closed. Null while it is going. */
	recap: string | null;
	/** Turns the Timeline had taken when the Conversation opened. */
	after_turn: number;
	transcript: TranscriptLine[];
}

/** An agreement from a call, for the Participant to confirm. `actor` would perform it. Nothing is recorded until then. */
export interface ConversationProposal {
	type: string;
	params: Record<string, PropValue>;
	actor: string;
	paraphrase: string;
	/** This card's own offer. Confirming sends it: a card from an earlier exchange can't confirm a later offer. */
	offer_id: string;
}

/** How an agreement in a reply is committed: confirmed by the Participant ("confirm", the developer view), or judged from their words and submitted by the server ("implicit", voice play). */
export type CommitMode = "confirm" | "implicit";

/** The commitment judge's verdict on the Proposal a reply offered (implicit mode). "unjudged": the judge was unavailable or its verdict malformed. */
export interface Commitment {
	verdict: "committed" | "unsure" | "not_committed" | "unjudged";
	reason: string;
	type: string;
	params: Record<string, PropValue>;
	actor: string;
	paraphrase: string;
	/** The server's submit of a committed Proposal: accepted or rejected. Null for any other verdict. */
	result: ActionResult | null;
	/** The committed decision as one plain sentence for the light view. */
	sentence: string | null;
}

export interface SayResult {
	reply: string;
	proposal: ConversationProposal | null;
	/** Whether the call closed with this exchange, and why. */
	ended: boolean;
	close_reason: string | null;
	/** Present only in implicit mode, when the reply offered a Proposal. Committed or unsure, `reply` is then the server's line in the Character's voice (the outcome, or a read-back to confirm), never the Character's own words. */
	commitment?: Commitment;
}

/** One scripted exchange (scripted mode): the lines are in the Transcript already. */
export interface ScriptedResult extends SayResult {
	participant: string;
	/** Exchanges of the script still to play. */
	remaining: number;
	/**
	 * The reply states an agreement, but no card was offered for it (the call closed or moved on first). Don't
	 * play or show the reply as agreed. Optional: an older server doesn't send it.
	 */
	agreement_not_offered?: boolean;
	/**
	 * The call's last scripted exchange again, not a new one: its agreement was never carried out (the call went on
	 * hold before it was confirmed), so it is offered again. Its lines are already the Transcript's last two.
	 */
	repeated?: boolean;
}

/** Longest line the Participant may say in one exchange. */
export const MAX_LINE_CHARS = 1000;

export function fetchCharacters(scenario: string): Promise<CharacterSummary[]> {
	return request(`/characters?scenario=${encodeURIComponent(scenario)}`);
}

export function fetchConversation(
	conversationId: string,
): Promise<Conversation> {
	return request(`/conversations/${encodeURIComponent(conversationId)}`);
}

/** The Timeline's open or ringing Conversation, or null. Refetch after every Turn: a Character may ring. */
export function fetchCurrentConversation(
	timelineId: string,
): Promise<Conversation | null> {
	return request(`/timelines/${encodeURIComponent(timelineId)}/conversation`);
}

export function openConversation(
	timelineId: string,
	character: string,
): Promise<Conversation> {
	return request(`/timelines/${encodeURIComponent(timelineId)}/conversations`, {
		method: "POST",
		body: JSON.stringify({ character }),
	});
}

/** Say one line to the Character. A 503 means the Character's LLM is unavailable. */
export function sayToCharacter(
	conversationId: string,
	text: string,
	commit: CommitMode = "confirm",
): Promise<SayResult> {
	return request(`/conversations/${encodeURIComponent(conversationId)}/say`, {
		method: "POST",
		body: JSON.stringify({ text, commit }),
	});
}

/** Scripted mode: play the Character's next scripted exchange. Never calls the LLM. A 409 means the call closed or moved on, the script is done or no longer matches the Transcript, or its next lines no longer fit the world (the detail says why). */
export function playScriptedNext(
	conversationId: string,
): Promise<ScriptedResult> {
	return request(
		`/conversations/${encodeURIComponent(conversationId)}/scripted/next`,
		{ method: "POST" },
	);
}

/**
 * Why a scripted exchange wasn't played (a 409), read from the error body's stable `code` (see
 * `SCRIPTED_STOP_CODES` in `api.py`), never from its prose detail. "exhausted": the script is played in full. "diverged": the call holds lines the
 * script didn't write (it went live), so the script can't take over. "outdated": the next lines no longer fit
 * the world. "stale": another line got in first, so trying again may work. "closed": the call isn't open.
 */
export type ScriptedStop =
	| "exhausted"
	| "diverged"
	| "outdated"
	| "stale"
	| "closed";

export function scriptedStop(error: ApiError): ScriptedStop | null {
	if (error.status !== 409) return null;
	switch (error.code) {
		case "exhausted":
		case "diverged":
		case "outdated":
		case "stale":
		case "closed":
			return error.code;
		default:
			// No code, or one this client doesn't know: don't guess. The caller shows the server's detail.
			return null;
	}
}

/** Pick up a ringing call, any one in the queue. A call open at the time goes on hold. */
export function answerConversation(
	conversationId: string,
): Promise<Conversation> {
	return request(
		`/conversations/${encodeURIComponent(conversationId)}/answer`,
		{
			method: "POST",
		},
	);
}

/** Refuse a ringing call. The declined call stays recorded. */
export function declineConversation(
	conversationId: string,
): Promise<Conversation> {
	return request(
		`/conversations/${encodeURIComponent(conversationId)}/decline`,
		{ method: "POST" },
	);
}

/** Put the open call on hold: it takes no lines, and nothing agreed in it can be confirmed, until it is resumed. */
export function holdConversation(
	conversationId: string,
): Promise<Conversation> {
	return request(`/conversations/${encodeURIComponent(conversationId)}/hold`, {
		method: "POST",
	});
}

/** Take a call off hold. A call open at the time goes on hold in its place. */
export function resumeConversation(
	conversationId: string,
): Promise<Conversation> {
	return request(
		`/conversations/${encodeURIComponent(conversationId)}/resume`,
		{ method: "POST" },
	);
}

/** Hang up an open call, or one on hold. */
export function closeConversation(
	conversationId: string,
): Promise<Conversation> {
	return request(`/conversations/${encodeURIComponent(conversationId)}/close`, {
		method: "POST",
	});
}

/** A caller in the call queue: a call ringing behind the current one, or a call on hold. */
export interface WaitingCharacter {
	uid: string;
	name: string;
	/** Why the Scenario rang. Null for a call the trainee placed (only a held call can be one). */
	opening_reason: string | null;
	conversation_id: string;
	status: "ringing" | "held";
	/** The Turn count since when the caller has waited: when it began to ring, or when it went on hold. */
	since_turn: number;
	/** The Turns this Character has spent waiting or on hold so far (the world's own count). */
	impatience: number;
}

/** A Character the Participant may call. `available` is false while a call is open, while this Character has a call ringing or on hold, or once the Timeline has ended. */
export interface CharacterAvailability {
	uid: string;
	name: string;
	available: boolean;
}

/**
 * The light view's calls in one read: the current call (the open one, else the first ringing), the callers ringing
 * behind it (in priority order), the calls on hold, and who can be reached.
 */
export interface Calls {
	current: Conversation | null;
	waiting: WaitingCharacter[];
	/** Optional: an older server sends none. */
	held?: WaitingCharacter[];
	reachable: CharacterAvailability[];
	/** The Turn count the calls were read at (optional: an older server sends none). */
	turn?: number;
}

export function fetchCalls(timelineId: string): Promise<Calls> {
	return request(`/timelines/${encodeURIComponent(timelineId)}/calls`);
}
