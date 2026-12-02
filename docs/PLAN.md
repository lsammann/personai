# Build Plan — Email Agent v1

Companion to `DESIGN.md`. That doc says *what* to build and why; this one says
*in what order* and *what has to be true before moving on*.

---

## Ordering principle

Two rules decide the sequence, and they conflict with the instinct to build
the fun part first:

**1. Kill the environmental risks before writing real code.** Two things could
sink this project and neither is about my code: OAuth might not behave (see
the 7-day refresh token trap), and the local model might be too slow or too
dumb on this hardware. Both are cheap to test and expensive to discover in
week three. They go first.

**2. Nothing gets write access to the inbox until it has been measured and
the undo path exists.** The agent removes `INBOX` from mail in bulk. That's
the whole risk surface of this project. So the order is: prove it reads →
prove it classifies well → prove I can undo it → *then* let it write.

A consequence worth stating explicitly: **the eval set gets built before the
writer.** That feels backwards — building a measurement harness for a thing
that doesn't exist yet — but classification quality is the go/no-go for
whether this is worth pointing at a real inbox at all, and finding out it's
60% accurate is much cheaper before I've built the backfill than after.

### Why not a walking skeleton?

The usual advice is to build a thin end-to-end slice first and thicken it.
I'm not doing that here, deliberately: an end-to-end slice means writing to
the inbox on day one, before dry-run, before the undo script, and before any
idea of whether the model is any good. The risk profile of this project
doesn't match the risk profile that walking-skeleton advice assumes. Phases
0–2 are all read-only by construction.

### Safety mechanism: start on a read-only OAuth scope

Phases 0–2 authenticate with **`gmail.readonly`**. Not `gmail.modify`.

This makes damaging the inbox *structurally impossible* for the first half of
the build, rather than merely unlikely — a bug in a fetch loop can't remove
`INBOX` from anything if the token doesn't carry the permission. Upgrading to
`gmail.modify` in Phase 3 forces a re-consent, which is a useful, deliberate
moment: that's the point where the project acquires the ability to do harm,
and it should feel like a step rather than a default.

Phase 3 takes that step in two parts. Creating the `Agent/` labels is itself a
write, so it first re-consents to `gmail.readonly` + `gmail.labels` — label
management only, still unable to change a message — and moves to
`gmail.modify` only once the label queries are verified.

---

## Phase overview

| Phase | Name | Scope | Risk retired |
|---|---|---|---|
| 0 | Foundations & spikes | read-only | Does OAuth work? Is the model fast enough? |
| 1 | Pure core | no I/O | Is the decision logic correct? |
| 2 | Eval harness | read-only | Is the classifier actually any good? |
| 3 | The writer | **write** | Can I safely modify mail — and undo it? |
| 4 | Automation | write | Does it run unattended? |
| 5 | Webapp | write | Can I control and observe it? |
| 6 | Ship it | write | Does it survive a reboot? |

Rough sizing: Phase 0 an evening, 1 an evening, 2 the longest single chunk
(the manual labeling is the cost), 3 an evening, 4 two, 5 two or three, 6
short. Estimates on a personal project are fiction, but the *relative* sizes
are about right — and Phase 2 being the biggest is the point, not a problem.

---

## Phase 0 — Foundations & spikes

**Goal:** prove the two things I don't control actually work, before building
anything on top of them.

**Build:**
- Repo scaffold: `pyproject.toml`, `uv` venv, `.gitignore` (`data/` first
  line), `README.md` stub, the directory tree from `DESIGN.md`
- `app/auth.py` — OAuth routes on the **`gmail.readonly` scope**, token
  stored in `data/`
- A throwaway script that fetches 20 messages and prints sender/subject/snippet

The spikes live in `scripts/spike_ollama.py`, `scripts/spike_labels.py`
and `scripts/spike_gmail.py`.

### Findings

**Speed is not a constraint.** Measured on a Ryzen 5 PRO 7540U, CPU-only,
on mains power. Earlier estimates of 25–50 hours were wrong by roughly 4×.

| Model | 300-char body | 2000-char body | Backfill (3000) |
|---|---|---|---|
| `qwen2.5:3b` | 2.8s | 4.3s | 2.3–3.6h |
| `llama3.2:3b` | 2.7s | 4.2s | 2.3–3.5h |
| `llama3.1:8b` | 5.7s | 9.9s | 4.7–8.2h |

