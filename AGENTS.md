# Consequence

Consequence is an open-source, graph-native simulation engine for AI-powered interactive experiences. It is being built for the Relate by Neo4j Hackathon.

> Every decision changes the world. Every alternative future can be explored.

Users and AI agents interact with persistent, interconnected simulated worlds. Their decisions produce deterministic, cascading and explainable consequences.

**Core principle: the LLM proposes actions. Consequence determines what happens.**

## Product direction

These are intended capabilities, not finalized requirements. Requirements are still being worked out in discovery sessions. Don't turn any item into a spec, issue or implementation plan unless the user asks you to.

- Persistent graph-based world state
- Deterministic action validation and execution
- Cascading consequences across connected entities
- Multiple AI-powered characters operating within a shared world
- Causal explanations and event history
- Simulation replay and state restoration
- Branchable timelines and counterfactual exploration
- Comparison of alternative outcomes
- Extensible, domain-independent scenario definitions

The first showcase is a **Hotel Crisis Simulator**. Users make operational decisions involving guests, employees, rooms, reservations, policies and budgets. It demonstrates the engine but is not the product, so hotel concepts must stay out of the engine core.

## Decisions

Agreed:

- Frontend: TanStack Start, React, TypeScript (initialized)
- Backend: Python and FastAPI, with dependencies managed by uv (initialized)
- Graph database: Relate by Neo4j
- Issue tracking and execution management: Beads
- LLM integration: provider-agnostic. Claude (Sonnet 5.5) is the first provider, behind a thin provider interface. Claude can be reached directly (`ANTHROPIC_API_KEY`) or through OpenRouter (`OPENROUTER_API_KEY`, default model `anthropic/claude-sonnet-5.5`, overridable with `CONSEQUENCE_LLM_MODEL`); the direct key wins when both are set. The commitment judge's model can be overridden separately with `CONSEQUENCE_JUDGE_MODEL` (unset: it uses the Characters' model). Either way the call is made from FastAPI and the key stays in its environment. (Owner decision, 2026-12-02: OpenRouter for testing without a Claude Platform account.)
- Hackathon submission: due 2026-12-11, as a 2-minute recorded video plus a repo review. Judges must understand the graph structure from a single viewing.
- Relate runs embedded in the FastAPI process through `relate-db`, persisted to a single `.rl` file. FastAPI is the only writer. The persisted store is included in the repo so judges can inspect it (a hackathon requirement). See `docs/adr/0002-embedded-relate-single-writer.md`.
- Actions, Events and causal links are stored as graph elements in Relate, alongside world entities. See `docs/adr/0001-causality-lives-in-the-graph.md`.
- Rules are Python functions that a Scenario registers with the engine. The engine core stays domain-independent.
- Time advances in discrete Turns. Randomness comes only from a seeded RNG: the seed is stored on the Run, and each Turn's RNG is derived from the seed plus the Turn number, so a Branch shares its parent's rolls.
- Rejected Actions are recorded with their reason.
- Submission scope: decision → validation → cascade → causal explanation, plus branching and a comparison of two outcomes. Replay and multiple AI characters are stretch goals.
- Experience (owner decision, 2026-12-03; replaces "the demo UI centres on the world graph, chat is secondary"): the graph is the engine that runs the whole Scenario, and a regular user experiences it by talking to a voice model, not by reading the graph. A **judge mode** shows a split screen: the Scenario as the user experiences it on the left, and on the right the graph updating live, with each decision and its Cascade highlighted as a causal path, so judges see how the graph is structured and how the story moves.
  - (Owner decisions, 2026-12-03.) The user plays a trainee hotel manager. They talk to the Characters: guests and staff come up to them or call, ask questions and raise problems, and the trainee answers and decides. There is no separate narrator voice.
  - The trainee never says an explicit yes or no to confirm. A decision model with clear, written criteria judges from the conversation whether the trainee has committed to an Action; Consequence then validates it and runs it through the graph. This replaces the click-to-confirm Proposal card for voice play. Criteria: an explicit commitment ("I'll move you to the suite", "go ahead and call the plumber") naming the specific people and things involved, with no question or hedge. When the model is unsure, the Character asks a natural follow-up instead of guessing ("So that's Suite 501 for us, then?"). Every committed decision is spoken back in the conversation and shown on the light view.
  - Play always opens with a Scenario trigger (a problem hitting the hotel, or a guest complaining). From there the trainee decides what to do and whom to talk to or call.
  - Today's screen (Suggested Actions, free-text box, Proposal cards, history panels) stays only as a developer view.
  - Every decision is made by talking to someone: each Action belongs to the person the trainee would realistically discuss it with. A decision made in a conversation is a Participant Action linked to it (`AGREED_IN`), as concessions are today. Hotel cast for the submission: the maintenance technician (opening trigger at Turn 0: the burst pipe; contractor and repair decisions), the Lee family (complaint trigger: relocation and compensation, and the no-refunds override), the housekeeper (reached by the trainee: preparing rooms, looking after guests, overtime push-back) and the wedding party lead (existing). One conversation open at a time; ready triggers ring in a Scenario-set priority order, and triggers are also checked when a call ends. Call queue (owner request, 2026-12-08): every ready trigger rings at once as a stored call; the trainee can jump to any ringing call or resume a held one, and the open call goes on hold (offers on a held call can't be confirmed until it is resumed). Each Turn a caller spends ringing or on hold is a `caller_waiting` Event that raises the Character's impatience (guests lose satisfaction past two Turns). A ringing call whose trigger no longer fires is withdrawn and recorded, and a call still ringing at a fork spends no trigger key in the Branch. A call the trainee is already having with a Character covers that Character's trigger if it becomes ready during the call: they don't ring back with it afterwards and aren't listed as waiting while on the line (owner decision, 2026-12-03). The light view lists who is waiting and who the trainee can reach.
  - Hotel balance (owner decision, 2026-12-03): lifting the overtime cap only permits overtime; overtime still costs pay and causes fatigue.
  - Each Character has its own ElevenLabs voice. ElevenLabs stays speech only: Characters think through Claude in FastAPI, never ElevenLabs Agents.
  - Commitment safety bar (owner decision, 2026-12-03): the server errs towards asking (refusals, changes, questions, unmatched terms and stale read-backs never commit, and a read-back is redeemed once). A Character's spoken words are guarded by its prompt only: they can't change the world, and the light view shows only recorded decisions. No further adversarial review rounds on this area for the submission.
  - Judging by meaning (owner decision, 2026-12-04; loosens the bar above): the judge model alone classifies the trainee's reply to a read-back as commit, decline or unsure, by meaning ("Yes, that's right." commits). The server drops its wording checks (no closed list of yeses, no custom NLP) and keeps only structural ones: a read-back was spoken, the reply answers the latest read-back, a read-back is redeemed once, and the engine validates the Action. When a read-back is pending, the trainee's next reply is judged against that read-back's offer directly, so the Character doesn't need to re-send the tool call for a spoken yes to commit. An explicit, specific commitment made without a read-back still commits immediately (owner decisions, 2026-12-05).
  - Outside judge mode the user's screen is voice plus a light view: the clock and key facts.
  - Submission scope: everything agreed so far goes into the 2026-12-11 submission; anything beyond it is to be discussed.
- Showcase premise: a burst pipe floods floor 2 an hour before a VIP wedding party checks in.
- Scoring: a Scenario declares Objectives, which the engine evaluates deterministically from final world state and Event history. Every Score line traces back to Events. The engine term is Participant, and only showcase copy says "trainee".
- A Timeline ends when its Scenario-defined End Condition is met or its turn cap is reached.
- Branch comparison shows the Score difference first, then explains it through the graph difference.
- Branches copy the world's entity subgraph within one store and link to their parent with `FORKED_FROM`. See `docs/adr/0003-branches-copy-world-within-one-store.md`.
- The committed demo store is `data/hotel-crisis.rl`. It holds one finished Run with two Branches and their Scores, and the README includes ready-to-paste Cypher queries. The app can regenerate it deterministically from a fixed seed and scripted Actions.

- Python/TypeScript split: FastAPI owns simulation, validation, LLM calls and graph access. TanStack Start handles presentation only and talks to FastAPI over a JSON HTTP API.
- Action types are defined by the Scenario: a typed parameter schema (which doubles as the LLM tool schema), Python preconditions that query the Timeline's graph, and an effect. A Turn runs as schema check → preconditions → effect → Rules until the Cascade is done, all in one Relate transaction. Any failure rolls back, and the Rejected Action is recorded in a separate write.
- The validated Action (type plus parameters) is the authoritative record. The natural-language input is kept only as an annotation. Replay and store regeneration never call the LLM. Input the LLM can't map to an Action records nothing and asks the Participant to rephrase.
- Suggested Actions appear as one-click buttons that bypass the LLM but still go through full validation.
- Tests: pytest for the engine and the Scenario, test-first, against temporary `.rl` stores. No JS test runner for now.

- Graph visualization: reagraph (Apache-2.0) in 2D, rendered client-only. It uses a custom deterministic layout via `getNodePosition`, and the Cascade is highlighted through the `selections`/`actives` props using IDs the backend returns. Cytoscape.js is the fallback if the first spike fails.

- Voice layer: general voice Characters ("multiple AI characters", now in scope). See `docs/adr/0004-voice-characters.md`.
  - A Conversation is always between the Participant and one Character. The Participant opens it, or the Scenario opens it through a deterministic trigger over world state. Characters never act outside a Conversation.
  - Talking is free: exchanges are not Turns and never touch world state. Each agreement is one ordinary Action and one Turn, with the normal `clock_step`. The engine's time model does not change.
  - An agreement surfaces as a Proposal that the Participant confirms, then gets full validation. A rejection reason goes back to the Character in the Conversation.
  - Provenance (decided 2026-12-01 after the vxa.3 review; approved by GPT 6.2 Astra acting for the owner): the engine requires an open Conversation (same Timeline, same Character) whenever the actor is a Character. The API keeps the Proposals offered in each Conversation in memory only, never in the graph, and drops them when the call closes or a new line is said. A conversation-linked submit, whether by the Character or a Participant concession, must exactly match an offered Proposal's type, params and actor. After a restart, the Proposal must be offered again. A provenance failure (a Character acting with no open call, an actor or call that doesn't fit, or no matching offer) is a request error that records nothing; Rejected Actions are for Actions that reach validation. Store regeneration submits scripted Actions directly through the engine. A confirmed card sends no `input_text`. `AGREED_IN` and the Transcript carry the context.
  - Every Action has an explicit actor: `"participant"` or a Character's entity uid. A Character's own commitments carry the Character. Concessions the Participant makes during a call carry the Participant. Both link to the Conversation.
  - The Scenario declares `Character`s (entity uid, persona, allowed Action types, optional opening trigger). `ActionType.performer` is `"participant"` (default) or `"character"`. The engine checks the actor before the schema check and records a refusal as a Rejected Action. Preconditions and effects read the actor through `world.actor`.
  - Graph: an `actor` property on every `:Action`, plus `(:Action)-[:PERFORMED_BY]->(character entity)` for Character Actions. There is no Participant node. A `(:Conversation {id, character, opened_by, opening_reason, transcript_json})` node links with `-[:HELD_IN {after_turn}]->(:Timeline)` and `-[:WITH]->(character)`, and agreed Actions link to it with `-[:AGREED_IN]->`. The node is created when the Conversation opens (`status` ringing → open → closed, with an `outcome` and close reason). The transcript is an annotation, updated after each exchange in its own small transaction outside any Turn.
  - Lifecycle: a Scenario trigger is checked after every Turn and fires at most once per Character per Timeline. The Participant answers or declines, and a declined call is recorded. At most one Conversation is open per Timeline. A call is not modal: confirming an agreement submits a Turn while the call stays open, and the Participant can act in other ways mid-call. A call closes when the Participant hangs up, the Character calls `end_conversation`, the exchange cap is reached, or the Timeline ends. Unconfirmed Proposals are discarded. A Branch forked at Turn N inherits Conversations as they stood at the fork: calls opened strictly before Turn N (`after_turn < N`, the same window as Rejected Actions), each clipped to its state, Transcript lines and agreements at the fork. Agreements count only if their Actions are in the Branch's history. A call that rang after Turn N is not inherited, so the Branch runs its triggers at creation and can ring its own call. (Changed 2026-12-01 from "at or before the fork Turn" after the vxa.4 review; approved by GPT 6.2 Astra acting for the owner.)
  - Character mind: each `Character` has a Scenario-written `briefing(world) -> str` of only what it would know, so the engine never summarises the world for Characters. The LLM gets the Character's own Action types (actor = Character), the Participant's Action types for concessions made aloud (actor = Participant), and `end_conversation`, with at most one tool call per exchange. Persona, briefing and transcript are rebuilt server-side for every exchange. Limits: 1,000 characters per line and 20 exchanges per Conversation.
  - Determinism: the validated Action (type, params, actor) is authoritative. Replay and store regeneration never call the LLM or a voice API. Demo Conversations come from a committed scripted-transcript fixture. Audio is never stored.
  - Hotel content: the Wedding party lead phones after Turn 1 if any VIP reservation points at an out-of-service room, and can perform one Character-only Action, `accept_room_change(reservation, room)`. A second Character is an optional P3 ticket.
  - Speech: all ElevenLabs. Scribe v2 Realtime speech-to-text runs in the browser with single-use tokens that FastAPI mints. ElevenLabs text-to-speech is proxied through FastAPI. The Character's LLM call is Claude through `LLMProvider` in FastAPI, never ElevenLabs Agents. Tap-to-talk (owner decision, 2026-12-11; replaces push-to-talk, which was uncomfortable, especially on mobile): tap once to start speaking and again to send. No full duplex. The ElevenLabs key lives only in FastAPI's environment.
  - Fallbacks: with no mic, mic permission or ElevenLabs key, the Conversation runs in text mode. With no Anthropic key, it runs in scripted mode, playing the committed scripted transcript and offering its agreements as one-click Proposals that are still fully validated. `GET /capabilities` reports which modes are available.
  - Scope of the first voice milestone: a vertical slice that proves the layer works (engine, API, the lead, the Conversation panel, all three modes, the scripted call added to the demo store with its existing Branches unchanged, and a final live check with real keys). The video storyboard, in-depth story content and a second Character come later.
  - After a Conversation closes, the panel shows a deterministic plain-text recap (no LLM, no buttons) of what was agreed and what is still open, produced by the Scenario. Briefing, a full debrief and a trainee mode are deferred to separate issues. The tab-title fix is in scope.

