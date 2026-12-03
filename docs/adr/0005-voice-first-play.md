# Voice-first play: Characters are the interface, commitments are judged

Status: accepted (2026-12-03)

## Context

The first voice milestone (ADR-0004) put Characters inside a graph-centred screen: the Participant read the graph, clicked Suggested Actions and confirmed each agreement on a card. The owner found that too technical for a regular user. The graph should be the engine, not the interface, while hackathon judges still need to see the graph working.

## Decision

- A regular user plays a trainee hotel manager by talking. Guests and staff come up to them or call, a Scenario trigger always opens play, and every decision is made in a conversation with the person it concerns.
- The trainee never says an explicit yes. A decision model with written criteria (an explicit commitment naming the specific people and things, no question or hedge) judges from the conversation whether the trainee committed to an Action. When unsure, the Character asks a follow-up. A committed decision is submitted by the server on the trainee's behalf, validated by Consequence like any other Action, and spoken back.
- The user's screen is voice plus a light view: the clock, key facts, who is waiting and who can be reached. A judge mode shows that view on the left and the live graph on the right, with each decision's Cascade highlighted. Today's screen remains as a developer view.

## Consequences

- The core principle holds: the LLM proposes and judges commitment, but only validated Actions change the world, and every one is linked to the conversation it came from.
- Without a click, a misjudged commitment can commit a Turn. The criteria, the follow-up question and the spoken read-back are the safeguards; a Turn is never undone, but a Branch can explore the alternative.
- More Characters are needed so that every Action type has someone to discuss it with. Hotel content grows; the engine changes are small (per-Character concession scope, trigger priority, triggers checked when a call ends).