Nothing is eliminated on latency. Even the slowest configuration is a single
overnight backfill and a ~33-minute eval run, so prompt iteration in Phase 2
is practical. Body text costs +55% latency on 3B and +74% on 8B — affordable,
which means the `To Action` recall argument for feeding in real body content
survives.

**Schema-constrained output works exactly as `DESIGN.md` claimed.** 30/30
valid JSON, zero invalid category names, and property order held in every
case. That assumption is settled — but it turned out not to matter, because
the confidence it produced was worthless.

**Self-reported confidence is dead.** Mean confidence when right minus when
wrong: `qwen2.5:3b` −0.050, `llama3.2:3b` 0.000, `llama3.1:8b` +0.017.
llama3.2 emitted `0.900` for all nine test emails, right and wrong alike. A
0.8 threshold would have caught none of the errors. Replaced with the
renormalised first-token distribution — see `DESIGN.md` → Classification
logic.

**Label-position bias is real and disqualifies the 3B models.** Classifying
identical emails under three different letter→category mappings, the
predicted category stayed stable for `qwen2.5:3b` 5/11, `llama3.2:3b` 5/11,
`llama3.1:8b` **9/11**. The 3B models change their answer based on nothing but
which letter a category sits at, so their distributions cannot be trusted —
including llama3.2's apparently healthy 0.332 calibration gap, which is better
explained as a flat, noisy distribution. The 8B's two instabilities were both
on genuinely ambiguous pairs, which is defensible rather than biased.

**Temperature does not affect reported logprobs** (identical to three decimals
at 0.5 / 1.0 / 2.0). Repeated identical calls do vary in the fourth decimal,
so confidence is reproducible to ~3dp, not exactly.

**A sixth category, `Personal`, was added.** Human correspondence fits none of
the five machine-mail categories. Relying on the confidence floor to catch it
failed in measurement — qwen classified a two-line note from a friend as
`Updates` at 0.953 and would have archived it silently.

**Lead candidate: `llama3.1:8b`** — the only model to survive all three
screens. Not settled: the ranking changed twice as screens were added, and it
rests on eleven synthetic emails I wrote. Phase 2 decides against real mail.

### Remaining spike question

- **Exact refresh-token lifetime in Testing status.** Assumed 7 days; the
  proactive expiry warning is timed off it. Confirm empirically once OAuth is
  wired up. *Still open at the end of Phase 2: consent dates from 2026-09-08,
  so expiry is predicted around 2026-09-15, and Phase 2 finished without
  needing Gmail again — scoring is offline. It will announce itself in Phase 3.*

**Gate:** I can read my own mail from Python, and a local model returns a
usable, well-behaved category distribution in tolerable time.

---

## Phase 1 — Pure core

**Goal:** everything that can be built and fully tested without touching a
network. This is where the "testable pure function" claim in `DESIGN.md` gets
earned rather than asserted.

**Build:**
- `app/categories.py` — the six categories, their letter mapping, the
  `Agent/` label names, and `STOP_LABELS`. Shared constants, so `decision` and
  `classifier` do not have to depend on each other.
- `app/decision.py` — `(distribution, thresholds) -> (labels_to_add,
  labels_to_remove)`. The whole decision table including the asymmetric
  `p(To Action)` rule, the prefilter hit, the failure path and the dead
  letter. No I/O, no network — the most-tested file in the project.
- `app/config.py` — load/save, defaults, in-memory source of truth *(done in
  Phase 0; auth needed it)*
- `app/logbook.py` — append/read the JSONL classification log
- `app/prefilter.py` — sender-domain allowlist matching
- `app/classifier.py` — **split interpreting the model from calling it.** The
  pure half turns a raw top-20 logprob list into a normalised distribution
  over the six categories, and is testable against a partial top-20, tokens
  with leading whitespace, and a response containing no valid category letter
  at all. The impure half is the Ollama HTTP call, mocked in tests.
- `tests/` covering all of the above

### Findings

**Four design decisions changed during the phase.** All four are now reflected
in `DESIGN.md`; they are recorded here because the reasoning is the point.

