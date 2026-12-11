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
The person who plays a **Run**. In live play their clear decisions authorize **Actions**. Showcase copy may call the Participant a "trainee"; the engine never does.
_Avoid_: Player, user, trainee (outside showcase copy)

**Character**:
A **Scenario**-defined persona, played by an LLM, who speaks for one world entity. A Character acts only inside a **Conversation**, and only through the **Action** types the Scenario allows it. What can be agreed in a call with a Character is held to its agreement limits: each Character agrees only what is theirs to agree (its own work, its own guests, its own policies), and anything else is a **Rejected Action** whose reason says whom to ask.
_Avoid_: NPC, agent, bot

**Actor**:
Who performs an **Action**: the **Participant** or a **Character**. Every Action records its actor.
_Avoid_: Author, owner, source

**Conversation**:
An exchange between the **Participant** and one **Character**. Talking changes nothing. Each agreement it produces is a **Proposal**, and a confirmed one becomes its own **Turn**.
_Avoid_: Call, chat, dialogue (as engine terms)

**Call queue**:
The **Conversations** of a **Timeline** that are ringing or on hold. Every **Character** whose trigger is ready rings at once, and at most one Conversation is open: the **Participant** can answer any ringing call or resume a held one, and the open call goes on hold. A ringing call whose reason has passed is withdrawn and stays recorded.
_Avoid_: Waiting list, inbox

**Impatience**:
How long a **Character** has been kept waiting in the **Call queue**, counted in **Turns** on its entity. Each accepted Turn records an **Event** for every caller still ringing or on hold, so waiting is a consequence in the world that **Rules** can react to.
_Avoid_: Patience meter, mood

**Transcript**:
The text record of a **Conversation**, kept as an annotation on it. Besides what the **Participant** and the **Character** said, it holds the engine's system notes, such as why an **Action** agreed in the call was refused. It is never world state, and nothing in the simulation reads it.
_Avoid_: Log, recording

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
An **Action** suggested by the **Translator** from natural-language input, or by a **Character** during a **Conversation**. The **Participant** authorizes it through a clear decision in live play or by confirming its card.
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
