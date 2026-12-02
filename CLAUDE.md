# CLAUDE.md

Personal Gmail classification agent. Read `DESIGN.md` for what and why,
`docs/PLAN.md` for the phases and their gates, and the current phase's own
plan for how that phase is being built and where the code has deliberately
diverged from it.

**Current phase: S0 of `docs/LONGTERM_PLAN.md`, spikes and first Bicep.**
It has no plan yet: its plan document is written and agreed first (§9). The
Azure hard rules below bind from here. The step skills expect
`docs/PHASE<P>_PLAN.md`, so S0's plan settles its file name and how
`/step-plan` and `/step-build` find it.

**Phase 4 is complete** (gate passed 2026-12-02). `docs/PHASE4_PLAN.md` was
signed off on 2026-11-23 and cut by **A13** on 2026-12-02. Read its
**amendment log** (A1-A13), its three decisions tables (the last is the
external review, E1-E13) and **Gate results**. What to know:
- **Phase 4 ends at one live batch of 50** (A13, ADR-0015): two
  `run_pass.py --live --limit 25` runs, reviewed by the human. No backfill
  and no poller are built, and the backlog is deferred. Then the first Azure
  stage, S0, starts with its own plan.
- **The seam is `agent.classify_and_label` itself.** There is no
  `process_one` wrapper and no `RunContext`.

Phase 3 is complete: gate steps 1-4 were done 2026-11-17, and step 2 failed
on action accuracy and proceeded under amendment A6. Phase 2 is complete
(gate passed 2026-09-14).

**`docs/LONGTERM_PLAN.md` is the direction beyond v1** - moving the system
onto Azure (Functions, Service Bus, Container Apps, Foundry, Static Web Apps)
in support of a move into integration architecture. It authorises nothing to
be built; each stage gets its own plan. Decisions it rests on are ADRs in
`docs/adr/`. Its effect on v1: Phase 4 separates finding work from
processing one message, Phases 5-6 are superseded, and Phase 4 is cut
(ADR-0015, superseding 0004 and 0005).

**`docs/PHASE3_PLAN.md` is now the record of how the writer was built.** Read
its **amendment log** (A1-A6), both decisions tables, and **Gate results**.
Gate results holds the large dry run's reviewed figures, the one label
corrected after scoring, why the Needs Review volume was accepted, and the
first live run and its undo.

This file is the single source of truth for which **phase** is current; the
current phase plan's Build order is the single source of truth for which
**step**, and records what each finished step produced.

**`docs/PHASE2_PLAN.md` is now the record of how the classifier was chosen.**
Read its **amendment log** for every place the build knowingly departed from
the agreed design, **Step 6 results** for the measured configuration (the
`to_action_floor` is inert on this model, `Bookings` keeps `INBOX`,
`body_chars` is 300), **Step 8** for the holdout and the reply rule it forced,
and the **labelling rules** section for the decision procedure ground truth
was built with - which is also how the Phase 3 large dry run should be judged.
Its §1-§6 describe the phase as originally agreed, not as it stands.

## How we work

This project is a learning exercise as much as a tool. The point is to
understand custom AI systems well enough to defend every decision, so
throughput is not the goal and generated code I have not reasoned about is
worth nothing here.

- **Plan before code. Always.** Propose the design - module boundaries,
  function signatures, the decision logic, what gets tested - and get
  agreement before writing anything. No jumping from "shall we start?" to a
  finished file.
- **Plan before each phase**, not just each file. `docs/PLAN.md` says what a
  phase contains; the plan says how it will be built and why.
- **Strictly pair programming.** Architecture and reasoning first,
  implementation second. Explain trade-offs and name the alternatives that
  were rejected. Surface design questions rather than quietly deciding them
  while writing code.
- **Steps run through `/step-plan` and `/step-build`.** Reviews come from
  the agents in `.claude/agents/`, whose briefs are reviewed like code.
- **Two processes (Phase 4 A13 §4).** A step section's first line names its
  process, which the human agrees with the section. If in doubt, it is full.
  - **Full**, the process above, for any change to Gmail writes or labels,
    scopes or credentials, undo, the lock or write guard, the log fields
    undo reads, or what gets archived (`decision.py`, `prefilter`,
    thresholds, the prompt or the model). From S0, also anything that
    changes Azure identity, roles or secrets, or could delete data.
  - **Light** for everything else: a section of about 40 lines, agreed
    before any code. No plan-reviewer or quality-reviewer. Tests, ruff and
    one code-reviewer pass, whose findings the human still decides.
  - **Both:** a new edge case is built only if without it mail could be
    hidden or lost, undo could be unreliable, or a run could be blocked.
    From S0, security and runaway cost count too. Anything else is one line
    in `docs/BACKLOG.md`. The hard rules always apply.
- **Justify every third-party library.** State specifically what the standard
  library cannot do, or does badly enough to matter. "It's conventional" is
  not a reason. This applies to dependencies already present as much as to
  new ones.
- **Never run git commits.** Every commit is made by the human, after reading
  the diff. Do not stage, commit, push, or amend. Report what changed and
  leave it in the working tree.

## Hard rules