**`Agent/Error` is its own mailbox state, not a decoration on `Processed`.**
The original scheme applied `Agent/Error` *plus* `Agent/Processed` to a
dead-lettered message. Replaced with three mutually exclusive states —
`Processed`, `Error`, or neither. The deciding argument was requeuing: once the
underlying bug is fixed you want those messages reprocessed, and under the
layered scheme stripping only `Agent/Error` leaves them silently invisible
forever, because `Processed` is what the queue actually excludes. Separating
them also makes the exclusivity an assertable invariant, and stops `Processed`
meaning two things at once in the metrics. The cost is that dedup now spans two
labels: mitigated by `STOP_LABELS` in `app/categories.py`, which every queue
query is built from, and paid for once in `undo_run.py`, which must sweep both.

**`rules.py` became `decision.py`.** "Rules" promises a collection of
heterogeneous rules; the file answers one question four ways — given an
outcome, which labels? — and returns a `Decision`. Everything that could
plausibly land there later is the same shape.

**Token variants are summed, not first-won.** The Phase 0 spike kept the
highest-ranked token per letter and ignored the rest, so mass split across
`"A"` and `" A"` was silently discarded. `interpret()` sums every token
spelling the same letter before renormalising. Phase 1 numbers will therefore
differ slightly from the Phase 0 spike figures above — the spike understated
confidence wherever a letter's mass was split.

**The classification log gained `dry_run`, `run_id` and `run_kind`.**
`DESIGN.md` defined `action` as "labels added/removed, *or* `dry_run`", which
destroys what a dry run exists to show. `action` is now always populated and
`dry_run` is a separate boolean. `run_id` / `run_kind` keep a hand-run over
twenty emails from skewing live metrics; both were added now rather than later
because a field introduced in a later phase is absent from every row written
before it.

**A tie-break mechanism was built and then removed under review.** A
`PRECEDENCE` tuple resolved exact argmax ties using `DESIGN.md`'s prompt
precedence rule. It could never change a label: if two categories tie at `v`
they are both the maximum, so the six probabilities sum to at least `2v` and
therefore `v <= 0.5` — a tie always falls below any threshold above 0.5 and
goes to `Needs Review`. It affected only the category recorded in the log, and
the justification written for it (determinism) was already provided free by
enum declaration order. Removed: `argmax` now iterates `Category`, so
declaration order *is* the tie-break, documented on the enum. A mechanism that
cannot change behaviour is the kind of thing that reads as rigour and is not.

**One deviation from this plan's own sketch.** `decide()` takes explicit
threshold floats rather than a `Config` object, so `decision.py` imports
nothing but `app.categories` and the standard library, and every test states
the thresholds it exercises. `agent.py` does the unpack in Phase 3.

**Two bugs the tests caught, both in code written this phase.** `rpartition`
returns the whole string in its third slot when the separator is absent, so a
sender with no `@` came back as its own domain; and `LOG_PATH` bound as a
default argument would have frozen at import, making the suite's redirect into
`tmp_path` silently ineffective and writing test rows to the real log.

**Result:** 149 tests, `ruff` clean, no new dependencies.

**Gate:** `pytest` passes, and the test suite covers every row of the label
decision table plus every malformed-input case in `DESIGN.md`'s testing
section. Only the Ollama call needs a mock; `categories`, `decision`,
`prefilter` and `logbook` are all reachable without one, which is the point of
the phase.

**Why here:** it's the cheapest phase, it's completely safe, and it means
Phase 2's iteration loop is only ever debugging *prompts*, never debugging
whether the parser is broken.

---

## Phase 2 — Eval harness

> How it gets built, and what has diverged from that as it was built:
> `docs/PHASE2_PLAN.md`.

**Goal:** an accuracy number. This is the go/no-go gate for the whole project
and the single highest-value phase for interview purposes.

**Build:**
- `scripts/label_eval.py` — a small CLI that pulls N unlabeled messages,
  prints sender/subject/snippet, and prompts me to type a category. Writes
  `eval/labeled.jsonl` (message ids + my labels only, never content — so it's
  safe to commit).
- **Hand-label 150–200 messages.** Sample deliberately across categories
  rather than taking the most recent 200, which would be 80% promos.
  Confirmed and probably understated - twenty consecutive recent inbox
  subjects contained no To Action, Personal, Receipts or Bookings at all.
  See `docs/BACKLOG.md`.
