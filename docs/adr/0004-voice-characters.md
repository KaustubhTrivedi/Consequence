# Voice Characters propose; the engine decides

Status: accepted (2026-12-01)

## Context

We want AI characters the Participant can talk to by voice, starting with the Hotel Crisis wedding party lead. These characters are the "multiple AI characters" stretch goal. Before this change, Actions had no actor, every accepted Action was a Turn that advanced the clock by `clock_step`, and the Hotel Timeline has only 6 Turns. Determinism rules forbid replay or store regeneration from calling an LLM, and FastAPI is the only place LLM calls happen.

## Decision

- A Conversation is always between the Participant and one Character. The Participant opens it, or the Scenario does through a deterministic trigger over world state. Characters never act on their own.
- Talking is free. Each agreement becomes a Proposal that the Participant confirms, and a confirmed Proposal is one ordinary Action and one Turn. The time model is unchanged.
- Every Action records its actor (`"participant"` or a Character's entity uid). Character Action types are declared with `ActionType.performer = "character"` and allowed per Character. The engine checks the actor before validation, and preconditions see it as `world.actor`.
- In the graph, Character Actions link to the Character's entity with `PERFORMED_BY`. A `:Conversation` history node, created when the call opens, holds the transcript as a JSON string annotation, updated after each exchange outside any Turn. It links to its Timeline (`HELD_IN {after_turn}`), its Character (`WITH`) and the Actions agreed in it (`AGREED_IN`). A Scenario trigger fires at most once per key for each Character and Timeline, and declined calls are recorded. A trigger that supplies a reason alone uses the default key. A Branch forked at Turn N inherits only calls opened before Turn N, clipped to how they stood at the fork (amended 2026-12-01, approved by GPT 6.2 Astra acting for the owner).
- A Character sees only a Scenario-written briefing of what it would know, never the engine's full world summary.
- Voice is ElevenLabs speech-to-text (Scribe v2 Realtime, in the browser with single-use tokens minted by FastAPI) and ElevenLabs text-to-speech (proxied through FastAPI). The Character's reasoning is Claude through `LLMProvider` in FastAPI. We rejected ElevenLabs Agents because it would move the LLM call and its config outside FastAPI and the repo. We rejected a Deepgram pipeline and OpenAI Realtime on provider preference and because OpenAI would replace Claude as the brain.
- Audio is never stored. Replay and regeneration use the validated Actions and a committed scripted transcript.

## Consequences

- The voice layer adds no new authority: everything a Character "does" passes the same validation and Cascade as a Participant Action, and is explainable from the graph.
- Conversations cost Turns only through what they produce, so a long call never burns game time.
- Push-to-talk with a server LLM round trip makes each exchange take roughly 1.5 to 2.5 seconds. That's acceptable for a phone call, and the price of keeping one LLM boundary.
- The engine core stays domain-independent. Personas, triggers and Character Action types live in the Scenario.
