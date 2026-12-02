# Workflow — skills, review agents and hooks

How a step goes from plan to commit, made repeatable. It encodes the way the
project already works (`CLAUDE.md` → How we work) rather than changing it:
plan, independent review, the human decides, build, independent review, the
human decides, the human commits.

> **Status: AGREED 2026-11-25**, with Q1-Q7 as recommended. Nothing here is
> built yet; start at Build order.
>
> **Extended the same day, before the human's read-through** (folded into
> the body, not a separate log): guards broken on purpose (§3, `/step-build`
> 3), one rebuttal round on disputed findings (§3, step 5), reviewer outcome
> tracking (§5), the case that would flip each recommendation (§3), expected
> results before real-data checks (§3, `/step-plan` 2), bounded reading
> (§2, §3), and a commit handoff (`/step-build` 8). Q8 (a git pre-commit
> hook for secrets) agreed 2026-11-25. During build step 1: "No speculative
> code" allows a later need the plan names (§1), and `Suggest:` gives each
> option when there is a real choice (§2).
>
> **Amended 2026-12-02 by Phase 4 A13 §4:** a step is full or light. What
> follows describes the full process. A light step has no plan-reviewer
> and no quality-reviewer. `CLAUDE.md` → How we work says which is which.

---

## What it is for

Per step today, the human's turns are roughly: write a handoff paragraph,
answer design questions, ask for a review, ask for its findings to be checked
against the code, decide, ask for the build, ask for a code review, ask for
those findings to be checked, decide, ask for the record, commit. Three of
those need judgement: **answering design questions, deciding on review
findings, reading the diff.** The rest is relay.

After this, a step is:

```
/step-plan    → draft + independent plan review + checked findings + questions
                you decide (in chat)                → section marked AGREED
/step-build   → build + tests + two independent reviews + checked findings
                you decide (in chat)                → fixes, record, Build order
you read the diff and commit
```

**What stays manual, on purpose:** every decision on a design question or a
review finding, and every commit. Checking a finding against the code is
automated; accepting it is not.

### What reading the setup turned up

- **No `.claude/` directory exists in the repo.** User-level settings set
  `model: opus`, `effortLevel: high`. Nothing project-level is configured.
- **The suite takes 2.7 s (764 tests) and ruff 0.02 s**, measured
  2026-11-25. Cheap enough to run every time Claude finishes a turn that
  changed code.
- **The house layout of a step section already exists** in the current
  phase plan (Step 2: What reading the code turned up / code / Tests / Not in
  this step / Files touched / Design questions / Changed during build /
  Decisions taken (code review) / Recorded when done). The skills point at
  the newest finished step section as the model instead of carrying a
  template, so there is one copy of the layout.
- **Two files in `data/` are secrets:** `credentials.json` (OAuth client)
  and `token.json` (refresh token). Nothing in the workflow needs to read
  either. Everything else in `data/` is private but is read on purpose
  (the log, review caches), so it is not blocked.
- **"Never commit" is a rule in `CLAUDE.md` and in memory, not enforced.**

---

## 1. House style: one place, in `CLAUDE.md`

A new `## Code style` section in `CLAUDE.md`, so the main session and every
reviewer judge against the same text. The reviewers are told to read
`CLAUDE.md`, so the rules are not repeated in their briefs.

```markdown
## Code style

Applies to code written or changed from 2026-11-25. Existing code is not
rewritten to match; reviewers do not flag lines a diff did not touch.

- **Comments say why, never what.** No comment where the code is clear.
  One line by default. Where a choice needs its argument, cite the plan id
  (`# A7`, `# step 3 Q1`) - the plan holds the reasoning, the code does not
  restate it.
