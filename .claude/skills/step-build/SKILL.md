---
name: step-build
description: Build the current phase step exactly as its agreed section says, test it, break its guards, have code-reviewer and quality-reviewer review the diff, check every finding, and present them for the human to decide. Never commits.
argument-hint: "[step]"
disable-model-invocation: true
---
# /step-build

Step argument, empty means the Build order decides: "$ARGUMENTS"

## Locate

- The phase is CLAUDE.md's `**Current phase:` line; the plan is the
  `docs/PHASE<P>_PLAN.md` it names. An argument that is not one integer:
  stop and say so.
- Read the plan bounded (docs/WORKFLOW_PLAN.md §2): `grep -n '^#'`, then by
  line range - the amendment log, every decisions table, the numbered
  section(s) the step covers, the Build order, and the step's own section.
- The step is the argument, else the Build order's `**Current step:` line.

## State

Done is read from the Build order (the step's item carries `**Done`), not
from the Status line, which stays AGREED once a step is built.

| State | Do |
|---|---|
| done | stop: "step N is done; the current step is M" |
| no `## Step N implementation` | stop: "no agreed plan for step N; run `/step-plan`" |
| `**Status: DRAFT` | stop: "step N's plan is not agreed; run `/step-plan`" |
| `**Status: AGREED`, and `.claude/reviews/p<P>-s<N>-build-*` exists | stop: "step N is already built and reviewed; give your decisions, or say to rebuild" |
| `**Status: AGREED` | build (1-8) |

A refusal stops and names the command to run. It never runs the other skill.

## Build

1. Keep `git status --porcelain` from before the first edit: P2 counts only
   this step's app/ change. Read the section and every file it touches.
   Build exactly that. A needed departure stops the build and is raised,
   never decided quietly.
2. `uv run ruff check` and `uv run pytest -q`, until green. Re-run any
   real-data check the section names, through the built code, printing
   counts only, and compare it with the expected result written there; a
   mismatch stops the step. Never Read or `cat` anything under `data/`.
3. For each row of **Guards to break**: copy the file to the scratchpad,
   make the break, run `uv run pytest -q`, record how many fail, copy it
   back, and `cmp` it against the copy. Zero failures is a finding. A
   `cmp` difference stops everything and is reported first.
4. Record `### Changed during build, <date>` if anything changed, one line
   per item.
5. Review. Take the snapshot, then start `code-reviewer` and
   `quality-reviewer` in parallel (both in one message), each with only
   "Phase P, step N". If the section's `**Process:` is light,
   `code-reviewer` alone. When both have finished, take the snapshot again:

   ```
   { git status --porcelain --untracked-files=all; git ls-files -z -m -o --exclude-standard | xargs -0 -r sha256sum 2>&1; } | sha256sum
   ```

   If the two differ, report it first, with `git status` and the diff of
   the changed paths, before any finding.
6. Check every finding against the code, the installed source under
   `.venv`, or a cheap run (a test, a one-off script), as **CONFIRMED**,
   **PARTLY** (true, but the impact or fix is wrong) or **WRONG**, always
   with the evidence. Never drop one. Each PARTLY or WRONG goes back once
   to the reviewer that raised it with SendMessage (by the id its start
   returned), carrying the evidence. Take the snapshot before and after
   that too. Its reply is final: whatever is still disputed goes to the
   human as disputed.
7. Save each raw review once there are no more replies:
   `.venv/bin/python .claude/scripts/save_review.py <the agent's output
   file> .claude/reviews/p<P>-s<N>-build-code.md` (and `-build-quality.md`).
   If that name exists, add `-2`, `-3`. If the script refuses, say so -
   never retype the review.
8. Present (below), and stop.

## Present

Number every finding C1, C2, ... - code-reviewer's, then quality-reviewer's,
then each zero-failure guard (reviewer `guard`) - then:

```
## Findings — Phase P step N — code-reviewer (<count>), quality-reviewer (<count>)
Raw: .claude/reviews/p<P>-s<N>-build-code.md, .claude/reviews/p<P>-s<N>-build-quality.md

### C1 · code-reviewer · <reviewer's Kind>
Reviewer: <the claim, as written>
Checked:  CONFIRMED | PARTLY | WRONG — <evidence>
Rebuttal: <the reviewer's one reply, verbatim; only if sent>
Recommend: <fix as suggested | other fix | reject | defer to step M>.  Would change if: <fact>
Kind: mechanical | design

## Summary
| # | Reviewer | Checked | Rebutted | Recommend | Kind |
|---|---|---|---|---|---|

Reply per id (e.g. "C1 yes, C2 reject, C3 defer to step 6"), or
"mechanical as recommended" for every mechanical row at once.
```

**mechanical** is no behaviour or plan change: a comment, a docstring, a
missing test for an agreed rule. **design** is anything else. Both kinds
wait for the human.

## After the decisions

1. Apply only what the human accepted. `uv run ruff check` and
   `uv run pytest -q` again. No second review round unless the human asks
   for one on a finding whose fix was a design change.
2. In the section:
   - `### Decisions taken (code review, <date>)`:
     `| # | Reviewer | Finding | Outcome | Change |`, every finding, where
     Outcome is accepted, rejected, wrong or deferred;
   - `### Recorded when done`: the test count, each guard break and how
     many failed, each real-data check against its expected result.
3. In the Build order: `**Done <date>**` on the step's item, with one line
   on what it produced; move `**Current step:` to the next step.
4. In `docs/REVIEW_LOG.md`:
   - one row per reviewer for this step, plan-reviewer's taken from the
     section's plan-review table;
   - the plan-size row (P2): the section's lines, from its heading to the
     next `## `, over app/ lines changed (added + deleted in
     `git diff --numstat HEAD -- app/`). If app/ was already changed
     before step 1, say so rather than count it;
   - anything the human reports that review missed goes under **Escaped**,
     with the lens that should have caught it.
5. Hand over, and run no git command that changes state:
   - `git diff --stat`;
   - the order to read the diff in: the section, then the logic, then the
     tests;
   - a proposed commit message: a subject line, and a body listing what
     changed and the decision ids it rests on.
