# Consequence

A graph-native simulation engine. Actors propose changes to a simulated world, and the engine decides what actually happens and why.

## Change

**Action**:
A change to the world that an actor proposes. It is untrusted until the engine validates it, and it is either accepted or rejected with a reason.
_Avoid_: Command, move, decision (when meaning the structured proposal)

**Rejected Action**:
An **Action** that failed validation. It is recorded with the reason it was refused and never changes world state.
_Avoid_: Failed action, invalid move

**Event**:
A committed, recorded change to world state. It is caused either by an accepted **Action** or by a **Rule** reacting to an earlier **Event**.
_Avoid_: Change, update, log entry

**Consequence**:
An **Event** that a **Rule** produced in reaction to another **Event**. It always records the **Event** that caused it.
_Avoid_: Side effect, effect, outcome

**Cascade**:
The chain of **Consequences** that follows from one accepted **Action**.
_Avoid_: Ripple, propagation

**Rule**:
A deterministic definition of how the world reacts to a kind of **Event** by producing **Consequences**.
_Avoid_: Trigger, handler, policy (a policy is a hotel concept)

## World

**Scenario**:
A domain-specific definition of a world: its entities, its **Action** types and its **Rules**. The engine knows nothing about any particular Scenario.
_Avoid_: Game, module, level

**Participant**:
Whoever submits **Actions** in a **Run**: a person or, later, an AI actor. Showcase copy may call the human Participant a "trainee"; the engine never does.
_Avoid_: Player, user, trainee (outside showcase copy)

## Time

**Turn**:
One atomic step of the simulation: a single **Action** together with its whole **Cascade**.
_Avoid_: Tick, round, step

**Run**:
One play-through of a **Scenario**, from its initial world until its **End Condition** is met or its turn cap is reached. A Run can contain several **Timelines**.
_Avoid_: Session, game, playthrough

**End Condition**:
A **Scenario**-defined test of world state that ends a **Timeline**.
_Avoid_: Win condition, game over

**Timeline**:
One sequence of **Turns** within a **Run**, together with the world state those Turns produced.
_Avoid_: History, track

**Branch**:
A **Timeline** forked from another Timeline at a given **Turn**. It shares the parent's history up to that Turn and diverges after it.
_Avoid_: Fork (as a noun), alternate reality, save

## Proposals and chance

**Translator**:
The part of Consequence that reads a **Participant**'s natural-language input and turns it into a **Proposal**. It never changes the world.
_Avoid_: Agent, assistant, parser

**Proposal**:
An **Action** the **Translator** suggests from natural-language input. The **Participant** must confirm it before it is submitted.
_Avoid_: Suggestion (that is a ready-made **Action** the **Scenario** offers), intent

**Chance Outcome**:
The result of a seeded random draw inside a **Turn**, recorded with its probability and roll on the **Event** it belongs to. A draw that doesn't come off is recorded too.
_Avoid_: Luck, random event, dice roll

## Scoring

**Objective**:
A **Scenario**-defined measure of how well a **Timeline** went. It is evaluated deterministically from the final world state and the **Event** history.
_Avoid_: Goal, KPI, metric

**Score**:
The sum of a **Timeline**'s **Objective** results. Every line of a Score points to the **Events** that earned or cost its points.
_Avoid_: Grade, rating, points total