- `eval/run_eval.py` — score the current model + prompt against the set.
  Outputs overall accuracy, confusion matrix, **recall on `To Action`**, the
  confidence-bucket calibration table, the **calibration gap**, and
  **permutation stability**.

**Re-run the Phase 0 screens against real mail.** The synthetic results are
directional only, and the model ranking already reversed twice under them.
All three properties get re-measured here — latency, calibration gap, and
stability under a permuted letter mapping — because a model that looked
stable on eleven emails I wrote may not be on two hundred of mine.

**Then iterate.** This is the real work of the phase: tune the prompt, the
category definitions, the precedence rule, the input fields, and the body
truncation length against a fixed measurement. Try the candidate models from
Phase 0 against each other. Every change is scored, not vibed.

**Gate — three questions, all answerable from the output:**
1. Is overall accuracy tolerable? (If the four archive-destined categories
   get confused with each other, that's cosmetic — see the binary action
   space argument in `DESIGN.md`.)
2. **Is recall on `To Action` high?** This is the one that matters. A missed
   bill is the only error with a real cost.
3. **Is the calibration gap meaningfully positive?** If mean confidence when
   right is no higher than when wrong, the threshold is decorative,
   `Needs Review` will sit empty, and nothing should be allowed to remove
   `INBOX` until a working signal exists. This is the screen that killed
   self-reported confidence in Phase 0.
4. **Is permutation stability high?** If the predicted category moves when
   only the letter mapping changes, the distribution is measuring alphabet
   position rather than content. Mitigation is permutation averaging, at a
   multiple of the latency.
5. **What are the actual threshold values?** 0.8 and a 0.15 `p(To Action)`
   floor are placeholders. The calibration table replaces them with measured
   ones, and those go back into `DESIGN.md`. **They are coupled:** the pair
   must sum to less than 1 or the asymmetric rule becomes unreachable, so
   raising the confidence threshold means lowering the floor to match.
   `Config` refuses to start on a pair that breaks this.

**If the gate fails:** stop and fix it here. Everything downstream is
plumbing around a classifier; plumbing around a bad classifier is wasted
work, and this is the cheapest possible place to discover it.

### Findings — gate PASSED, 2026-09-14

**The shipped configuration:** `llama3.1:8b`, prompt `v9b-bookings`,
`body_chars=300`, `confidence_threshold=0.8`, `to_action_floor=0.15`.

| | dev (n=140) | holdout (n=60), opened once |
|---|---|---|
| accuracy | 0.771 [0.70, 0.83] | 0.800 [0.68, 0.88] |
| **action accuracy** | **0.900** | **0.917** |
| costly errors | 1 | **0** |
| `To Action` retention | 20/20 | 9/9 |
| calibration gap | +0.162 | +0.199 |

**Including the reply rule, which is what ships** — added at the end of the
phase in response to the holdout's one costly error. Without it the holdout
reads 0.900 with one costly error. Across all 200: six-way 0.780, one of 55
wanted messages archived, `To Action` retention **29/29**, 9% left visible
needlessly, 16% into `Needs Review`.

**1. Is overall accuracy tolerable?** Yes — 0.800 on the holdout, against a
**measured ceiling of 0.933** [0.79, 0.98]: a blind second labelling pass over
30 messages reproduced its own six-way judgement 28/30. The classifier is at
roughly 0.86 of what this ground truth can support. On the collapse that
matters it is 0.900 against a ceiling of 30/30.

**2. Is recall on `To Action` high?** **Retention is 20/20 on dev and 9/9 on
the holdout** — every actionable message kept the inbox. Raw argmax recall is
14/20 and 6/9, and the gap between the two is `Needs Review` and `KEEPS_INBOX`
doing exactly the job they were designed for. Two caveats recorded honestly:
recall is 5/9 on the uniform `R` draw against 9/11 on keyword-mined strata, so
the mined figure flatters; and the holdout's 9 `To Action` messages cannot
resolve recall at any useful precision, which was registered before it opened.

**3. Is the calibration gap meaningfully positive?** Yes — **+0.157 dev,
+0.166 holdout**. The first-token distribution carries real signal where Phase
0's self-reported confidence carried none (+0.017 on the same model). This is
the screen that justified the whole mechanism, and it holds on real mail.

