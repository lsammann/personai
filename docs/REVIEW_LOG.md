# Review log

Whether each reviewer earns its turn (docs/WORKFLOW_PLAN.md §5). Rows are
added by `/step-build` when a step is done; a brief is changed from this
evidence, in its own diff.

## Findings per step and reviewer

Outcome counts come from the step's decisions tables: accepted, rejected,
wrong (checked WRONG and not accepted), deferred.

| Step | Reviewer | Raised | Accepted | Rejected | Wrong | Deferred |
|---|---|---|---|---|---|---|

## Plan size (P2)

Plan lines: the step section, from its heading to the next `## `. App
lines: added + deleted in app/ for the step.

| Step | Plan lines | App lines | Ratio |
|---|---|---|---|
| Phase 4 step 3 (baseline, before the skills) | 336 | 74 | 4.5 |

## Escaped

Problems found after review - by the human, a test, a broken guard or a
live run - and which reviewer's lens should have caught them.

| Step | Problem | Found by | Lens that should have caught it |
|---|---|---|---|
