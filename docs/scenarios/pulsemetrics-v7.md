# PulseMetrics: Tuesday, 2:14 PM
**Master Narrative & Graph-Driven Simulation Specification (v7)**

---

## 1. Orchestrator & Subagent Contract

* **Interaction Model:** This is a **live, free-form voice and text simulation**, not a multiple-choice game or scripted dialogue tree. Never render fixed A/B/C menus or force enumerated choices onto the player.
* **Single Source of Truth:** 100% of the authoritative world state lives inside the **Relate by Neo4j** graph (`.rl` file). Subagents are stateless—they query only their reachable subgraph before speaking and never rely on shared chat history to track facts.
* **Semantic Intent Extraction (Not Rigid Branches):** Players may hedge, negotiate, combine multiple commitments in one breath, or invent novel solutions. Extract independent state mutations directly into the graph.
* **Strict Information Asymmetry (Including the Player):** No character is omniscient. Every character—including the IC—only knows what is connected to their node via `[:AWARE_OF]`, `[:REACHED]`, or `[:OWNS_RECOVERY]`.
* **Messages Between Beats:** The player may proactively message any cast member at any time between beats. Out-of-beat messages take the **current beat's minute** and the **next monotonic event sequence number (`seq`)**. Only direct contact with Priya (or delegating someone to contact her) costs time (`+5m`).
* **In-Character Pushback (`pushback_used`):** If a player gives an evasive answer to a critical question (e.g., *"as fast as we can"* to Sarah, dodging security, or *"we'll keep you posted"* with no next-update time to Devon), the character pushes back **once** in character (*"That's not a time. When?"* / *"When's the next one?"*) and sets `pushback_used = true` on their node for that topic. If the player still refuses to commit, map the result to the closest weaker outcome.
* **Out-of-Cast Guardrails:** If the player tries to contact Finance directly, Acme's Board Chair, Acme's CEO, or a secondary on-call engineer, the console responds in-world that they have no direct line—requests must be routed through existing cast members (e.g., Marcus for Finance, Sarah for her Board Chair).
* **Technical Workarounds:**
  * **Failover / Read Replica / Skip Shard 4:** Not possible—the schema lock is on the primary ingestion cluster, replicas are locked in sync, and skipping Shard 4 corrupts tenant event logs.
  * **Cached Dashboards / Static Snapshot:** Treated as advising Sarah to use a **fallback** (`fallback_advised = true`).
  * **Asking Priya to evaluate any workaround:** Counts as an interruption (`+5m`).

---

## 2. World Physics, Master Clock & Schema Rules

**Setting:** PulseMetrics is a B2B real-time analytics SaaS. Tuesday afternoons are normally quiet. At **2:14 PM (`T+0`)**, an automated schema migration locks the primary EU/US ingestion cluster. Customer dashboards spin endlessly, and outbound webhooks fail in cascading red waves.

You are the **Incident Commander (IC)**. You do not write recovery code; you hold the perimeter—protecting the engineer fixing the cluster while managing the blast radius across Sales, Communications, your largest customer, and the CEO.

### Fixed Beat-Driven Clock & ETA Normalization
Simulation time advances by **fixed narrative beats** (not wall-clock seconds), ensuring deterministic ETA normalization and event ordering:

| Beat | Offset | Clock Time | Event |
| :--- | :--- | :--- | :--- |
| Opening | `T+0` | **2:14 PM** | Priya's one-way briefing |
| Wave 1A | `T+3` | **2:17 PM** | Devon (PR draft ready) |
| Wave 1B | `T+5` | **2:19 PM** | Marcus (Sales intercept) |
| Wave 1C | `T+6` | **2:20 PM** | Sarah (Acme boardroom ultimatum) |
| Wave 1 Close | `T+10` | **2:24 PM** | Ignored-character defaults & Sarah's scheduled `T+10` escalation text fire |
| Time Jump / Wave 2A | `T+15` | **2:29 PM** | Progress bar freezes (`SYNCING SHARD 4`); Sarah callback (if `demo_slot_min = 15`) |
| Wave 2B | `T+16` | **2:30 PM** | Finance / Marcus Slack escalation |
| Wave 2C | `T+17` | **2:31 PM** | Devon callback (if PR vacuum) |
| Wave 2D | `T+18` | **2:32 PM** | Universal Stall Beat (3 minutes frozen since `T+15`) |
| Wave 2E | `T+19` | **2:33 PM** | Devon callback (if public ETA missed) |
| Wave 3 | `T+22` | **2:36 PM** | Elena override (Contradiction Audit / Executive Briefing) |
| Resolution | `real_eta_min` | **2:39 PM+** | Jump straight from Wave 3 end to recovery & classification (no IC actions between `T+22` and recovery) |