**4. Is permutation stability high?** Yes — **0.853** unchanged argmax and mean
TV distance **0.155** on the shipped configuration, re-measured 2026-09-16
because the original screen ran on `v1` at `body_chars=800` and the prompt is
the category descriptions, which is exactly what letter-position sensitivity
would interact with. Narrowing `Bookings` cost nothing: `v1` @ 800 gave 0.850 /
0.167 on the same 200 messages, against 0.443 / 0.426 for the 3B. Phase 0's
synthetic screen predicted 0.818 and 0.455; it was directionally right to
within three points. Permutation averaging is not needed.

*Free finding from that run: the shipped configuration re-run three days later
reproduced dev accuracy 0.771 and an identical action matrix. One emitted token
and a fixed letter mapping make the pipeline reproducible in practice, not just
in principle.*

**5. What are the actual threshold values?** `T=0.8`, measured — T=0.6
maximises action accuracy but archives three wanted messages against 0.8's one,
and missed mail is the intolerable error. `F=0.15`, and **the floor is
dormant**: it fires on zero messages, because median confidence 0.982 makes the
distribution nearly one-hot, and this replicated on the holdout. `T + F = 0.95
< 1`, and `Config` accepts the pair.

**Three findings that changed the design:**

- **`body_chars` 1500 → 300.** 300 beats 0 by 8 fixed / 0 broken on `To Action`
  (p=0.008) and beats every longer setting on every axis. Above 300 accuracy
  declines monotonically: the boilerplate tail drags predictions toward
  `Promotions`, 53 → 66 at 3000 against a truth of 58. It also runs at 2.6s per
  call against 7.9s at 1500.
- **`Bookings` now keeps `INBOX`.** Every costly error in every run was a
  `Bookings` prediction, and three rounds of prompt work moved none of them. The
  taxonomy change removed the failure mode by construction.
- **The asymmetric floor is inert on this model** and must be documented as
  dormant, or a reader assumes a safeguard that is not operating.

**Two things the phase could not settle, carried forward with stated triggers:**

- **`Personal` is read poorly by the model** — 4 of 14 on dev, mean
  `p(Personal)` 0.302. Every dev error was free, but the **holdout archived one
  human-written message as `Promotions` at 0.925**. That is the failure mode
  that matters, and it cannot be fixed by tuning against a holdout that has now
  been opened. **Trigger for Phase 3:** if `Personal` → archive appears in live
  use, that is the moment for a `Personal` prompt round, scored against a
  *fresh* holdout drawn by extending the sample.
- **Residual exposure is "a booking that looks like a receipt."** The one costly
  error on dev is a United e-ticket called `Receipts` at 0.970, because the
  subject says "Receipt" and the sender is `Receipts@united.com`. Two prompt
  rounds were aimed at it and neither fixed it; `v10-itinerary` raised
  `p(Bookings)` ninefold and still lost to the literal token. Documented as a
  measured limit rather than an open question.

**The method finding worth keeping.** Four of the six prompt variants tried
against `v1` were rejected (`v2`, `v8`, `v4`, `v10`), and the two most
instructive failed in the same way: a metric improving because
confidence *dropped*. `v4-format` and `v10-itinerary` both reached zero costly
errors by hedging messages into `Needs Review` rather than by classifying them
correctly, and `v10` did it while raising six-way accuracy to the best of any
run, one-directionally (4 fixed / 0 broken). Pre-registered guards on the action
matrix caught both. Without them the phase would have shipped a worse system
with better headline numbers.

---

## Phase 3 — The writer

**Goal:** first write access. Handled carefully.

> How it gets built: `docs/PHASE3_PLAN.md`, to be written and agreed before
> any of the steps below.

**Build, in this order — the order is the point:**
1. **Re-auth to `gmail.readonly` + `gmail.labels`**, then
   `scripts/setup_labels.py` — idempotent label creation, all nine: the six
   category labels, `Agent/Needs Review`, `Agent/Processed` and `Agent/Error`.
   Label creation is a write and cannot run on `gmail.readonly` alone.
   `gmail.labels` is the narrowest scope that allows it: it can create, rename
   and delete *labels* but cannot change which labels a *message* carries, so
   a bug at this step still cannot remove `INBOX` from anything. The cost is
   one extra consent screen; the benefit is that "can modify mail" stays its
   own deliberate step (3) rather than arriving with the label setup.