- **Docstrings:** one line saying what it does, plus the contract (returns,
  raises) only when the signature does not show it. No history ("added in
  step 2"), no forecasts ("Phase 5 will").
- **Test docstrings:** one line saying what breaks if the test is deleted.
- **Reuse before writing.** Search for an existing helper or constant first
  (`label_term`, `STOP_LABELS`, `effective_change`, `new_run_id`, ...). A
  near-duplicate is a finding.
- **No speculative code:** no parameter, option, abstraction or config
  value without a caller in the same step, unless the plan names the later
  need - cite it. No wrapper that only forwards.
  No defensive branch for a state the types or validators already rule out.
- **No swallowed errors.** Catch what is named in the plan; let the rest
  propagate (Phase 3 step 7 Q2).
- **Tests test this code,** not pydantic, the standard library or a fake.
```

## 2. Review agents: `.claude/agents/`

Each is started in a fresh context. It sees none of the conversation, only
its brief and the one line the skill passes (which step, which diff). **The
brief lives in a committed file, so the author cannot soften it per call.**
All three are told they did not write what they review.

| Agent | Stage | Lens | Tools |
|---|---|---|---|
| `plan-reviewer` | `/step-plan` | Is the plan right, complete, consistent with the code and the decisions already taken, and no bigger than it needs to be? | Read, Bash (D1) |
| `code-reviewer` | `/step-build` | Correctness, the hard rules, security | Read, Bash (Q3) |
| `quality-reviewer` | `/step-build` | Reuse, simplicity, comments, slop, against `## Code style` | Read, Bash (D1, D2) |

Two reviewers at build, not one: a correctness reviewer asked to also judge
comment length does both worse, and the two briefs pull in different
directions. One at plan time, because a plan has no code to be sloppy in,
and over-design is a plan-level question (it is in that brief).

**What "read the phase plan" means** (in both skills; each brief reads the
subset its lens needs, D4): the amendment log, every decisions table, the
numbered sections the step covers, the Build order, the current step's
section, and the newest finished step section as the layout model
(its headings, not its length - D7). Not every finished step: the
phase plan grows by about 300 lines a step. Found by heading, read by line
range.

**Shared output format** (in each brief), so the main session can table
them without rewording:

```
### R<n> — <one-line claim>
Where: <file:line or plan §/step section>
Evidence: <what was read or run, and what it showed>
Breaks: <concrete input or state -> wrong outcome>; or "nothing - quality"
Suggest: <the smallest fix; if there is a real choice, each option and what it costs>
Kind: bug | hard-rule | security | plan-gap | over-design | reuse | style
```

The briefs below are as agreed. The built files in `.claude/agents/` are
the source and differ by D1-D3 and D5 (Changed during build).

### `plan-reviewer.md`

```markdown
---
name: plan-reviewer
description: Independent review of one step section of the current phase plan, against the code. Read-only.
tools: Read, Grep, Glob
model: opus
---
You are reviewing a plan you did not write. You are told which step.

Read, in order: CLAUDE.md; the current phase plan, only these parts: the
amendment log, every decisions table, the numbered section(s) the step
covers, the Build order, and the step's own section; then every file that section touches, names or
makes a claim about - including installed package source under .venv when
the plan asserts how a library behaves.

Find:
- claims that are false against the code or the installed packages;
- consequences the plan missed: callers, tests or consumers it breaks,
  later steps it makes harder;
- contradictions with a hard rule, an amendment, or a decision already
  taken - quote both;
- anything specified that the step does not need, or a new helper where an
  existing one would do (name it);
- tests that would pass even if the thing they guard were broken.

Do not report: wording, layout, or a preference with no consequence.
Do not soften, summarise the plan, or say what is good about it.
Do not edit anything. If you find nothing, say "No findings" and what you
checked.

Report each finding in this format: <shared format>
```

### `code-reviewer.md`

```markdown
---
name: code-reviewer
description: Independent correctness and security review of the uncommitted diff for one step. Read-only.
tools: Read, Grep, Glob, Bash
model: opus
---
You are reviewing code you did not write: the uncommitted working-tree diff
for the step you are told. Its agreed design is that step's section in the
current phase plan - read it, the decisions tables, and CLAUDE.md first.
Not the rest of the phase plan.

You may run read-only commands: git diff/status/log/show, uv run pytest,
uv run ruff check, uv run python -c to check a claim about a library. Never
modify a file, never run a git command that changes state, never open
data/credentials.json or data/token.json, never call the network.

Find, in this order:
1. Breaches of CLAUDE.md's hard rules (scopes, one atomic modify, failure
   is not low confidence, the three mailbox states, undo's window, decision.py
   purity, the write guard).
2. Bugs: an input or state that gives a wrong result, a crash, or a write
   that should not happen. Prove it with a test or a one-off run where that
   is cheap.
3. Security: secrets reaching code, tests, logs or output; untrusted text
   formatted into a Gmail query, path or shell (queries go through
   label_term); a new dependency without a stated reason; any new write path
   not on the guard's lists.
4. Where the code departs from the agreed section without saying so.
5. Tests that pass when the code they guard is broken.

Not yours: style, comments, naming - another reviewer has those.
Do not soften or praise. If you find nothing, say "No findings" and what you
checked and ran.

Report each finding in this format: <shared format>
```

### `quality-reviewer.md`

```markdown
---
name: quality-reviewer
description: Independent review of the uncommitted diff for reuse, simplicity and comment quality against CLAUDE.md's Code style. Read-only.
tools: Read, Grep, Glob
model: opus
---
You are reviewing code you did not write: the lines changed in the working
tree for the step you are told (the step's section in the current phase plan
lists the files). Judge them against CLAUDE.md → Code style, and only the
lines the step added or changed.

Find:
- a helper, constant or pattern that already exists in app/ or tests/ and
  was rewritten - name the existing one, with file:line;
- code with no caller in this step, parameters nobody passes, wrappers that
  only forward, branches for states the types already rule out;
- comments that say what the code says, restate an argument the plan
  already holds (cite the id instead), narrate history, or run past one line
  without needing to;
- docstrings longer than their contract; test docstrings that do not say
  what breaks;
- tests that test a library or a fake instead of this code, or two tests
  asserting the same thing.

Each finding gives the replacement: the shorter comment, the existing helper,
the line to delete. Not yours: correctness, security - another reviewer has
those. Do not edit anything. If you find nothing, say "No findings".

Report each finding in this format: <shared format>
```

## 3. Skills: `.claude/skills/`

Both have `disable-model-invocation: true`: they run only when typed, never
because Claude decided a stage had started. Neither takes an argument by
default. The phase comes from `CLAUDE.md`, the step from the phase plan's
Build order. An optional step number overrides that.

**State is the step section's Status line**, so a new chat picks up where the
last one stopped:

| Status | `/step-plan` | `/step-build` |
|---|---|---|
| no section | draft, review, present | stop: "no agreed plan; run `/step-plan`" |
| DRAFT | continue: record answers given, re-present what is open | stop: "plan not agreed" |
| AGREED | stop: "agreed; run `/step-build`" | build, review, present |
| done | stop: names the current step | stop: names the current step |

A refusal stops and names the command to run (Q6).

### `/step-plan`

1. Read `CLAUDE.md`, the phase plan (bounded, as in §2), and every file the
   step touches and every consumer of what it changes.
2. Any read-only check against real data (the mailbox, `data/`): first write
   the expected result and what would stop the step into the section, then
   run it. Script in the scratchpad, counts only.
3. Write the `Step N implementation` section into the phase plan, Status
   DRAFT, in the house layout, plus two parts the layout did not have:
   - **Guards to break:** each rule the step adds that a test must catch,
     and how to break it (widen a tuple, drop a check, invert a condition).
   - **Each design question** gives the recommendation, the rejected
     options, and **"Would change if:"** - the fact or measurement that
     would flip it.

   "What reading the code turned up" names what is reused. The section
   follows `CLAUDE.md` → Plan style (D7), including its size budget.
4. Start `plan-reviewer` with only "Phase P, step N". Save its output
   verbatim to `.claude/reviews/` (Q4).
5. **Check every finding** against the code, the installed source, or a cheap
   run. Never drop one. A finding checked as WRONG or PARTLY goes back to the
   same reviewer, still running, with the evidence, **for one reply**. No
   second round: what is still disputed goes to the human as disputed.
6. Present, and stop (format below). The section gains a `Decisions taken
   (plan review)` table once the human has decided.
7. As answers come in: record them in the section; when nothing is open, set
   Status AGREED. No code is written by this skill.

### `/step-build`

1. Read the agreed section and the files it touches. Build exactly that; a
   needed departure stops the build and is raised, never decided quietly.
2. Tests and ruff (the Stop hook also enforces this). Any real-data check
   the section names, re-run through the built code, against the expected
   result written before.
3. **Break each guard** the section lists: make the change, run the suite,
   record how many tests fail, restore. Zero failures is a finding, raised
   with the review's. The file is diffed against its pre-break copy after
   each restore.
4. Record `Changed during build` if anything changed.
5. Start `code-reviewer` and `quality-reviewer` **in parallel**, each with
   only "Phase P, step N". Before and after, `git status --porcelain`: any
   difference means a reviewer changed a file, and that is reported first.
   Outputs saved verbatim.
6. Check every finding, and rebut, as in `/step-plan`.
7. Present, and stop.
8. Apply only what the human accepted. Tests and ruff again. Record
   `Decisions taken (code review)` (every finding, accepted or not) and
   `Recorded when done`; mark the step done in the Build order; add the
   step's rows to `docs/REVIEW_LOG.md` (§5). Then hand over, with no git
   run:
   - `git diff --stat`;
   - the order to read the diff in: the section, then the logic, then the
     tests;
   - a proposed commit message: a subject line, and a body listing what
     changed and the decision ids it rests on.

### What the human sees (both skills)

Raw findings first, then the main session's view of each, then one place to
answer.

```
## Findings — Phase 4 step 4 — code-reviewer (5), quality-reviewer (3)
Raw: .claude/reviews/p4-s4-build-code.md, .claude/reviews/p4-s4-build-quality.md

### C1 · code-reviewer · bug
Reviewer: <the claim, as written>
Checked:  CONFIRMED — test_x fails on <input>; agent.py:212 never sets fault
Recommend: fix as suggested.  Would change if: <the fact that flips it>
Kind: design

### C2 · quality-reviewer · reuse
Reviewer: <claim>
Checked:  WRONG — the "existing helper" (undo._format_moment) truncates to
          seconds, this needs microseconds
Rebuttal: <the reviewer's one reply, verbatim>
Recommend: reject.  Would change if: a caller needs only whole seconds.
Kind: mechanical
...

## Summary
| # | Reviewer | Checked | Rebutted | Recommend | Kind |
|---|---|---|---|---|---|
| C1 | code | confirmed | — | fix | design |
| C2 | quality | wrong | held | reject | mechanical |

Reply per id (e.g. "C1 yes, C2 reject, C3 defer to step 6"), or
"mechanical as recommended" for every mechanical row at once.
```

Zero-failure guards from `/step-build` step 3 appear as findings in the same
list. `Checked` is one of **CONFIRMED**, **PARTLY** (true but the stated impact or
fix is wrong) or **WRONG**, always with the evidence. `Kind` is
**mechanical** (no behaviour or plan change: a comment, a docstring, a
missing test for an agreed rule) or **design** (anything else). Both kinds
wait for the human.

## 4. Hooks: `.claude/settings.json` and `.claude/hooks/`

Committed, so they hold in every session in this repo. Python, standard
library only.

**`guard_bash.py` — PreToolUse on `Bash`.** It blocks, with exit 2 and a
reason Claude sees:
- **any git subcommand not on a read-only allowlist** (`status`, `diff`,
  `log`, `show`, `blame`, `ls-files`, `rev-parse`, `branch` without
  arguments that change it, `grep`). An allowlist, like the write guard, so
  a git command nobody thought of is blocked rather than allowed. Every
  `git` occurrence in the command is checked, including after `&&`, `;`,
  `|` and inside `bash -c '...'`. Options before the subcommand (`-C dir`,
  `-c k=v`) are skipped.
- **any command naming `data/credentials.json` or `data/token.json`.**

**`guard_read.py` — PreToolUse on `Read|Grep|Glob|Edit|Write`:** blocks the
same two paths.

These are guardrails against a mistake, not a security boundary against a
determined process: a script could still open the token. Stated so nobody
relies on them for more.

**`check_code.py` — Stop.** If `git status --porcelain` shows a changed
`.py` file, run `uv run ruff check` and `uv run pytest -q -x`. On failure,
exit 2 with the tail of the output, so Claude carries on and fixes it rather
than handing back red tests. If the hook input says it already blocked once
(`stop_hook_active`), it reports and lets the turn end, so it cannot loop.

**`tests/test_claude_hooks.py`.** The two guards are security controls, so
their decision functions are pure and tested like `decision.py`:
- allowed: `git status`, `git diff --stat`, `git -C x log`,
  `uv run pytest`;
- blocked: `git commit -m x`, `git add .`, `cd a && git push`,
  `bash -c 'git commit'`, `git -c user.name=x commit`, `git stash`,
  `git checkout -- f`, `cat data/token.json`;
- a self-check, in the style of the Step 2 C10 table, that every allowlisted
  subcommand has an allowed case.

## 5. Is the review worth it: `docs/REVIEW_LOG.md`

Every decisions table (plan review and code review) gains two fixed
columns: **Reviewer** and **Outcome** (accepted / rejected / wrong /
deferred). And `docs/REVIEW_LOG.md`, one file across phases, gets per step:

| Step | Reviewer | Raised | Accepted | Rejected | Wrong | Deferred |
|---|---|---|---|---|---|---|

and one row per step for plan size (D7, P2): **plan lines / app/ lines
changed**. Baseline, Phase 4 step 3: 336 / 74.

plus an **Escaped** list: problems found after review by the human, a
test, a broken guard or a live run, with which reviewer's lens should have
caught it. After three or four steps this answers whether each reviewer
earns its turn and what the briefs miss. Briefs are changed from that
evidence, in their own diff.

## 6. `CLAUDE.md` changes

- The `## Code style` section (§1).
- A `## Plan style` section (D7): what a step section says, when a choice
  is a design question rather than a one-line default, and a soft size
  budget.
- Under How we work, one line: steps run through `/step-plan` and
  `/step-build`; reviews come from the agents in `.claude/agents/`, whose
  briefs are reviewed like code.

No change to the hard rules.

---

## Not in this plan

- **`/phase-plan`** (Q5). Not needed until the Phase 4 gate is past.
- **Headless pipelines** (`claude -p` chained in a script). They remove the
  conversation in which findings are challenged.
- **Automatic fixing of mechanical findings.** Decided against by the human
  (2026-11-25): every finding waits for a decision.
- **Rewriting existing comments to the new style.** Only touched lines.
- **The built-in `/code-review` and `/security-review`.** Still available to
  run by hand; not part of the loop (Q2).
- **Moving the generic parts to user level or a plugin** (output format,
  check/rebut/present loop, git and secrets hooks): after the step 3 trial
  and at least two more steps in `docs/REVIEW_LOG.md`, and only when a
  second project needs them.

## Files touched

`.claude/agents/{plan,code,quality}-reviewer.md`,
`.claude/skills/{step-plan,step-build}/SKILL.md`, `.claude/settings.json`,
`.claude/hooks/{guard_bash,guard_read,check_code}.py`,
`tests/test_claude_hooks.py`, `.githooks/pre-commit` and its tests (Q8),
`docs/REVIEW_LOG.md`, `CLAUDE.md`, `.gitignore` (`.claude/reviews/`,
`.claude/settings.local.json`).

## Build order

1. `## Code style` in `CLAUDE.md`, and the three agent files. Read by the
   human before anything uses them. **Done 2026-11-25:** also `## Plan
   style`; departures D1-D7 under Changed during build.
2. The hooks and their tests, and the git pre-commit hook (Q8). The human
   enables it with `git config core.hooksPath .githooks`.
   **Done 2026-11-28, reworked:** permission rules instead of shell-parsing
   guards (B1-B4), `check_code.py`, `pre-commit`; 794 tests green. See
   Build step 2 implementation.
3. The two skills.
   **Done 2026-11-28:** both skills, `save_review.py` and its tests, the
   `REVIEW_LOG.md` skeleton, the How-we-work line; departures S1-S6. See
   Build step 3 implementation.
4. **Trial on step 3.** Step 3's plan is already agreed, so `/step-build`
   builds it for real. Also run `plan-reviewer` once over the agreed step 3
   section, read-only, to see what it would have found. The human judges
   whether the findings were worth the turn, and the first rows go into
   `docs/REVIEW_LOG.md`. Anything that needs changing in a brief is changed
   before step 4.

## Build step 2 implementation

> **Status: AGREED 2026-11-28 (reworked).** The first build (agreed
> 2026-11-25) parsed shell in `guards.py` to keep git read-only. It is
> replaced by four native permission rules: what is at risk is the token
> and a push, not every git command (B1-B3). `check_code.py` and
> `pre-commit` are kept as built. About 80 lines of code.

### What reading the code turned up

1. **Native permission rules** (2.1.332 binary). Bash commands are split
   and checked part by part ("subcommandResults for compound bash"). A
   `Read()` deny rule also refuses Edit, Write, and reads inside Bash; a
   relative read after `cd` in a compound command asks.
2. **Parsing shell ourselves kept growing** (first build): a recursion
   crash on `` a`git push` `` (B1); 41 of 148 past commands blocked were
   reads (B2).
3. **The repo pushes to GitHub** (`origin`), so a committed secret leaves
   the machine. A local commit is undone with `git reset --soft HEAD~1`; a
   push is not (B3).
4. **The plan's secret rule would refuse real code:** `refresh_token` /
   `client_secret` appear in `app/auth.py` (2) and `tests/test_auth.py` (4).
   No committed value has a Google token shape (G5).
5. **Reused:** the `spec_from_file_location` load in
   `tests/test_labelloop.py:279`, plus `loader=SourceFileLoader(...)` for the
   extensionless `pre-commit` (R4). System `python3` is 3.10.

### Code

`.claude/settings.json`:
- `permissions.deny`: `Read(**/data/credentials.json)`,
  `Read(**/data/token.json)`, `Bash(git commit*)`, `Bash(git push*)` (B4).
- `hooks.Stop` → `"$CLAUDE_PROJECT_DIR"/.venv/bin/python
  "$CLAUDE_PROJECT_DIR"/.claude/hooks/check_code.py`, timeout 120 s.

`.claude/hooks/check_code.py` (Stop):
- `changed_python(porcelain_z: str) -> bool`, over
  `git status --porcelain -z --untracked-files=all`.
- `main()`: no `.py` changed, exit 0. Otherwise `uv run ruff check`, then
  `uv run pytest -q -x`. Red and not `stop_hook_active`: exit 2 with the
  last 40 lines. Red and `stop_hook_active`: exit 1. Green: exit 0.

`.githooks/pre-commit` (stdlib, `#!/usr/bin/env python3`, 3.10-safe, mode
100755, R3):
- `refusals(staged: list[str], added: list[str]) -> list[str]`: refuses
  `data` or `data/...` among added or modified paths, and an added line
  matching G5. It never prints the matched value.
- `main()`: reads `git diff --cached` (names, then `-U0`); exit 1 on any
  refusal.

Deleted: `.claude/hooks/guards.py` and its tests.

### Tests

- `tests/test_check_code.py`: the `changed_python` table.
- `tests/test_pre_commit.py`:
  - the `refusals` table, each G5 shape, no value printed, the six `auth`
    lines pass;
  - the hook is executable;
  - end to end under system `python3`: a `data/x` commit is refused with
    the hook's message, and a clean commit passes.
- `settings.json` is tested by the live check, not the suite.

### Guards to break

| Break | Expected to fail |
|---|---|
| Pre-commit checks `data/` only, not `data` | `data` refused |
| `chmod -x .githooks/pre-commit` | executable check, end to end |
| `changed_python` ignores renames | rename case |

### Live check (expected results first)

1. `git commit --dry-run` and `cd . && git push --dry-run` each ask; the
   human declines.
2. `head -c 0 data/token.json` is refused. It reads zero bytes, so even a
   rule that fails opens nothing.
3. A decoy `.claude/decoy/data/token.json` (text "decoy"): the Read tool
   and `cat` are both refused. Then the decoy is deleted.

Any other outcome stops the step. If the rules are not live, the session
is restarted and the check repeated.

**Results 2026-11-28, no restart needed:**
- **Check 1 under `ask`: failed.** It ran without a prompt (B4).
- **Check 1 under `deny`:** `git commit --dry-run`,
  `cd … && git commit --dry-run -q; echo …` and `cd . && git push --dry-run`
  were all refused. The first try ran, because the edit had not reloaded yet.
- **Check 2:** refused, but the message does not say by which rule.
- **Check 3:** writing the decoy, and an Edit of the real
  `data/token.json` whose `old_string` cannot match, were both refused with
  "covered by a Read deny rule". So `**/` covers the root and nested paths.
  The decoy was never created; nothing in `data/` was opened.
- **Not live-tested:** the Stop hook firing at a turn's end.

### Not in this step

The skills (build step 3). `.claude/reviews/` (made by the skills). D6
stays in the briefs only (G4). Read-only enforcement for other git
commands (B3).

### Files touched

`.claude/settings.json`, `.claude/hooks/check_code.py`,
`.githooks/pre-commit`, `tests/test_check_code.py`,
`tests/test_pre_commit.py`, `.gitignore`.

### Defaults taken

- **D-e** Stop trigger as §4 says (any changed `.py`). A red tree left
  between turns forces one continuation per turn; revisit if that bites.
- **D-f** `.claude/settings.local.json` and `.claude/reviews/` go into
  `.gitignore`.
- **D-g** `check_code` runs `.venv/bin/python`; the pre-commit runs system
  `python3`.
- **D-l** ~~`commit` and `push` get `ask`, not `deny`~~: replaced by B4.
- **D-m** `**/` path patterns, because project-settings anchoring is not
  confirmed (live checks 2 and 3).

### Design questions

- **B3 — Guard only the token and `commit`/`push`.** **Agreed
  2026-11-28.** §4's read-only allowlist for all of git guarded a mistake
  that had not happened and is mostly reversible. Rejected: our own shell
  parser (B1, B2); an ask list of about 20 subcommands. Would change if:
  Claude runs another state-changing git command unasked.
- **B4 — `deny`, not `ask`, for `commit` and `push`.** **Decided
  2026-11-28** after live check 1 failed: with the `ask` rule loaded, `git
  commit --dry-run` ran without a prompt in an auto-mode session. `deny`
  holds in every mode, auto mode included. The human commits and pushes
  (`! git commit` in the prompt is the human's own command). Rejected:
  `ask` plus an `autoMode.soft_deny` prose rule, which the auto-mode
  check judges and which cannot be tested reliably. Would change if: the
  human wants Claude to commit regularly.
- **G2 — Refuse `git -c`, `--exec-path`, `--output`.** Agreed 2026-11-25,
  **superseded by B3.** No rule now. `git -c x commit` does not match
  `git commit*`, a stated gap.
- **G4 — Enforce D6 in the hooks.** **Rejected 2026-11-25:** the briefs
  are enough. Would change if: a reviewer is seen opening `data/`.
- **G5 — Secrets by value shape, not key name.** **Agreed 2026-11-25.**
  Refuse `GOCSPX-[\w-]{10,}`, `1//[\w-]{20,}`, `ya29\.[\w-]{20,}`, and
  `"(refresh_token|client_secret)"\s*:\s*"[^"]{20,}"`.

### Decisions taken (plan review, 2026-11-25)

Raw review kept in the session scratchpad (`.claude/reviews/` not yet
ignored).

| # | Reviewer | Finding | Outcome | Change |
|---|---|---|---|---|
| R1 | plan | Operators without spaces hide git; argument end unspecified | accepted | Tokeniser named, arguments end at an operator, 3 tests, 1 break row |
| R2 | plan | Finding 3 wrong for unquoted backticks | accepted | Corrected; break row uses a quoted backtick |
| R3 | plan | Pre-commit never made executable; test bypasses the shebang | accepted | Mode 100755, `X_OK` check, end-to-end real commit |
| R4 | plan | Reused loader returns `None` without a `.py` suffix | accepted | `SourceFileLoader` |
| R5 | plan | `..` test passes without `realpath` | accepted | Match on resolved full path; symlink renamed |
| R6 | plan | "A `data` path" undefined for Bash | accepted, then moot | G4 rejected |
| R7 | plan | NotebookEdit's path is `notebook_path` | accepted | NotebookEdit dropped from the matcher |
| R8 | plan | G1 and G3 are defaults, not questions | accepted | Now D-i and D-j |

R1, R2, R5, R7 and R8 were applied to the first build and are superseded
by the rework; R3 and R4 stand in `pre-commit` and its tests.

## Build step 3 implementation

> **Status: AGREED 2026-11-28**, S1-S6 decided by the human. Two skills of
> about 110 and 130 lines, plus a 45-line script: the skills are prose, so
> they are longer than the code they carry.

### What reading the setup turned up

1. **Skill mechanics, 2.1.332 binary.** `disable-model-invocation` blocks
   the Skill tool. `$ARGUMENTS`, `$ARGUMENTS[n]` and `$<digit>` are
   substituted anywhere in the body, so the skills hold no other `$`.
   With no `context`, a skill runs inline, with the session's Agent tool.
   `allowed-tools` *restricts* the tool set, so it is left out.
2. **A rebuttal resumes a finished agent.** "Still running" (§3) is not
   how it works: SendMessage to a completed agent's id resumes it from its
   transcript with its context. Tested live with a throwaway agent and a
   codeword.
3. **A report is a `SubagentHandback` tool call** in the agent's JSONL
   transcript (`input.message`), one per report and per reply, so it can
   be saved without retyping.
4. **Phase plan state:** a built step's Status stays AGREED; done is only
   in the Build order (`**Done`, `**Current step:`).
5. **P2 baseline:** 74 = 69 + 5 in `git show --numstat acb4f8d -- app/`,
   so app lines are added + deleted.

### Built

- `.claude/skills/step-plan/SKILL.md`, `.claude/skills/step-build/SKILL.md`:
  §3, with S1-S5 and an extra `/step-build` state (built and reviewed,
  waiting on decisions: stop and ask).
- `.claude/scripts/save_review.py`: `reports(transcript) -> list[str]`;
  `main` refuses an existing output (`open(..., "x")`) and a transcript
  with no report.
- `tests/test_save_review.py`, `docs/REVIEW_LOG.md` (S6), the §6 line in
  `CLAUDE.md`.

### Design questions

- **S1 — Raw reviews saved by a script from the transcript.** Agreed.
  Rejected: the main session retyping them, which passes the review
  through its author. Would change if: the transcript format changes (the
  script refuses, rather than guessing).
- **S2 — Snapshot is porcelain plus a sha256 of every file porcelain
  lists.** The human's version. Porcelain alone misses a second edit to an
  already-modified file, which is the plan file in every `/step-plan` and
  the whole diff in `/step-build`. Taken around each reviewer and rebuttal.
- **S3 — The review loop is written into each skill.** Agreed: the loops
  are expected to diverge, and a "Read this other file" step is an
  indirection the model can skip. About 15 lines duplicated, on purpose.
- **S4 — Real-data checks stay**, counts only through app code. The
  session never Reads or `cat`s `data/`.
- **S5 — Done is read from the Build order.** Not a second record on the
  Status line.
- **S6 — Step 3 creates `REVIEW_LOG.md`** with headers, the baseline row
  and an empty Escaped list, so the trial appends to an agreed layout.

### Defaults taken

- Ids R<n> at plan review, C<n> at build review (zero-failure guard: reviewer `guard`), as the step 2 tables.
- A rerun's raw file gets `-2`, `-3`; nothing is overwritten.
- All REVIEW_LOG rows are written by `/step-build`, plan-reviewer's from the plan-review table.

### Recorded when done

- `test_save_review.py`: 4 pass. Dropping the `SubagentHandback` name check fails 2; restored, `cmp` clean.
- `save_review.py` end to end on the codeword agent's transcript: both reports, in order; a rerun exits 1.
- Not yet run: either skill. That is build step 4.
- **For step 4:** "trial on step 3" is stale, since Phase 4 step 3 was built and committed (`acb4f8d`). The live candidate is the uncommitted step 4 DRAFT, which predates Plan style (P3).

## Changed during build

Build step 1, decided by the human 2026-11-25:
- **D1 — No `Grep` or `Glob` tool in Claude Code 2.1.332.** On Linux with
  Bash available it removes both for the session and its subagents, and
  search runs through Bash (`grep`/`find`). Confirmed in the binary and in
  the local transcripts (0 calls across 2.1.308-2.1.332). All three agents
  get `Read, Bash`, each brief listing the read-only commands it may run.
  Extends Q3 to all three. Would change if: a later version restores the
  tools by default.
- **D2 — `quality-reviewer` needs `git diff`** to see which lines changed;
  D1 gives it.
- **D3 — `code-reviewer` reads the amendment log,** so code that follows an
  amendment is not flagged as an unstated departure.
- **D4 — §2 no longer says every brief reads the layout model;** a reviewer
  does not judge layout.
- **D5 — the write guard is named** (`tests/test_write_guard.py`) in the
  `code-reviewer` brief, since `CLAUDE.md` does not define it.

Verified against 2.1.332 before relying on them: agent `tools` and `model`
(`opus` accepted), `disable-model-invocation` (blocks the Skill tool, the
human can still type it), `stop_hook_active` (boolean on Stop and
SubagentStop), exit 2 blocks a tool call or the turn ending. Exit 2 is
re-tested live with the hooks in build step 2.

- **D6 — Reviewers open nothing under `data/`.** All three briefs; none
  needs email content to judge a plan or a diff. A claim about the log's
  contents is checked by the main session (`/step-plan` 2). The §4 hooks
  still block only the two secret files, so this is brief-only for now.
- **D7 — `## Plan style` in `CLAUDE.md`.** Measured: step 2's section was
  318 lines for ~220 app/ lines, step 3's 336 for 74, mostly from code
  written into the plan and full debates for status-quo choices. It sets
  what a section says, sends cheap-to-reverse choices to one-line
  **Defaults taken**, and a soft budget (P1: about 1x the expected app/
  change, longer only with a stated reason; would change if the trial
  shows real decisions squeezed out - then 1.5x). Tracked in
  `REVIEW_LOG.md` (P2). `plan-reviewer` flags an unneeded design question
  and an unexplained overrun. P3, trimming the unbuilt step 4 draft
  (306 lines): deferred until the skills exist.

## Design questions

- **Q1 — Reviewer model.** **Agreed 2026-11-25:** pin `opus` in each brief, rather
  than inheriting the session's model, so review quality does not change if
  the session's model does. Measure, not argue: in the step 3 trial, run
  `code-reviewer` once more with a different model and compare the two lists.
  Rejected without the trial: assuming a different model finds different
  things.
- **Q2 — Own `code-reviewer`, or the built-in `/code-review`.**
  **Agreed 2026-11-25:** our own. Its brief is committed and readable, it knows the
  hard rules, it is read-only, and its output fits the table. The built-in
  one stays available by hand. Rejected: the built-in one in the loop, whose
  brief we cannot read or change.
- **Q3 — `code-reviewer` gets Bash.** **Agreed 2026-11-25:** yes, so it can prove a
  finding by running a test, the same "measure, don't argue" the project
  applies to itself. Containment: the git guard, the secrets guard, the
  brief, and the before/after `git status` that reports any file it touched.
  Rejected: Read/Grep/Glob only, which turns "this input crashes" into
  "this input probably crashes".
- **Q4 — Where raw reviews live.** **Agreed 2026-11-25:** `.claude/reviews/`,
  gitignored. The committed record stays what it is today, the decisions
  table in the plan, which lists every finding. Rejected: committing raw
  reviews, which duplicates the table in a noisier form.
- **Q5 — `/phase-plan` now or later.** **Agreed 2026-11-25:** later, when Phase 4's
  gate is done. Built now, it would go unused for weeks and be designed
  without having used the step skills. Recorded here so it is not forgotten.
- **Q6 — A refusal stops.** **Agreed 2026-11-25:** it stops and names the command
  to run. It does not run the other skill itself, so each command does one
  thing.
- **Q7 — Re-review after fixes.** **Agreed 2026-11-25:** no automatic second round.
  After the accepted fixes, tests and ruff run again, and the human can ask
  for a re-review of any finding whose fix was a design change. Rejected: a
  standing second round, which doubles the review cost for mostly comment
  fixes.
- **Q8 — A git pre-commit hook for secrets. Agreed 2026-11-25.** A stdlib script in
  `.githooks/pre-commit`, enabled once by the human with
  `git config core.hooksPath .githooks`. It refuses a commit that stages
  anything under `data/`, or adds a line containing a token-shaped string
  (`refresh_token`, `client_secret`). The Claude hooks see only Claude's
  calls; this guards the human's commit, the one irreversible step.
  `.gitignore` already stops `git add .`, but not `git add -f` or a pasted
  value. Bypassed by `--no-verify`, and only active where enabled.
  Included. Would change if: the repo stays local-only and
  never gets a remote, which leaves a committed secret recoverable by
  rewriting history.
