# Branches copy the world within one store

Status: accepted (2026-11-30)

## Context

Branching and comparing outcomes are part of the hackathon submission. Relate has no built-in branching or time travel. The graph must persist as a single committed `.rl` file that judges can inspect. The showcase world is small, about 25 entities.

We considered three options:
- One `.rl` file per Branch. This isolates Branches cleanly, but comparisons have to read across stores, and judges get several files.
- Versioned state nodes, where each Event creates new versions of the entities it changes and shared history is never duplicated. This is the most graph-native option, but it is complex to query and to build in the time available.
- Copying within one store, which we chose.

## Decision

Forking at Turn N copies the world's entity subgraph into the same store as a new Timeline. The new Timeline links to its parent with `FORKED_FROM`, pointing at the fork Turn, so it shares the parent's history up to that point without duplicating it. World-state queries are scoped to a Timeline.

## Consequences

- Comparing two Branches is a query in one store, and the whole Run lives in one file.
- Entity data is duplicated for each Branch. That's acceptable at this scale, but the approach wouldn't suit large worlds.
- Each entity copy needs a stable identity across Timelines, so the same guest can be matched in two Branches.
- We can move to versioned state nodes later without changing the causality model in ADR-0001.