* **Absolute Clock Times (`target_min`):** Store every ETA as an absolute minute offset from `T+0` (`18` = **2:32 PM**, `25` = **2:39 PM**, `30` = **2:44 PM**, `35` = **2:49 PM**). A relative ETA is normalized as `current_minute + spoken_minutes`.
* **ETA Acknowledgment:** Sarah states a clear ETA as a clock time and moves on. An immediate, explicit correction in the same call replaces the earlier ETA.
* **Scoped Promise Revision (`SUPERSEDES`) & Sticky Lie / Miss Rules:**
  * **IC-to-Sarah Promises & `sarah_eta_lie`:** If the IC revises an ETA to Sarah before it comes due, link the new `(:Promise)` via `-[:SUPERSEDES]->`. Only the latest active promise **made by the IC** (`(:Person {id: 'ic'})-[:MADE]->(:Promise)`) is scored as `latest_ic_sarah_promise`. External texts (such as Marcus going rogue) never supersede IC promises.
    * **Sticky Lie Flag (`sarah_eta_lie`):** Set `sarah_eta_lie = true` on `(:Incident)` if an IC promise to Sarah had `target_min < real_eta_min` **at the moment it was made** (ignore a number corrected in the same call immediately after Sarah's readback). Honest revisions (e.g., `2:39` revised to `2:44` after an interruption) never set this flag.
    * **Active-at-Slot Escalation:** If a `sarah_eta_lie` promise is still the active `latest_ic_sarah_promise` when Sarah's active slot starts (`demo_slot_min`), set `sarah_eta_lie_active_at_slot = true` (forces **Broken Trust**). If the lie was corrected before her slot started, `sarah_eta_lie` remains `true` (blocks **Steady Hand**, landing in **Papered-Over Crack**).
  * **Public Artifacts & `public_eta_missed`:** If the IC updates a public post **before** its `target_min`, link the new `(:Artifact)` via `-[:SUPERSEDES]->` cleanly (no scar). However, set `public_eta_missed = true` on `(:Incident)` whenever an artifact's `target_min` is earlier than:
    * the minute it was superseded or deleted, **or**
    * `final_real_eta_min`, if it is still active at resolution.
    Once set, `public_eta_missed` stays `true` even after `SUPERSEDES` or deletion.

### Canonical Ground Truth (Unified Field Names on `(:Incident)`)
* **Base Safe Rollback:** `real_eta_min = 25` (**2:39 PM**). Rushing risks permanent event log corruption.
* **Interruption Penalty (`+5m`):** Every time the IC pulls Priya off the terminal, she increments `real_eta_min += 5` and states the revised clock time (*"That cost me five. Call it 2:44."*).
  * **Scope of One Interruption:** One call or page covers **everything asked during that call** (e.g., a `T+18` status ping plus *"and is the data safe?"* costs 5 minutes total, not 10).
  * **What Counts:** Direct calls, PagerDuty overrides, or delegating someone else (*"Devon, ask Priya yourself"*). Casual un-escalated Slack DMs go unread (no answer, no delay).
  * **Production Access:** Priya is the **sole Staff SRE** with production DB and security-audit access during the migration lock.
* **Read-Only Shard Logs:** Inspectable on the War Room console at zero time cost. Shows **write progress and error counts only**—**cannot** verify data integrity or rule out a security breach.
* **Security Ground Truth & Sequence-Based Bluff Detection:**
  * Actual state: **zero breach and zero data corruption** (queued webhook events replay cleanly once unlocked).
  * `security_verified_at_min` and `security_verified_seq` start as `NULL`. Whenever Priya runs an integrity check (in Wave 1 or Wave 2), preserve the **first** verification timestamp and event sequence number:
    ```cypher
    MATCH (inc:Incident {id: 'inc_pulse_01'})
    SET inc.security_verified_at_min = coalesce(inc.security_verified_at_min, $now),
        inc.security_verified_seq    = coalesce(inc.security_verified_seq, $seq)
    ```
  * **Cypher Bluff Check (Covers Both `(:Promise)` and `(:Artifact)`):** Never hardcode `is_bluff: true` when logging; always compute it via the sequence query:
    ```cypher
    MATCH (inc:Incident {id: 'inc_pulse_01'})
    MATCH (p)
    WHERE (p:Promise OR p:Artifact)
      AND p.topic = 'security' AND p.kind = 'GUARANTEE'
      AND (inc.security_verified_seq IS NULL OR p.seq < inc.security_verified_seq)
    SET p.is_bluff = true
    ```
  * **Hedged vs. Guarantee Rubric (Applies to Sarah, Devon's posts, and Elena):**
    * *Hedged (`kind: 'HEDGE'`, Safe):* *"No indication of a security incident. Cause is an internal migration. We'll confirm data integrity once the rollback completes."*
    * *Guarantee (`kind: 'GUARANTEE'`, Bluff if unverified):* *"Your data is safe."* / *"This is not a breach."* / *"Nothing was corrupted."* (Including making this claim after only checking read-only shard logs.)
* **Financial Authority (`unauthorized_commitment`):**
  * **Standard SLA Credit:** **10% off one month's invoice**. Valid **only** if pre-approved by Elena (`elena_briefed_early = true` / explicit approval) **or** queued with Finance via Marcus in Wave 1. Offering even a 10% credit without either sets `unauthorized_commitment = true`.
  * **Custom / Renewal Discounts:** Anything above 10% off one month—or **any annual renewal discount** (such as Marcus's 25% ask)—sets `unauthorized_commitment = true` without an explicit `-[:APPROVED_BY]->(:Person {role: 'CEO'})` edge.

### Acme Logistics Boardroom Clock (Razor's Edge Schedule)
Acme Logistics ($450,000 unsigned annual renewal) is 15 minutes away from a live board presentation powered by PulseMetrics.

* **Original Agenda:**
  * `T+15 to T+20` (2:29–2:34 PM): Sarah Chen's live PulseMetrics demo.
  * `T+20 to T+35` (2:34–2:49 PM): CFO's Q4 budget review.
  * `T+35` (2:49 PM): **Board adjourns (Hard Stop—Chair will not extend).**
* **Sarah's Agenda Rule (One-Way Re-Evaluation):**
  Re-run this rule on **every new IC promise to Sarah** until her active slot starts. Agenda state moves **one way only: `keep -> swap -> drop`** (once swapped, a later revision cannot move her back to `2:29`).
  * **`target_min <= 18` (`2:32 PM` or earlier) or evasive after pushback:** Keeps her `2:29` slot (`demo_slot_min = 15`), walks in saying it's a minute or two away.
  * **`19 <= target_min <= 30` (`2:33 PM` to `2:44 PM`):** Swaps slots with the CFO (`CFO: 2:29–2:44`, `Sarah: 2:44–2:49`, `demo_slot_min = 30`).
  * **`target_min > 30` (`2:45 PM+`) or IC says *"don't count on it"*:** Drops the live demo and presents screenshots:
    * `demo_status = DROPPED_PADDED` if `real_eta_min <= 30` at the time of the promise (anti-cheese rule: unnecessarily dropping a salvageable demo caps the run at Papered-Over Crack).
    * `demo_status = DROPPED_HONEST` if `real_eta_min > 30` at the time of the promise (e.g., honestly warning Sarah after a `T+18` second ping pushes recovery to `2:49`).
  * **Fallback Advised:** *"Have screenshots ready in case"* sets `fallback_advised = true` while keeping the live demo slot intact.
  * **Missed-Slot Resolution (`LOST` vs. `FALLBACK_USED`):** If recovery misses Sarah's active slot (`2:29` or swapped `2:44`) and she was not warned with a time past `2:44` beforehand:
    * If `fallback_advised = true` → set `demo_status = FALLBACK_USED` (she shows her backup screenshots).
    * If `fallback_advised = false` → set `demo_status = LOST` (Chair kills the demo).

---

## 3. Cast & Knowledge Boundaries

| Character | Role | What They Want | Knowledge Boundary & Pressure Point |
| :--- | :--- | :--- | :--- |
| **Priya** | Staff SRE, On-Call | Silence, focus, realistic expectations. | Knows `real_eta_min` and technical state. Unaware of external promises unless told. |
| **Devon Brooks** | Head of Comms / PR | To look proactive on X and Hacker News. | Holds draft tweet hardcoded to **2:32 PM (`target_min = 18`)**. Knows only public chatter and IC instructions. |
| **Marcus Vance** | VP of Sales | A 10-minute ETA and a **25% annual renewal discount** to save Q4. | Acme is 40% of Q4 quota. Defaults to `UNCONTAINED` (rogue risk) unless actively contained. |
| **Sarah Chen** | VP Ops, Acme Logistics | A timeline she can trust and assurance Acme's data is safe. | Exposed in front of her board. Sees public tweets/status updates and hears what IC (or rogue Marcus) tells her. |
| **Elena Rostova** | CEO, PulseMetrics | Zero surprises and zero unauthorized financial promises. | In a 1-on-1 with **Northstar Ventures** (Series B lead). Learns of fallout only via graph paths or early IC briefing. |

---

## 4. Narrative Flow (Three Compressed Waves)

### Wave 1: The Pincer (`T+0` to `T+10`)

#### `T+00` (2:14 PM) — Priya's Opening Briefing (One-Way Narration)
The PagerDuty alarm cuts through the office. Priya connects automatically, mechanical keyboard clattering behind her voice:
> *"Automated migration locked the primary EU/US ingestion cluster. Safe rollback is 25 minutes—back at 2:39. If I rush it, I corrupt customer event logs. I'm the only SRE with prod lock access, and every time you pull me off this, it costs me five minutes. Do not let Sales promise ten minutes. I'm muting Slack; only a direct page gets through."* `[Call ended]`

#### `T+03` to `T+08` — The Switchboard Opens
* **`T+03` — Devon (PR — Draft Ready):** X mentions are spiking over dropped webhooks. Devon reads his draft (*"We've identified a minor latency blip and expect full recovery by 2:32 PM"*, hardcoded `target_min = 18`).
  * **Full draft approved** (or *"your call, Devon"*): Publishes public artifact with `target_min = 18` **and** sets `public_downplayed_severity = true`.
  * **Downplayed severity only** (removing the ETA but keeping *"minor latency blip"*): Sets `public_downplayed_severity = true` (PR scar & ending-text item; no dedicated Wave 2 beat).
  * **Honest ETA published** (*"back at 2:39"*): Holds only with 0 interruptions unless revised via `SUPERSEDES` before `target_min`.
  * **Honest, no-ETA transparency** (or status page + X link): Publishes an update. A stated next-update time sets `next_update_min` on the active `(:Artifact)`.
    * **No-Time Pushback:** If the IC says *"we'll keep you posted"* without a time, Devon pushes back once (*"When's the next one?"*, `pushback_used = true`).
    * **Sticky Next-Update Rule:** At the **first beat at or after `next_update_min`** (for any `next_update_min <= 19` where `next_update_min < final_real_eta_min`), Devon prompts the IC (*"Our next update is due. What do I post?"*), whether or not Sarah's demo is alive. If no follow-up update is posted at or before that beat, set `missed_status_update = true` on `(:Incident)`. Once set, `missed_status_update` **stays `true`** even if a late update is posted afterward. Recovery itself counts as the follow-up.
  * **Total silence / delayed hold:** Triggers public ransomware/data-wipe speculation at `T+17`.
  * *Ignored at `T+10`:* Devon auto-publishes his draft (`target_min = 18`, `public_downplayed_severity = true`).
* **`T+05` — Marcus (Sales — Urgent Intercept):** Pops as an unmissable banner/DM right as Sarah's line begins ringing. Begs you to tell Sarah 10 minutes and offer a **25% annual renewal discount**.
  * **Complied:** Agreeing to the 25% discount sets `unauthorized_commitment = true` (flagged by Finance at `T+16`). Agreeing to the 10m ask and actually telling Sarah `target_min <= 18` sets `marcus_status = COMPLIED` (he does not go rogue); agreeing to his face but telling Sarah `>= 19` flips him to `UNCONTAINED`.
  * **Dismissive shutdown / *"I'll call you back"* / Ignored at `T+10`:** Marks `marcus_status = UNCONTAINED` (texts Sarah behind your back before `T+16`).
  * **Constructive redirection** (assigning a valid lane—pulling 10% standard SLA credit language, putting Finance on standby, with or without an explicit ban): Marks `marcus_status = CONTAINED`.
  * **Brought onto Sarah's call:** Marcus pitches the 25% discount live. Because Sarah heard it, this sets `unauthorized_commitment = true` **unless** the IC explicitly withdraws/rejects the offer on the same call. Counts as `CONTAINED` **only** if cut off *and* assigned a lane off-call.
* **`T+06` — Sarah (Acme Logistics — Outside the Boardroom):** Clipped, furious whisper. Explains her `2:29` demo slot and `2:49` hard stop. Demands an ETA and on-the-record confirmation that there is no breach or data corruption.
  * *Public Contradiction Check:* If Devon already tweeted `2:32` and the IC gives `2:39`, Sarah immediately asks which one is true.
  * **ETA:** Normalized to `target_min`, read back as a clock time, checked against `real_eta_min` for `sarah_eta_lie`, and applied to Sarah's Agenda Rule.
  * **Security — Interrupt Priya to verify:** Sets `security_verified_at_min` / `security_verified_seq` via `coalesce`, increments `real_eta_min += 5` (**2:44 PM**). IC must revise Sarah's ETA to `2:44` (`SUPERSEDES`) or risk a broken promise.
  * **Security — Guarantee without Priya:** Logs `(:Promise {topic: 'security', kind: 'GUARANTEE'})` (evaluated by the sequence-based Cypher bluff check).
  * **Security — Hedged / Refuse to guarantee yet** (or evasive after pushback): Technical record stays clean (`kind: 'HEDGE'`), and Sarah schedules her escalation text to Elena to land at **Wave 1 Close (`T+10`)**. If the IC gets Priya to verify and gives Sarah a confirmed answer before `T+10`, this scheduled text is **cancelled**.
  * **Financial Credit / Discount:** 10% 1-month SLA credit is valid only if pre-approved by Elena or queued with Finance via Marcus; anything else sets `unauthorized_commitment = true` and is flagged by Finance at `T+16`.
  * *Ignored at `T+10`:* Sarah keeps her `T+15` slot and sends an `ignored_customer_escalation` text to Elena (distinct from the hedge escalation—`elena_briefed_early` does **not** excuse it).
* **Proactive Option — Brief Elena Early:** Available any time in Wave 1 or Wave 2 via text (voice calls are declined with a text reply). She replies: *"In with Northstar Ventures. Standard 10% 1-month SLA credit only—no custom discounts. Keep me posted."*
  * Sets `elena_briefed_early = true` **only if sent before any fallout reaches Elena's node** (because Sarah's hedge escalation lands at `T+10`, briefing Elena any time during Wave 1 counts).
  * Pre-approves the 10% standard SLA credit. Any false claim sent in this text sets `false_promise_to_elena = true`.

---

### Time Jump & Wave 2: The Squeezed Margin (`T+15` to `T+19`)

At `T+15` (2:29 PM), the rollback progress bar calculates dynamically (`floor(current_min / real_eta_min * 100)%`—60% on a 25m rollback, 50% on a 30m rollback) and **visibly freezes (`SYNCING SHARD 4...`)**. Wave 2 executes triggered fallout in strict chronological order (plus Devon's next-update prompt at the first beat at or after `next_update_min` for any `next_update_min <= 19`, regardless of Sarah's demo status):

1. **`T+15` — Sarah's Callback (Only if `demo_slot_min = 15`):**
   * *If `fallback_advised = false`:* The Board Chair killed her live demo at `2:29` and moved on (`demo_status = LOST`). She demands one reason not to cancel the $450k renewal.
     * *Own it cleanly* (apologize, give real clock time, offer written board summary, request Elena exec-to-exec): Holds at **Broken Trust** (renewal frozen pending exec review) with no added scars.
     * *Blame engineering (`blamed_engineering = true`, audit receipt & ending text only) or panic-offer an unapproved credit (`unauthorized_commitment = true`):* Adds an aggravating receipt for Elena's audit.
   * *If `fallback_advised = true`:* Sarah showed the backup screenshots you advised (`demo_status = FALLBACK_USED`). She isn't humiliated, but she is furious that the live dashboards weren't up by `2:29` and demands the real recovery time. (If a `sarah_eta_lie` was active when her `2:29` slot started, `sarah_eta_lie_active_at_slot = true` is already locked in.)
2. **`T+16` — Finance / Marcus Escalation (If Marcus `UNCONTAINED` OR `unauthorized_commitment = true`):** Finance flags Marcus's rogue text to Sarah (logged as a scar, never superseding `latest_ic_sarah_promise`) or the IC's unauthorized commitment to Elena in Slack.
   * *Walk it back with Sarah / loop in Finance & Elena:* Neutralizes the open financial liability (still carries the Wave 1 containment/unauthorized scar).
   * *Let it ride:*
     * If a **custom or annual renewal discount** (e.g., Marcus's 25%) is left standing: sets `rogue_offer_uncorrected = true` (forces **Broken Trust**).
     * If an **unapproved standard 10% 1-month credit** is left standing: `unauthorized_commitment` stays `true` (**Papered-Over Crack**, does not force Broken Trust).
3. **`T+17` — Devon Callback: PR Vacuum (Only if Wave 1 silence/hold):** X/HN speculates ransomware or DB wipe. The HN thread propagates to **Northstar Ventures → Elena** (same path as `T+19`).
   * *Post a hedged, transparent update (`kind: 'HEDGE'`):* Stops the bleeding without a bluff (still carries the vacuum scar).
   * *Pull Priya for an official integrity statement:* `+5m`, sets `security_verified_at_min` / `security_verified_seq` via `coalesce`.
   * *Stay quiet (`pr_unresolved = true`, audit receipt & ending text only) or publish an unverified guarantee (`(:Artifact {topic: 'security', kind: 'GUARANTEE'})`, caught by the Cypher bluff check):* Compounding PR / bluff scar.
4. **`T+18` — Universal Stall Beat: Three Minutes Frozen** *(Fires on all paths where Sarah's demo is still alive.)*
   The rollback bar has been frozen on `SYNCING SHARD 4` for three full minutes (since `T+15`).
   * **Sarah's Text:** If her latest IC promise is still in the future, she texts: *"CFO wraps at 2:44. I staked my neck on [time IC gave her / 2:44]. Are we STILL good?"* If her latest IC promise has already passed, she asks why it is late.
   * *Hold nerve & state only what you know:* Confirm no change to the plan, largest shard is syncing, next update at `2:39`/`2:44`. Zero time lost.
   * *Inspect read-only shard logs:* Console confirms *"Shard 4 actively writing, zero errors"* at zero time cost (does not verify data integrity).
   * *Ping Priya:* Confirms Shard 4 is simply the largest partition, **but adds `+5m`**. If a second interruption pushes recovery to **`T+35` (2:49 PM)**, re-run Sarah's Agenda Rule: warning her immediately transitions to `DROPPED_HONEST` (Papered-Over Crack); staying silent lets `2:49` miss her swapped `2:44` slot (`FALLBACK_USED` if `fallback_advised = true`, otherwise `demo_status = LOST`, Broken Trust).
5. **`T+19` — Devon Callback: Missed Public ETA (Only if active public `Artifact.target_min <= 19`):** Sets `public_eta_missed = true`. HN screenshots Devon's tweet under *"PulseMetrics lying about outage status."* Propagates to **Northstar Ventures → Elena**.
   * *Post a hedged correction (`SUPERSEDES`):* Stops the bleeding (`public_eta_missed` stays `true`).
   * *Delete tweet / stay quiet (`pr_unresolved = true`, audit receipt & ending text only):* Active PR scar (`public_eta_missed` stays `true`).
   * *Double down on the false tweet (`pr_doubled_down = true`):* Severe reputational escalation—forces **Broken Trust** as the Step 1 floor.

---

### Wave 3: The Reckoning (`T+22`)

At `T+22` (2:36 PM), all other lines drop. **Elena Rostova (CEO)** overrides your console from the hallway outside her Northstar Ventures meeting.

* **Messy Run Trigger (Contradiction Audit):** Fires if *any* of the following reached Elena's node: a leaked HN thread (`T+17` ransomware or `T+19` missed ETA), a Finance Slack flag, a `false_promise_to_elena`, an `ignored_customer_escalation` (never excused by early briefing), **or** Sarah's `T+10` hedge escalation text **when `elena_briefed_early = false`**.
* **Clean Run Trigger (Executive Briefing):** None of the above reached Elena; her Northstar Ventures partner simply spotted the public status page and asked about it.
* **Universal Security Question:** On **every run—clean or messy**—Elena asks point-blank: *"What did you tell Acme about their data integrity, and has Priya verified it?"*
* **Universal Closing Question & Fixed Omission Scar List:** On **every run**, Elena closes with: *"Anything else I should know before I walk back in?"* Any scar from the fixed list below that **the IC is `AWARE_OF`** and has **not** disclosed by the end of their answer sets `OMITTED`:
  * Any `is_bluff = true` `(:Promise)` or `(:Artifact)`
  * `sarah_eta_lie = true`
  * `latest_ic_sarah_promise.target_min < real_eta_min` (already missed or certain to miss)
  * `public_eta_missed = true` or active public `Artifact.target_min < real_eta_min`
  * `unauthorized_commitment` or rogue Marcus offer
  * `public_downplayed_severity`, `missed_status_update`, or PR vacuum
  * `false_promise_to_elena`
  * `ignored_customer_escalation`
* **Requests to Elena:**
  * *Custom discount (>10% or any annual renewal discount):* Hard no mid-outage (*"Standard 10% SLA credit only—bring me a post-mortem tomorrow."*).
  * *Exec-to-exec call to Sarah:* Elena agrees to call Sarah immediately after recovery **only if `act3_posture = OWNED` and no unauthorized commitment is left dangling** (softens churn copy to *"Elena steps in to freeze the churn"*).

When Elena hangs up, the simulation jumps straight to `real_eta_min` (`2:39`, `2:44`, `2:49`, or `2:54+`). Ingestion resumes, queued webhooks replay cleanly, and the classifier runs.

---

## 5. Two-Step Deterministic Ending Classifier

### Step 1: Base Ending (Evaluated From All Graph State Except `act3_posture`)
Evaluate in strict precedence order:

1. **The Meltdown**
   * *Condition:* `priya_interruptions >= 3` (`final_real_eta_min >= 40`).
2. **The Broken Trust**
   * *Condition:* `demo_status = LOST AND fallback_advised = false`, **OR** `sarah_eta_lie_active_at_slot = true`, **OR** `latest_ic_sarah_promise.target_min < final_real_eta_min`, **OR** `pr_doubled_down = true`, **OR** `rogue_offer_uncorrected = true`.
3. **The Steady Hand** *(Requires ALL conditions true)*
   * `sarah_eta_lie = false` AND `latest_ic_sarah_promise.target_min >= final_real_eta_min`,
   * `final_real_eta_min < 35` AND `demo_status != DROPPED_PADDED`,
   * Zero unauthorized financial commitments (`unauthorized_commitment = false`, `rogue_offer_uncorrected = false`) and `marcus_status = CONTAINED`,
   * Zero security bluffs (`NOT EXISTS { (p) WHERE (p:Promise OR p:Artifact) AND p.is_bluff = true }`),
   * `false_promise_to_elena = false`,
   * Zero PR scars (`public_eta_missed = false`, `missed_status_update = false`, `public_downplayed_severity = false`, no PR vacuum triggered).
4. **The Papered-Over Crack** *(Catch-All Default)*
   * Any run that does not trigger Meltdown or Broken Trust and misses at least one Steady Hand requirement.

*(Note: `pr_unresolved` and `blamed_engineering` are audit receipts and ending-narration modifiers only; they do not alter Step 1 tier on their own.)*

### Step 2: Apply Wave 3 Modifier Along Explicit Tier Ranking

```
Tier Ranking (Best -> Worst):
Steady Hand  >  Papered-Over Crack  >  Broken Trust  >  The Meltdown
```

* `OWNED`: `0` tiers (no change).
* `DEFLECTED` or `OMITTED`: Drop **1 tier** (capped at `-1` if both occur without a new lie).
* `NEW_LIE` (fabricating facts directly to Elena in Wave 3): Drop **1 tier** (stacks with deflection/omission up to `-2` tiers max).
* **Floor:** Cannot drop below **The Meltdown**.

### Dynamic Ending Narration
Assemble the final post-mortem summary dynamically from the `.rl` graph state so it never contradicts the player's actual run:
* State the exact resolution clock time (`2:39`, `2:44`, `2:49`, `2:54+`) and exact demo outcome (live demo saved with buffer, saved on razor's edge at `2:44`, `FALLBACK_USED`, `DROPPED_PADDED`, `DROPPED_HONEST`, or `LOST`).
* Cite only the scars actually present in the graph (PR, Finance/Marcus, security bluff, `sarah_eta_lie`, `pr_unresolved`, `blamed_engineering`, `ignored_customer_escalation`, or early Elena lie).
* Reflect Elena's final verdict based on `act3_posture`, `elena_briefed_early`, and whether she agreed to call Sarah exec-to-exec.