- Deployment (owner decisions, 2026-12-02): local development runs `docker-compose.yml` (live reload; web on port 3101, API on 3102). Production runs on the owner's Dokploy from `docker-compose.prod.yml`, with two subdomains (one for the app, one for the API) and HTTPS from Dokploy's Traefik; voice needs HTTPS because browsers only grant the microphone to secure pages. Production is public with the owner's LLM and ElevenLabs keys, so the API enforces per-client rate limits and daily spend caps on the endpoints that cost money. When a cap is reached the API answers as if the provider were unavailable, so the existing fallbacks (scripted mode, text mode) take over. The production store starts as a copy of the committed demo store, in a persistent named volume.

Every other architectural and technology choice is still open. The detailed graph schema, the frontend/backend API shape and the Hotel Scenario's content are to be settled in a spec.

When the user agrees a decision, add it to the list above. Until then, present it as a proposal or assumption.

## Engineering principles

- Relate is fundamental to the simulation. Don't reduce it to a storage or retrieval layer.
- Keep simulation logic, persistence, conversational intelligence and presentation separate.
- Treat LLM-generated actions as untrusted proposals. They must pass validation before they can change world state.
- Prefer deterministic, reproducible and testable behaviour.
- Make every consequence and state transition traceable to its cause.
- Verify dependencies and database capabilities before relying on them. Don't assume that a Neo4j feature, query construct or driver behaviour also works in Relate. Check Relate's docs or a running instance first.
- Avoid premature abstractions, unnecessary dependencies and overengineering.
- Deliver working vertical slices rather than large, speculative implementations.

