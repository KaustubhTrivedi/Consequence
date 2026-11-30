# Issue tracker: beads

Issues and specs for this repo live in [beads](https://github.com/steveyegge/beads), a local, git-backed issue tracker with first-class dependencies. Use the `bd` CLI for all operations, and pass `--json` when you need to parse output.

If `bd` reports no database (no `.beads/` directory), the repo hasn't been initialised yet. Stop and ask the user to run `bd init`; don't initialise it yourself.

## Conventions

- **Create an issue**: `bd create "<title>" -t <bug|feature|task|epic|chore|decision> -p <0-4> -d "<description>"`. For multi-line bodies use `--body-file -` with a heredoc. Add `--acceptance "..."` for acceptance criteria and `-l <label>,<label>` for labels.
- **Read an issue**: `bd show <id> --json` (add `--thread` for comments).
- **List issues**: `bd list --json`, filtered with `--label`/`--status`/`--type` as needed. `bd ready --json` lists open issues with no open blockers.
- **Make an issue a child of a parent**: `bd create "<title>" --parent <parent-id> ...`, or `bd update <child> --parent <parent-id>` afterwards. List children with `bd children <parent-id>`.
- **Blocking**: `bd dep add <blocked-id> <blocker-id>` (equivalently `bd dep <blocker-id> --blocks <blocked-id>`), or `--deps <blocker-id>` on `bd create`. An issue is unblocked when every blocker is closed; `bd ready` already applies this rule.
- **Count open blockers**: `bd dep list <id> --json`, counting blockers whose status isn't `closed`. `bd ready --explain` shows why an issue is or isn't ready.
- **Comment on an issue**: `bd comment <id> "..."` (or `--stdin` / `--file` for long text).
- **Apply / remove labels**: `bd label add <id> <label>` / `bd label remove <id> <label>` (or `bd update <id> --add-label <label>`).
- **Close**: `bd close <id> --reason "..."`. The reason is the closing explanation.

## Pull requests as a triage surface

**PRs as a request surface: no.** _(beads tracks issues only; external PRs on GitHub aren't pulled into triage.)_

## When a skill says "publish to the issue tracker"

Create a beads issue with `bd create`.

## When a skill says "fetch the relevant ticket"

Read it as in **Read an issue** above.

## Wayfinding operations

Used by `/wayfinder`. The **map** is a single epic with **child** issues as tickets.

- **Map**: an epic labelled `wayfinder:map`, holding the Notes / Decisions-so-far / Fog body. `bd create "<title>" -t epic -l wayfinder:map --body-file -`.
- **Child ticket**: an issue created with `--parent <map-id>`, labelled `wayfinder:<type>` (`research`/`prototype`/`grilling`/`task`). Once claimed, it is assigned to the driving dev.
- **Blocking**: see **Blocking** under Conventions.
- **Frontier query**: `bd ready --parent <map-id> --json`, keeping only unassigned issues, in map order; the first wins.
- **Claim**: `bd update <id> --claim` (sets assignee and `in_progress`), the session's first write.
- **Resolve**: `bd close <id> --reason "<answer>"`, then append a context pointer (gist + id) to the map's Decisions-so-far with `bd update <map-id> --body-file -`.
