---
name: step-plan
description: Draft the current phase step's implementation section, have plan-reviewer review it, check every finding, and present them for the human to decide. Writes no code.
argument-hint: "[step]"
disable-model-invocation: true
---
# /step-plan

Step argument, empty means the Build order decides: "$ARGUMENTS"

## Locate

- The phase is CLAUDE.md's `**Current phase:` line; the plan is the
  `docs/PHASE<P>_PLAN.md` it names. An argument that is not one integer:
  stop and say so.
- Read the plan bounded (docs/WORKFLOW_PLAN.md §2): `grep -n '^#'`, then by
  line range - the amendment log, every decisions table, the numbered
  section(s) the step covers, the Build order, the step's own section, and
  the newest finished step section for its headings, not its length.
- The step is the argument, else the Build order's `**Current step:` line.

## State

Done is read from the Build order (the step's item carries `**Done`), not
from the Status line, which stays AGREED once a step is built.

| State | Do |
|---|---|
| done | stop: "step N is done; the current step is M" |
| no `## Step N implementation` | draft (1-6) |
| `**Status: DRAFT` | continue: record any answers given in this chat, then re-present only what is open |
| `**Status: AGREED` | stop: "step N is agreed; run `/step-build`" |

A refusal stops and names the command to run. It never runs the other skill.

## Draft

1. Read CLAUDE.md, the plan as above, every file the step touches, and every
   consumer of what it changes (search with `grep -rn` through Bash).
2. A read-only check against real data (the mailbox, the log): first write
   into the section the expected result and what would stop the step; then
   run it as a script in the scratchpad, through app code, printing counts
   only. Never Read or `cat` anything under `data/`.
3. Write `## Step N implementation` into the plan with
   `**Status: DRAFT <date>.**`, and next, `**Process: full|light**`, chosen
   by CLAUDE.md → How we work, full if in doubt. A light section is about
   40 lines. Use the newest finished section's layout,
   following CLAUDE.md → Plan style, including its size budget. Add:
   - **What reading the code turned up** names what is reused.
   - **Guards to break:** each rule the step adds that a test must catch,
     and how to break it (widen a tuple, drop a check, invert a condition).
   - Each **design question**: the recommendation, the rejected options,
     and **Would change if:** - the fact or measurement that would flip it.
4. Light process: skip 4-6, and present the section and its design
   questions instead of findings. Full process: review. Take the snapshot,
   start `plan-reviewer` with only
   "Phase P, step N", and when it finishes take the snapshot again:

   ```
   { git status --porcelain --untracked-files=all; git ls-files -z -m -o --exclude-standard | xargs -0 -r sha256sum 2>&1; } | sha256sum
   ```

   If the two differ, report it first, with `git status` and the diff of
   the changed paths, before any finding.
5. Check every finding against the code, the installed source under
   `.venv`, or a cheap run, as **CONFIRMED**, **PARTLY** (true, but the
   impact or fix is wrong) or **WRONG**, always with the evidence. Never
   drop one. For each CONFIRMED or PARTLY, search the section for the same
   pattern elsewhere (the other writer, the other caller, the sibling test)
   and name every other place in its Checked line, so one decision fixes
   them all. Each PARTLY or WRONG goes back once to the same reviewer with
   SendMessage (by the id its start returned), carrying the evidence. Take
   the snapshot before and after that too. Its reply is final: whatever is
   still disputed goes to the human as disputed.
6. Save the raw review once there are no more replies:
   `.venv/bin/python .claude/scripts/save_review.py <the agent's output
   file> .claude/reviews/p<P>-s<N>-plan.md`. If that name exists, add
   `-2`, `-3`. If the script refuses, say so - never retype the review.
7. Present (below), and stop.

## Present

Number the findings R1, R2, ... in the reviewer's order, then:

```
## Findings — Phase P step N — plan-reviewer (<count>)
Raw: .claude/reviews/p<P>-s<N>-plan.md

### R1 · plan-reviewer · <reviewer's Kind>
Reviewer: <the claim, as written>
Checked:  CONFIRMED | PARTLY | WRONG — <evidence>
Rebuttal: <the reviewer's one reply, verbatim; only if sent>
Recommend: <fix as suggested | other fix | reject | defer to step M>.  Would change if: <fact>
Kind: mechanical | design

## Summary
| # | Reviewer | Checked | Rebutted | Recommend | Kind |
|---|---|---|---|---|---|

Reply per id (e.g. "R1 yes, R2 reject, R3 defer to step 6"), or
"mechanical as recommended" for every mechanical row at once.
```

**mechanical** is no behaviour or plan change: wording, a missing test for
an agreed rule. **design** is anything else. Both kinds wait for the human.
Open design questions from the section follow the summary, each with its
recommendation.

## Answers

As the human answers, in this chat or a later one:
- apply each accepted finding to the section; nothing is applied unasked;
- record the design question answers where the questions are;
- add or extend `### Decisions taken (plan review, <date>)`:
  `| # | Reviewer | Finding | Outcome | Change |`, where Outcome is accepted,
  rejected, wrong or deferred, and every finding gets a row;
- when nothing is open, set `**Status: AGREED <date>.**` and say
  "agreed; run `/step-build`".

This skill writes no code and runs no git command that changes state.
