# Review log

Whether each reviewer earns its turn (docs/WORKFLOW_PLAN.md §5). Rows are
added by `/step-build` when a step is done; a brief is changed from this
evidence, in its own diff.

## Findings per step and reviewer

Outcome counts come from the step's decisions tables: accepted, rejected,
wrong (checked WRONG and not accepted), deferred.

| Step | Reviewer | Raised | Accepted | Rejected | Wrong | Deferred |
|---|---|---|---|---|---|---|
| Phase 4 step 4 | plan-reviewer | 8 | 8 | 0 | 0 | 0 |
| Phase 4 step 4 | code-reviewer | 3 | 2 | 0 | 0 | 1 |
| Phase 4 step 4 | quality-reviewer | 9 | 9 | 0 | 0 | 0 |
| Phase 4 step 5 | plan-reviewer | 6 | 4 | 2 | 0 | 0 |
| Phase 4 step 5 | code-reviewer | 2 | 2 | 0 | 0 | 0 |
| Phase 4 step 5 | quality-reviewer | 3 | 2 | 1 | 0 | 0 |
| Phase 4 step 6 | plan-reviewer | 10 | 9 | 1 | 0 | 0 |
| Phase 4 step 6 | code-reviewer | 2 | 2 | 0 | 0 | 0 |
| Phase 4 step 6 | quality-reviewer | 12 | 12 | 0 | 0 | 0 |

## Plan size (P2)

Plan lines: the step section, from its heading to the next `## `. App
lines: added + deleted in app/ for the step.

| Step | Plan lines | App lines | Ratio |
|---|---|---|---|
| Phase 4 step 3 (baseline, before the skills) | 336 | 74 | 4.5 |
| Phase 4 step 4 | 373 | 411 | 0.9 |
| Phase 4 step 5 (app/runlock.py is new, so counted by wc, not numstat) | 168 | 36 | 4.7 |
| Phase 4 step 6 | 386 | 92 | 4.2 |

## Escaped

Problems found after review - by the human, a test, a broken guard or a
live run - and which reviewer's lens should have caught them.

| Step | Problem | Found by | Lens that should have caught it |
|---|---|---|---|
| Phase 4 step 4 | The dry-run check repeated at every write call site (H1) | human | quality-reviewer (reuse) |
| Phase 4 step 4 | Whose fault an error is, decided in six separate `except` ladders (H2) | human | quality-reviewer (simplicity) |
| Phase 4 step 4 | Writers mixing label ids and names, reading a message's labels up to three times (H3) | human | quality-reviewer (simplicity) |
| Phase 4 step 4 | `classify_and_label` bypassing `_modify`: C5 was raised, but recommended as (b) by the coordinator | human | the coordinator's recommendation, not a reviewer |
