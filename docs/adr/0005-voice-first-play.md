# Voice-first play: Characters are the interface, commitments are judged

Status: accepted (2026-12-03), amended 2026-12-11

## Context

The first voice milestone (ADR-0004) put Characters inside a graph-centred screen: the Participant read the graph, clicked Suggested Actions and confirmed each agreement on a card. The owner found that too technical for a regular user. The graph should be the engine, not the interface, while hackathon judges still need to see the graph working.

## Decision

- A regular user plays a trainee hotel manager by talking. Guests and staff come up to them or call, a Scenario trigger always opens play, and every decision is made in a conversation with the person it concerns.
- The commitment judge reads the trainee’s latest line in context. A clear decision is submitted immediately and receives normal engine validation. The Character states the outcome. If a necessary detail is missing or ambiguous, the Character asks for that detail. No request for confirmation follows a clear decision.
- The user's screen is voice plus a light view: the clock, key facts, who is waiting and who can be reached. A judge mode shows that view on the left and the live graph on the right, with each decision's Cascade highlighted. Today's screen remains as a developer view.

## Consequences

- The core principle holds: the LLM proposes and judges commitment, but only validated Actions change the world, and every one is linked to the conversation it came from.
- The judge uses the latest line as authorization. Earlier dialogue can resolve references. Refusals, questions, hedges and unmatched terms never commit. An accepted Turn remains part of its Timeline, and a Branch can explore an alternative.
- More Characters are needed so that every Action type has someone to discuss it with. Hotel content grows; the engine changes are small (per-Character concession scope, trigger priority, triggers checked when a call ends).