## Workflow

- Inspect existing code and docs before proposing changes.
- Don't make significant product or architectural decisions silently. Name the choice, recommend an option and let the user decide.
- In plans, issues and reviews, label each point as an agreed decision, a proposal or an assumption.
- Matt Pocock's skills are used for requirements discovery, architecture discussions, planning and implementation. Invoke a skill only when the user explicitly requests it. A skill whose description happens to match the task does not count as a request.
- Don't preempt future `/grill-me` sessions. If a task depends on an unresolved requirement, flag it and leave the answer to the user.
- Use test-driven development where appropriate. Python tests use pytest: run `uv run pytest`. Tests live in `tests/`.

## Issue tracking (Beads)

Beads (`bd`) is the source of truth for actionable work, issues, dependencies, blockers and implementation progress. Run `bd prime` at the start of a session and after context compaction to get the installed version's workflow. Command conventions are in `docs/agents/issue-tracker.md`.

- Consult Beads before starting implementation (`bd ready`, `bd show <id>`).
- Tie implementation work to its issue. Claim the issue (`bd update <id> --claim`) and reference its ID in related commits.
- Record newly discovered work and blockers as issues with dependencies. Run `bd search` first so you don't create duplicates.
- Keep statuses and dependencies accurate as work moves. Close issues with a reason.
- Don't track tasks or backlogs in Markdown files or any other parallel system.

