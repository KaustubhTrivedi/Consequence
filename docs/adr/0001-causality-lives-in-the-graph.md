# Causality lives in the graph

Status: accepted (2026-11-30)

## Context

Consequence must explain every state change by pointing to its cause, and Relate must be central to the simulation rather than a storage layer. Causal history could be kept in an append-only log or table, with only the current world state in the graph, or it could be modelled in the graph itself.

## Decision

Actions (including Rejected Actions), Events and the causal links between them are nodes and relationships in Relate, stored next to the world entities they affect. A Cascade is a path that can be traversed from an Action through its Consequences to the entities those Consequences changed.

## Consequences

- Explanations, causal-chain visualization and comparisons between branches are graph queries, not log scans.
- The graph grows with every Turn. That's acceptable at hackathon scale because Relate keeps the whole graph in memory.
- World-state queries have to tell entity nodes apart from history nodes (through labels or namespaces), so history doesn't pollute them.