2. **Verify the label queries against the real nested labels.** Label names
   contain spaces and are nested under `Agent/`. That `label:` resolves a
   multi-word name by longest match is measured (see `DESIGN.md` → Label
   naming), but only against a *top-level* label — nested-plus-space could not
   be tested before the labels existed. So, once created: confirm
   `label:"Agent/To Action"` and the `UNPROCESSED_TERMS` negations return the
   counts they should, before any query is trusted to decide what gets
   processed. A wrong queue query does not error, it silently changes which
   mail the agent sees. Still no message writes: apply a label to a handful
   of messages by hand in the Gmail UI to give the queries something to find.
3. **Re-auth to `gmail.modify`.** The project can now do damage. (`modify`
   includes label management, so `gmail.labels` is not needed alongside it.)
   This consent also settles the Phase 0 refresh-token question — the
   Phase 2 token, consented 2026-09-08, will have expired by now; record when
   it actually did.
4. **`scripts/undo_run.py` — before anything writes in anger.** Required
   time-window argument, no default. Test it by hand-applying `Agent/`
   labels to five throwaway messages and confirming it strips them cleanly.
   **It must sweep `{label:"Agent/Processed" label:"Agent/Error"}`, not just
   `Processed`** — see Phase 1's findings on the three mailbox states. Build
   the query from `STOP_LABELS`; an undo that covers one branch is incomplete.
5. `app/gmail_client.py` — the single atomic `messages.modify` call. The read
   half already exists from Phase 2; `test_gmail_client_contains_no_write_call`
   must be updated deliberately to allow exactly this call, not deleted
6. `app/agent.py` — `classify_and_label()`, honouring `dry_run`. **Wire in the
   reply rule**: `prefilter.is_reply(subject)` → `decision.decide_reply_hit()`,
   checked **before** the sender allowlist, so a `Re:` from an allowlisted
   promotional domain stays visible. The pure half and its eval bucket were
   built at the end of Phase 2; only the call site and the `logbook` `Source`
   value `"reply"` remain. Nothing may apply a label until step 4 exists.
7. A thin CLI entry point to run one pass over N messages. **Not the webapp
   yet** — a UI at this stage is a second thing that can be broken while I'm
   trying to establish whether the first thing works.

**Gate — a deliberate escalation, not one step:**
- Dry run over ~50 messages; read the log; the intended actions look right
- **Then a larger dry run — a few hundred — read as a second eval, not as a
  plumbing check.** Phase 2's dev set absorbed six prompt variants and three
  sweeps, so its 0.771 is optimistic by an unknown amount and the holdout is
  spent. A dry run over mail no tuning has ever seen costs nothing, writes
  nothing, and is the only cheap instrument left for that question. If it
  agrees with the reader's own judgement at roughly the eval's rate, the Phase
  2 numbers transfer; if it does not, that is worth knowing before any write
- Live run over a *tiny* slice (`newer_than:1d`, or a dozen messages).
  Inspect the actual inbox.
- Run `undo_run.py` over that window. Confirm the inbox is exactly as it was.
- Only then is bulk processing on the table.

That undo rehearsal is not optional. An undo script that has never been run
is a plan, not a safety net.

---

## Phase 4 — Automation

> **How it gets built: `docs/PHASE4_PLAN.md`, signed off 2026-11-23.** That
> plan departs from this section in places, and its amendment log is the
> record of each. The main departures:
> - **Backfill strategy A** (process everything, newest first) was chosen
>   from `docs/BACKLOG.md`'s three. At the measured 2.6-3 s a message it is
>   about 17 hours, not 49.
> - **Per-message `messages.modify`**, not `batchModify` bucketing.
> - **A gate with no full dry-run backfill:** live batches of 50 with a stop
>   rule, then uncapped nights with a review between them. The gate below is
>   the original intent; the plan's Gate section is what runs.
> - **The poll loop lives in `app/runner.py`**, not `app/agent.py`.
> - **Cut 2026-12-02 (A13, ADR-0015):** the backfill and the poller are not
>   built, and the backlog is deferred. The gate is one live batch of 50,
>   reviewed by the human. The README Phase 6 planned is not owed by v1.
>
> The build list and gate below are kept as the original intent.