## Repository

- `src/routes/`: TanStack Start file-based routes. `src/consequence/`: Python package (engine, Scenarios, API). `tests/`: pytest suite, including `test_relate_behaviour.py`, which pins the relate-db behaviour the engine relies on.
- JavaScript uses npm (`package-lock.json`). Run `npm run dev` for the dev server on port 3000 and `npm run check` for Biome lint and format checks.
- Python 3.13 runs through uv. Use `uv run <command>`.
- Run the API with `uv run uvicorn consequence.api:app --factory --port 8000`. It reads and writes the store at `CONSEQUENCE_STORE` (default `data/working.rl`, which is gitignored), and allows CORS from `CONSEQUENCE_FRONTEND_ORIGIN` (default `http://localhost:3000`). The frontend calls it at `VITE_API_URL` (default `http://localhost:8000`).

## Agent skills

### Issue tracker

Issues are tracked in beads (`bd` CLI, local `.beads/` database). See `docs/agents/issue-tracker.md`.

### Triage labels

Default five-role vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.

### Matt Pocock skills

Installed in `~/.agents/skills/`. `/ask-matt` routes between them. The "Workflow" rule applies: invoke one only when the user asks, even if its description matches the task. `/setup-matt-pocock-skills` has already been run for this repo.

- **Discovery and planning:** `/grill-with-docs` (interview, writes `GLOSSARY.md` and ADRs; preferred in this repo), `/grill-me` (stateless interview), `/grilling` (the interview primitive), `/wayfinder` (map decision tickets for work too big for one session), `/prototype`, `/research`, `/to-questionnaire`
- **Spec to ship:** `/to-spec`, `/to-tickets`, `/implement`, `/implement-spec`, `/tdd`, `/code-review`, `/pr`
- **Issues and bugs:** `/triage`, `/diagnosing-bugs`
- **Architecture and domain:** `/improve-codebase-architecture`, `/codebase-design`, `/domain-modeling`
- **Session and meta:** `/handoff`, `/retro`, `/wait-what`, `/teach`, `/wizard`, `/writing-for-agents`, `/git-guardrails-claude-code`