- **Scope is `gmail.readonly` until Phase 3, and widens in two deliberate
  steps.** Phases 0–2 must be incapable of modifying the inbox, not merely
  unlikely to. Phase 3 first adds `gmail.labels` - enough to create the
  `Agent/` labels, not to touch any message - and moves to `gmail.modify` only
  after the label queries are verified against the real labels. See
  `docs/PLAN.md` → Phase 3.
- **Never commit `data/`.** OAuth credentials, tokens, and the classification
  log live there. Check `.gitignore` before adding files.
- **No write path ships before `scripts/undo_run.py` exists and has been run
  successfully** against real messages. See Phase 3.
- **`undo_run.py` takes a required time window with no default.** An unscoped
  undo would restore thousands of correctly-archived emails to the inbox.
- **Every Gmail label change is one atomic `messages.modify` call** with
  `addLabelIds` and `removeLabelIds` together — never sequential calls.
- **Confidence comes from the renormalised first-token distribution, never
  from asking the model for a number.** Phase 0 measured self-reported
  confidence as carrying no signal on any model tested (one was inversely
  calibrated; another emitted `0.900` for every email). The classification
  call emits a single letter with `logprobs: true` and no chain-of-thought.
  See DESIGN.md → Classification logic before changing this.
- **Failure ≠ low confidence.** A failure applies *no* labels (not even
  `Agent/Processed`) so the message retries. Low confidence applies
  `Agent/Needs Review` + `Agent/Processed`. Never collapse these.
- **Three mutually exclusive mailbox states**: `Agent/Processed`,
  `Agent/Error`, or neither. A dead-lettered message gets `Agent/Error`
  *alone* — never alongside `Agent/Processed` — and keeps `INBOX`. Every
  queue query excludes both, built from `STOP_LABELS` in `app/categories.py`
  rather than retyped. `undo_run.py` must sweep both.
- **Don't build anything from Future Enhancements.** If it gets tempting,
  write it down there and move on.

### Azure (binding from stage S0 of `docs/LONGTERM_PLAN.md` onward)

- **Bicep creates; extensions and the portal only inspect.** No Azure
  resource is created or reconfigured by clicking, in the portal or the VS
  Code extensions. The single exception is authoring a Logic App workflow
  *definition* in the designer in `dev`, exported to the repo (ADR-0013).
- **No connection strings, keys or SAS tokens.** Managed identity and scoped
  role assignments between Azure resources; local auth disabled on every
  resource that allows it; `DefaultAzureCredential` in code. External
  secrets live only in Key Vault (ADR-0008).
- **`what-if` before every deployment.** Infrastructure gets a dry run too.
- **C# Functions are isolated worker, .NET 10.** The in-process model is out
  of support; never copy a sample that uses `[FunctionName]` (ADR-0014).

## Conventions

- `uv` for dependencies (`uv add`, `uv run`), `pytest` for tests
- Label names use **spaces** — `Agent/To Action`, not `Agent/To-Action`.
  Every Gmail query is built through `categories.label_term()`, which
  quotes, so a label name never has to be formatted into a query string at
  a call site.
- `app/decision.py` stays pure — no network, no I/O. It's the most-tested
  file in the project and that only holds if it stays isolated; a test parses
  its imports and fails if anything else creeps in.
- `app/classifier.py` separates the pure part — turning a raw top-20 logprob
  list into a normalised distribution over the six categories — from the
  Ollama call, which is mocked in tests
- `app/main.py` is routes only. Logic belongs in `agent.py`.
- Gmail and Ollama are mocked in tests. Model quality is measured by the eval
  set, never asserted in unit tests — they answer different questions.

## Code style

Applies to code written or changed from 2026-11-25. Existing code is not
rewritten to match; reviewers do not flag lines a diff did not touch.

- **Comments say why, never what.** No comment where the code is clear.
  One or two lines is the preference, not a hard limit. Where a choice
  needs its argument, cite the plan id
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

## Plan style

Applies to step sections written from 2026-11-25.

- **The plan says what the code cannot:** signatures, decision logic,
  invariants, what is tested and why. No function bodies; a line of code
  only where the exact expression is the decision.
- **A design question is for a choice only the human can make:** stored
  data, Gmail state, external contracts, a hard rule, or anything costly to
  undo. It gets a recommendation, the rejected options and "would change if",
  in about 8 lines. Anything else - the status quo, or cheap to reverse - is
  one line under **Defaults taken** (the choice, and why in a clause); the
  human can raise any by id.
- **A finding earns its place by changing what is built or tested.**
  File:line evidence, three lines at most. Cite plan ids instead of
  restating them.
- **Size follows the diff.** Aim for no more lines than the app/ code the
  step is expected to change. A section that runs longer says why in its
  first line.
- **Record, don't retell:** Changed during build and Recorded when done are
  one line per item.

## Environment

- CPU-only inference (Ryzen 5 7540U, 6c/12t, no usable GPU). The
  classification call emits a single token, so latency is essentially
  prompt length ÷ prompt-eval rate — body truncation is the dominant
  performance lever, not a detail. Real bodies have a median of ~7,400
  chars; see `docs/BACKLOG.md`.
- Ollama runs locally on the default port.