**Goal:** it runs by itself over everything.

**Build:**
- The poll loop in `app/agent.py`, with start/stop as function calls
- The Needs Review reconciliation step
- `app/backfill.py` — pagination, resumability, per-category `batchModify`
  bucketing, progress counters
- Dead-lettering: failure counts from the log, `Agent/Error` after N

**Gate:**
- **Full backfill in dry-run first.** Inspect the log via `run_eval`-style
  aggregates before enabling writes — this is the moment the eval set pays
  off a second time, because I can compare predicted category distribution
  against expectations.
- Then the live backfill. Expect hours; it's serial local inference.
- Poller left running for a day. Mail lands in the right places, `Needs Review`
  is non-empty but not overwhelming, `Agent/Error` is empty.
- Manually re-file something out of `Needs Review` and confirm the next cycle
  strips the label and writes a correction record.

---

## Phase 5 — Webapp

> **Superseded 2026-11-20 by `docs/LONGTERM_PLAN.md` stage S5 (React on Static Web Apps)**,
> per `docs/adr/0005-v1-phases-superseded.md`. Kept as the record of the
> original intent; not to be built as written.

**Goal:** control and observability without a terminal.

**Build:**
- `app/main.py` — thin routes only: start, stop, status, config get/save,
  backfill start, progress, metrics
- The **server-side lock** (state enum + `asyncio.Lock`), enforced in the
  handlers
- `app/metrics.py` — aggregate the log and the eval results
- `frontend/` — status, start/stop, settings, backfill progress, and the
  Metrics view (eval numbers, live volumes, and the corrections worklist
  sorted by confidence descending)

**Gate:** every operation I've been doing by CLI is doable from the browser,
the lock genuinely rejects a concurrent backfill request sent by `curl` (not
just a greyed-out button), and the Metrics view tells me something I didn't
already know.

**Why last:** it's the least risky and least uncertain part of the build. It
wraps things that must already work, and building it earlier would mean
maintaining it through every change in Phases 3 and 4.

---

## Phase 6 — Ship it

> **Superseded 2026-11-20 by `docs/LONGTERM_PLAN.md` stage S2 (Container Apps, deployed from Bicep)**,
> per `docs/adr/0005-v1-phases-superseded.md`. Kept as the record of the
> original intent; not to be built as written.

- Login service (`systemd --user` on this machine) starting the server idle
- `README.md`: setup from scratch, OAuth steps, the consent-screen
  Production note, how to run a dry run, how to undo
- `config.example.json` committed
- Confirm survival across a reboot

---

## Deferred deliberately

Not in v1, tracked in `DESIGN.md`'s Future Enhancements: asymmetric
thresholds, Claude API fallback, RAG few-shot, Pub/Sub push, thread-aware
classification, the agentic triage loop, the self-improving loop, Tailscale
access.

**Rule for the build:** when one of these gets tempting mid-phase, write it
down and keep going. The eval set and the correction log are the things that
make all of them possible later, and they're both in v1 — the extension path
is already paid for.

---

## Checkpoints where the design might change

Places where reality is expected to argue back, and that's fine:

- ~~**Phase 0, model speed.**~~ *Resolved: not a constraint. 2.7–9.9s per
  message, every candidate viable.*
- ~~**Phase 0, calibration.**~~ *Resolved the hard way: self-reported
  confidence carried no signal on any model and was replaced with the
  renormalised token distribution. The design changed, as expected — this was
  correctly flagged as the most likely change in the plan.*
- **Phase 2, calibration and stability on real mail.** The Phase 0 numbers
  come from eleven synthetic emails. Both the model ranking and the threshold
  values are provisional until re-measured here.
- **Phase 2, the `Personal` category.** Clean on three synthetic examples;
  real human mail is messier — forwarded threads, mailing lists and
  recruiters all blur the line with `Updates`.
- **Phase 2, taxonomy.** The confusion matrix may show `Updates` and
  `Promotions` are indistinguishable in practice — at which point merging
  them costs nothing, since they behave identically.
- **Phase 4, backfill volume.** ~3000 is a guess made before excluding
  sent/drafts/chats. Re-measure.

Update `DESIGN.md` when these resolve. A design doc that still describes the
plan rather than the thing is worth less in an interview than one whose
assumptions section shows what got tested and what changed.
