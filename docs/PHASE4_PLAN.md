# Phase 4 — Automation

Companion to `docs/PLAN.md`, which says what Phase 4 contains and what has to
be true before the Azure stages begin. This document says *how* it gets built.

**Start at [Build order](#build-order).** It says which step is current and
what each finished one produced. Then read the amendment log, which lists every
place the build knowingly departs from `docs/PLAN.md` → Phase 4 and from
`DESIGN.md`.

How to read the rest: the numbered sections are the plan as agreed in the
planning session of 2026-11-21, revised at plan review and after an external
review, both on 2026-11-23. Each step gets a more detailed
`Step N implementation` section, written just before it is built, near the
end. Where the two disagree, the step section is newer.

> **Status: SIGNED OFF 2026-11-23.** Planned 2026-11-21. Plan review and the
> external review's thirteen findings were settled on 2026-11-23 (see the
> decisions tables). Building starts at step 1.
>
> **Cut by A13, signed off 2026-12-02.** Steps 1-6 are built. Steps 7 and 8
> are not built, and the gate is one live batch of 50 (A13 §1). Where a
> numbered section below describes something not built, it says so.

---

## Amendment log

**A1 — The gate drops the full dry-run backfill.** *Overridden by A13: no
nights are run, and the gate is one live batch of 50.* `docs/PLAN.md` gates
Phase 4 on a full dry-run backfill inspected via aggregates, then a full live
backfill. Decided by the human on 2026-11-21: the classifier has already been
through the Phase 2 eval, the Phase 3 review of 300 and a live run that was
undone, so a ~18-hour dry pass over ~20,000 messages would mostly repeat
that. Replaced by:
- three live batches of 50, checked by hand, one of them split across older
  mail;
- then the uncapped backfill, one run per night.

See [Gate](#gate).

What this costs, recorded so later readers know: no aggregate view of the
whole backlog exists before anything is written. What covers that instead,
strengthened after the external review (E1, E2):
- **A tripwire between nights.** After each night, 30 randomly sampled
  archived messages are reviewed, plus every archived message in a thread the
  human has replied to. Any costly error stops the backfill before the next
  night. This is an alarm, not a measure of quality: 30 clean messages still
  allow a costly rate of up to about 11% (Wilson, 95%).
- **Undo shown to work at night scale.** Undo is paced and reads labels only
  (§10). After night 1, a plan-only undo over the whole night has to complete
  before night 2 runs.
- **The stop rule on every batch and every night.**
- **The older-mail batch**, the one place the backlog differs from anything
  measured.

**A2 — The poll loop leaves `agent.py`.** *Overridden by A13: neither the
poll loop nor `app/runner.py` is built.* `docs/PLAN.md` puts it in
`app/agent.py`. ADR-0005 requires a seam between *finding work* and
*processing one message*. So `agent.py` keeps only the processing, and the
code that finds and drives work goes in a new `app/runner.py` (§4).

**A3 — Per-message `messages.modify`, not `batchModify` bucketing.**
`docs/PLAN.md` and `DESIGN.md` → Backfill bucket the backfill's writes by
category and flush them with `batchModify`. Rejected for six reasons:
- `batchModify` returns no `labels_after`, which undo's mismatch detection
  needs.
- It returns no per-message result, which dead-letter counting needs.
- It breaks "log the row after the modify" per message.
- It adds a second write call to the guard's allowlist.
- It splits processing one message across a page, which defeats the seam.
- What it would save is about 0.2 s of a ~3 s message. Quota is not a
  constraint at one message every 3 s.

`DESIGN.md` → Backfill is amended when step 7 lands.

**A4 — No `process_one` wrapper and no `RunContext`.** ADR-0005 asks for
"`process_one(message_id)` or similar". The "or similar" is
`agent.classify_and_label`, which already takes one id and runs it to
completion. It is named as the seam in its docstring, and the seam is tested on
its own (§3). Both alternatives were considered and rejected on 2026-11-21:

- **`RunContext`** would have bundled seven per-run keyword arguments. It
  would not enforce "resolved once per run", since that comes from the caller.
  It would add no safety and would make no difference in Azure. What it would
  save is some repeated arguments in three call sites.
- **`process_one`** would have returned a named delivery outcome
  (classified / skipped / failed). `RunTally.add` already reads that off
  `classify_and_label`'s return value in three lines. It is also not the place
  for failure counting, which is the part Azure replaces and so belongs outside
  the seam.

The per-run inputs are still resolved once and passed in, never pulled per
message:
- `run_id` must be shared across a run's rows.
- `dry_run` and the thresholds must not change mid-run (`DESIGN.md` → Config).
- `ids_by_name` is an API call, and its fail-closed check belongs before the
  first write.

**A5 — A file lock replaces the Phase 5 state lock.** `DESIGN.md` →
Concurrency's `IDLE / POLLING / BACKFILLING` enum lived in the webapp, which
ADR-0005 supersedes. Replaced by an OS file lock (§5). It also covers
`undo_run.py --apply`. Undo strips `Agent/Processed`, so a poller running
alongside would immediately reclassify what undo had just reverted.

**A6 — Reconciliation runs in the poll cycle only.** It does not run during the
backfill. `DESIGN.md` already places it at the start of each poll cycle; this
records that the backfill does not run it.

Kept after being questioned at plan review (2026-11-23). The reason is
operational. Until S5 there is no UI, so Needs Review is worked in Gmail
through `label:"Agent/Needs Review"`. Without reconciliation, every re-filed
message keeps that label, and the to-do list only ever grows. The alternative
was removing the label by hand on every re-file, with no reconciliation code.
Rejected because a step the human must remember every time is the one that
slowly stops happening.

**A correction to `DESIGN.md` → Needs Review reconciliation.** It says the
model's original prediction "is lost the moment I re-file". That stopped being
true once the log recorded every prediction. A correction can be rebuilt later
from the log and the message's current labels. So the correction record is a
convenience recorded at the moment of re-filing, not the only copy of the
data. Corrections also cannot measure accuracy: they cover only the messages
the model was unsure of. `DESIGN.md` is amended when step 8 lands.

**A7 — Two kinds of failure, and only one counts toward dead-lettering.**
`DESIGN.md` → Error handling counts every failure toward `Agent/Error`. Agreed
2026-11-21, and tightened after the external review (E5).

Only failures **on an explicit list** count as the message's fault. Everything
else is infrastructure, which ends the run (or, for the poller, the cycle) and
never counts. Otherwise one outage across three poll cycles would dead-letter
every queued message.

A **breaker** stops the process after five message-fault failures in a row.
That many in a row means something systematic is wrong, such as a stale label
id, and it is not the messages' fault.

The fault class is a **field on the log row**, not parsed out of the error
text. See §2.

**A8 — Transport and auth errors are handled in `gmail_client`.**
`docs/BACKLOG.md` → Transport errors records that a socket error currently
halts a run. The poller cannot work that way. The external review (E4) found
two more holes:
- A network failure during the hourly token refresh raises
  `google.auth.exceptions.TransportError`. That is not an `OSError`, so it
  needs its own entry.
- A refresh token that expires mid-run raises `RefreshError`, not
  `NotAuthenticated`.

See §1.

**A9 — The poller does not narrow to `in:inbox`.** `DESIGN.md` → Scope of
processing gives the poller `in:inbox`. Decided by the human at plan review,
2026-11-23: the poller uses the same query as the backfill, which is received
mail not yet in a terminal state. Three reasons:
- One query for both is one difference fewer.
- Once the backlog is done, that query holds only new mail, so the load is
  unchanged at about 18 a day.
- Mail a Gmail filter archives still gets a category.

Nothing overrides Gmail's archiving: `effective_change` only removes `INBOX`
from mail that has it, so archived mail is never put back in the inbox. The
side effect: a poller started before the backfill finishes works through the
backlog, 50 messages a cycle. The gate runs the backfill first.

**A10 — A failure while reading one message's content is that message's
failure.** Phase 3 (step 7 Q2) lets every unexpected exception halt the run.
For an unattended poller, one message whose body breaks the extractor would
then halt every cycle, forever. That is the poison-message case `DESIGN.md` →
Error handling names ("pathological encoding"). Decided at plan review,
2026-11-23: exceptions raised while parsing or extracting one message's
content become an `extract:` failure row, with the traceback in `note`, and
count toward dead-lettering.

The catch wraps only **pure** calls (E6). So `fetch` splits into the network
call and a pure parse, and the prompt is built before the Ollama call rather
than inside it (§1, §3). `except Exception` around the whole of
`classify_and_label` stays rejected, for the reason Phase 3 gave.

**A11 — Undo is changed for Phase 4** (E2, E3). Three changes:
- It reads labels only, paced.
- It skips correction rows.
- It prints windows longer than 24 h in pieces.

`undo.py`'s docstring predicted that reconciliation would break its
"`INBOX`-only removes" check. This is the planned response. See §10.

**A12 — `review_run.py` reads Phase 4 runs** (E8). It reviews the newest row
per message that classified it, can filter to archived messages, can draw a
sample of a set size, and can add every archived message in a thread the human
has replied to. See §11.

**A13 — Phase 4 ends with one live batch of 50, and Azure starts.**
**Status: SIGNED OFF 2026-12-02.** Where it disagrees with anything above
or below it, A13 wins. ADR-0015 records it.

*Why.* Decided by the human on 2026-12-02: the goal now is a working system
migrated to Azure, not a sorted backlog first. Steps 1-6 built what it needs:
the seam, faults, the lock and undo at scale. The live runs need no new code.
`run_pass.py --live` already takes up to 25 messages, prints its undo command,
and `review_run.py` reads any run whose rows are one per message.

*1. Phase 4 is done when:*
- `run_pass.py --live --limit 25` has run twice: the 50 newest unprocessed
  messages.
- The human has reviewed both runs with `review_run.py label <run>`. Every
  archived message is checked against the Phase 2 labelling rules.
  `review_run.py score <run>` figures are recorded.
- The stop rule holds. If a message that should have stayed visible is
  archived, both runs are undone (`undo_run.py --apply --verify`). The
  problem is then planned for before S4, the first cloud stage that writes.
  It does not block S0-S3, which are read-only.
- Each run's undo command, its counts and any failure are recorded under
  Gate results.

*2. Not built in v1*, and nothing in steps 1-6 is removed:
- **Step 7:** `backfill.py`, `runner.drain`, the breaker, `runprint`,
  `fault_of`, the review options (§11) and the guard map (§9).
- **Step 8:** the poller, `double_filed` and startup auth (step 2 C6).
- **The backlog**, about 20,000 messages, stays unprocessed for now. A
  backfill can still be planned later as its own piece of work, run locally.
  It is not done in the cloud: the reason ADR-0004 gives, that the cloud
  would classify with a configuration not measured, still holds.
- **New mail** goes unsorted until a backfill or S4. The human may run
  `run_pass.py --live --limit 25` by hand in the meantime. Those runs get no
  scheduled review.
- **`dead_letter` and `reconcile_needs_review`** keep no production caller,
  and have never run on real mail. The stage that first calls either must
  rehearse it first. Removing `Needs Review` after a re-file is done by hand.

*3. Azure.* S0 gets its own plan. **S3 is the planned finish line:** whether
to start S4-S6 is decided at S3's gate. The cloud stays read-only until S4.
S1 adds a queue consumer that calls `classify_and_label`, as A4 settled. No
poll loop exists to replace.

*4. Process.* Each step section's first line names its process. The human
agrees it with the section, and if in doubt it is **full**.
- **Full:** today's process. For any change to Gmail writes or labels, scopes
  or credentials, undo, the lock or write guard, the log fields undo reads,
  or **what gets archived** (`decision.py`, `prefilter`, thresholds, the
  prompt or the model). From S0, also anything that changes Azure identity,
  roles or secrets, or could delete data.
- **Light:** everything else. A half-page section (about 40 lines), agreed
  before any code. No plan-reviewer or quality-reviewer. Tests, ruff and one
  code-reviewer pass. Its findings are still checked and decided by the human.
- **Both:** a new edge case is built only if without it mail could be hidden
  or lost, undo could be unreliable, or a run could be blocked. From S0,
  security and runaway cost count too. Anything else is one line in
  `docs/BACKLOG.md`. `CLAUDE.md`'s hard rules always apply, whatever the process.

*Rejected:*
- **The plan as agreed** (nights, poller, a sorted backlog first): weeks more
  local code before Azure, which is now the goal.
- **A smaller step 7 with an uncapped backfill:** still several nights, and
  the human chose not to run it yet.
- **No live batch at all:** Phase 3's one live run labelled only 12 messages,
  and steps 2-6 changed the writer since. 50 is the cheapest real check.

*Would change if:* the batch finds a costly error; or the backlog becomes the
priority again.

*On sign-off, and not before:*
- **This plan:** A13's status, the Gate and Gate results, the Build order
  (steps 7-8 not built, step 9 is §1 above), and notes where A13 overrides
  §4, §6-§9 and §11, A1 and A2.
- **`CLAUDE.md`:** the current-phase summary, and the two processes in How
  we work. The current phase becomes the first Azure stage once Phase 4 is
  done.
- **`docs/WORKFLOW_PLAN.md` and the `step-plan` and `step-build` skills:**
  the two processes.
- **A new ADR superseding 0004 and 0005:** the backlog is deferred and still
  local, Phase 4 is cut, and the seam and the Phase 5-6 decisions are kept.
  The old ADRs change only their status lines, and the ADR index follows.
- **`docs/PLAN.md`:** Phase 4's note.
- **`docs/LONGTERM_PLAN.md`:** the precondition (Phase 4 done, per A13; the
  backlog deferred), S1's wording, the §8 backlog note, the decision at S3's
  gate, and the rehearsal rule.
- **`docs/BACKLOG.md`:** the backlog, startup auth and the cut step 7 and 8
  items, so none is lost.

---

## Context

Phase 3 closed on 2026-11-17: gate steps 1-4 done, step 2 failed on action
accuracy and proceeded under A6 of that plan. What it hands over:

- **The writer:** `agent.classify_and_label()`. Fetch, terminal-state check,
  route (reply rule, then allowlist, then model), decide, effective change, one
  atomic `modify_labels`, then log. Dry run unless told otherwise.
- **The write guard:** `tests/test_write_guard.py`.
  - `gmail_client` is the only door to the API, with an allowlist of calls.
  - `MODIFY_LABELS_CALLERS` and `CLASSIFY_AND_LABEL_CALLERS` list who may
    write.
- **Undo:** log-driven, windowed (`undo.MAX_WINDOW` = 24 h), rehearsed, and
  run once against a live run of 12 with a clean `--verify`. **Never run at
  scale**, and unpaced.
- **The review tool:** `scripts/review_run.py`. Reads one row per message per
  run.
- **The run-level helpers:** `queue_query`, `check_limit`, `preflight` and
  `RunTally`, and their caller `scripts/run_pass.py`. Live runs there are
  capped at `LIVE_LIMIT_CAP` = 25.
- **Already in place for this phase:**
  - `decision.decide_dead_letter()`;
  - `config.max_failures_before_error` (3);
  - `config.poll_interval_seconds` (60);
  - `logbook.Source` `"correction"`;
  - `logbook.RunKind` `"poll"` and `"backfill"`.
- **Measured pacing:** 2.9 s a message end to end (Phase 3 gate step 2), 3.9 s
  on step 3. 2.6 s is inference alone. Unpaced `messages.get` sweeps were
  measured dying at the 150th-175th call; a 0.5 s pace was measured to work
  (`docs/BACKLOG.md` → Gmail API quota).

**The backlog.** 18,668 messages on 2026-09-08 (`docs/BACKLOG.md`), growing
by about 18 a day, so roughly 20,000 now. Re-measured in step 1. At about 3 s
a message, one pass is **16-22 hours**. That is short enough that strategy A,
process everything, is the right one.

**What follows from A6 of Phase 3.** About 19% of mail goes to Needs Review.
Across the backlog that is about 3,800 messages kept in the inbox, plus the
keep-`INBOX` categories. The inbox shrinks from about 17,000 to about 5,000-6,000,
not to a handful. **The human decides what to do about old mail in Needs
Review later, in practice, while working through it** (2026-11-21). The
backfill reports Needs Review by received year as information for that
decision. It gates nothing.

---

## Decisions taken (planning session, 2026-11-21)

| Decision | Choice | Rejected |
|---|---|---|
| Backfill strategy | **A: process everything**, newest first. Stopping early *is* strategy B, with no extra code. `--query` narrows by date if wanted | **C** (bulk-archive under a marker label): its free first pass does nothing while the allowlist is empty, `Agent/Bulk-Archived` would be a fourth mailbox state, and it leaves mail uncategorised that ADR-0004 says the cloud never revisits. **B** as a strategy: leaves a third or more of the inbox unprocessed for good |
| Writes | One `messages.modify` per message (A3) | `batchModify` bucketing |
| The seam | `agent.classify_and_label`, as is (A4) | A `process_one` wrapper; a `RunContext` class |
| Finding work | `app/runner.py`: drive a list of ids, count failures, dead-letter at the limit, the poll loop (A2) | The poll loop in `agent.py`; separate `app/backfill.py` and `app/poller.py` modules |
| Resumability | Gmail labels are the cursor. A backfill lists every id up front; an interrupted run is resumed by running it again | Following `pageToken` while labelling: the result set changes underneath it, so pages can skip messages. A cursor or progress file: duplicates state Gmail already holds |
| Progress | Per-message lines as in `run_pass.py`, plus every 50 messages `n/total`, rate and ETA | A progress file or UI (Phase 5 is superseded) |
| Dead-letter: counting | Pure functions in `runner.py` over the log, on the `fault` field (A7). Dry-run and live failures counted separately | Counting every failure (`DESIGN.md`'s original) |
| Dead-letter: applying | `agent.dead_letter()`, reusable: `Agent/Error` alone, `INBOX` kept, one atomic modify, a `"dead_letter"` log row | Applying it inline in the loop, where a DLQ handler could not reuse it |
| Concurrency | `fcntl.flock` on `data/agent.lock`, taken by every process that writes (A5) | A PID file (stale after a crash). The terminal-state check alone (two processes can both fetch a message before either writes). One process with modes (nothing stops a second one) |
| Reconciliation | At the start of each poll cycle only (A6). Removes `Needs Review` only; `INBOX` stays the human's | During the backfill too; archiving re-filed mail automatically |
| Correction record | Structured fields: `original_category`, `original_confidence`, `original_run_id` | The original prediction in `note` text |
| Poll CLI | `scripts/poll.py [--live]`, foreground. Ctrl-C or SIGTERM stops it after the current message | Daemonising; systemd (Phase 6 is superseded); webapp routes (Phase 5 is superseded) |
| Caps | `run_pass.py` keeps `LIVE_LIMIT_CAP` = 25; the backfill and the poller do not use it. `undo.MAX_WINDOW` stays 24 h | Removing the cap from `run_pass.py`; widening undo's window |
| Gate | Live batches, then uncapped nights, then the poller for a day, then a re-file (A1) | `PLAN.md`'s full dry-run backfill; a spot review of old mail before writing (declined by the human, 2026-11-21) |
| Needs Review on old mail | Decided later by the human, in practice. Reported by received year, not gated | An age rule now |
| Dependencies | `httplib2` declared, used directly (§1). Nothing new installed | — |

### Decisions taken (plan review, 2026-11-23)

| # | Decision | Choice |
|---|---|---|
| R1 | A bug reading one message's content | An `extract:` failure row that counts toward dead-lettering (A10) |
| R2 | The poller's query | No `in:inbox`: the same query as the backfill (A9) |
| R3 | `POLL_BATCH` and the failure mark | `POLL_BATCH` = 50; a night with more than 0.5% message-fault failures stops the backfill. Judgement, not measurement: the log's 524 Phase 3 rows (512 dry, 12 live) hold no failure |
| — | Reconciliation | Kept (A6), for the Needs Review to-do list; removing the label by hand rejected |

### Decisions taken (external review, 2026-11-23)

An independent review against the code found no hard-rule breaches and
thirteen findings. The human accepted all thirteen on 2026-11-23. Each was
checked against the code before it was accepted.

| # | Finding | Choice |
|---|---|---|
| E1 | The uncapped backfill had no guard against a costly error | After each night: review **30** randomly sampled archived messages, plus every archived message in a thread the human has replied to. Any costly error stops the backfill before the next night (A1, §11, Gate) |
| E2 | Undo never run at scale; unpaced; windows over 24 h | Undo paced at 0.5 s and planned from `labels_of`. A plan-only undo over night 1's whole window before night 2. Windows printed in ≤24 h pieces (§10) |
| E3 | The plan's claim about undo and corrections was wrong | A correction row records its real change. Undo **skips** correction rows. Three window tests (§3, §10) |
| E4 | The poller dies on errors outside `drain`; the transport list is incomplete; `RefreshError` is unmapped | Retry `TransportError` and `http.client.HTTPException` too. `RefreshError` becomes `NotAuthenticated`. Infrastructure errors at any stage of a cycle end the cycle (§1, §4) |
| E5 | "Any 4xx counts" is too broad; no breaker | An explicit list of counted failures; 429 is infrastructure; a breaker after 5 in a row; a `fault` field (A7, §2) |
| E6 | The `extract` catch needs pure calls to wrap | `fetch` = `fetch_raw` + pure `parse_message`. The prompt is built before the Ollama call (§1, §3) |
| E7 | No received date on the log | `received` on `Record`. `thread_id` added beside it, for E1's replied-thread check (§8) |
| E8 | `review_run.py` cannot read Phase 4 runs | Reviews the newest classifying row per message; filters to archived; samples; adds replied threads (§11) |
| E9 | Dead-letter counts never reset | Count only failures after the message's most recent `dead_letter` row. Requeue procedure stated (§4) |
| E10 | Gate wording | Step 5: "no new `Agent/Error` members". The 0.5% mark counts message-fault failures only. Batch 3 split 25/25 (Gate) |
| E11 | The lock file could wipe its holder text | `os.open(O_RDWR \| O_CREAT)`, truncate only once the lock is held (§5) |
| E12 | "`runner.py` is deleted whole in S1" contradicted the plan | `drain` survives, for local re-classification campaigns. Printing moves to `app/runprint.py` (§4, Azure table) |
| E13 | Four details unspecified | Ctrl-C in `backfill.py`; `dead_letter` when `labels_of` fails; a hand-removed `Needs Review`; a double-filed report at the gate (§3, §4, §6, Gate) |

---

## 1. `app/gmail_client.py`: errors, parsing, and labels without a body

**Transport retry (A8, E4).** `_execute` retries these exceptions, as well as
`HttpError`, with the same backoff:
- `OSError`, which covers socket timeouts, connection resets and DNS
  failures;
- `httplib2.HttpLib2Error`;
- `http.client.HTTPException`;
- `google.auth.exceptions.TransportError`, raised by a network failure during
  the access-token refresh. It inherits from `Exception`, not `OSError`, which
  was checked against the installed `google-auth`.

What survives is raised as `GmailApiError(..., status=None)`.

**Auth (E4).** A `google.auth.exceptions.RefreshError` raised during a
request is re-raised as `NotAuthenticated`, so an expired token exits with a
re-consent message rather than a traceback. Until now only `service()` raised
`NotAuthenticated`.

**Why declare `httplib2`.** It is already installed, as the transport
`google-api-python-client` uses. Catching its exceptions makes it a direct
dependency, and the standard library cannot stand in for it, because it is
not our choice of transport. `google-auth` is already a dependency, through
`google-auth-oauthlib`, and `auth.py` already imports from it.

**Retrying a modify is safe.** A modify that landed and is then retried after
a reset adds labels that are already present and removes ones already absent.
Gmail treats that as a no-op and returns the same `labels_after`. So the
retry needs no special case, and Phase 3's ambiguous-modify note (step 7 Q6)
now applies only when every retry fails.

**`fetch` splits (E6).** `fetch(svc, id)` stays, for existing callers, as
`parse_message(fetch_raw(svc, id))`. `parse_message(response: dict) ->
Message` is pure: the MIME walk, decoding and headers. The agent calls the two
separately, so a network failure can never be caught as a parse failure.

**`labels_of(svc, message_id) -> tuple[str, ...]`.** Uses `messages.get` with
`format="minimal"`: the label ids, no body. It is the same allowlisted call
chain, so the guard does not change. Used by `dead_letter`, reconciliation and
undo, which need a message's labels but not its content.

**Becomes in Azure:** unchanged while Python owns Gmail I/O (LONGTERM §7.5,
ADR-0007 pending). Under the other shape it is ported to C# along with the
guard.

## 2. Failure: the message's fault, or the infrastructure's (A7)

Every failure still writes a failure row for the message in hand, so the log
stays complete. The row's new `fault` field (§8) says whose fault it was, and
that decides what happens next.

**Counted as the message's fault (`fault="message"`). This list is the whole
rule:**

| Failure | Stage |
|---|---|
| `NoCategoryLetter` | `classify` |
| An exception from `parse_message` or from building the prompt (A10) | `extract`, traceback in `note` |
| `GmailApiError` with status 400 or 404 | `fetch` |

**Everything else from Gmail or Ollama is infrastructure
(`fault="infrastructure"`).** The row is written, then `agent.Unavailable` is
raised:
- `OllamaError` after its five tries;
- `GmailApiError` with status `None`, 429 or 5xx after retries;
- any `GmailApiError` on `modify`. A modify that fails after retries is about
  the request, not the message's content: a stale label id, say.

**Not caught at all:**
- `Forbidden` and `NotAuthenticated` (the account): propagate, and the
  process exits.
- Anything else (a bug outside the pure content calls): propagates, and the
  process exits.

A 404 on fetch counts but never accumulates: a deleted message drops out of
the query, so it is never retried.

**The breaker.** `drain` counts message-fault failures in a row. At
`BREAKER` = 5 it raises `runner.Systematic`, and the process stops: the
backfill run, or the poller. It does not just end the cycle, because five in a
row is not transient. Retrying every minute would dead-letter those five after
three cycles.

The cost, accepted: each restart that hits the same unfixed cause adds one
count to the same five messages, so three unfixed restarts in a row would
dead-letter them. `Agent/Error` keeps `INBOX`, and requeuing is one label
removal (§4).

**A change to Phase 3 behaviour, stated plainly.** Today an `OllamaError`
after retries becomes a failure row and the run moves on, spending 30 s on
each later message. After this phase it ends the run: `run_pass.py` prints its
summary and stops, the backfill stops, and the poller ends the cycle. A run
with Ollama down was producing nothing of use anyway.

```python
# app/agent.py
class Unavailable(Exception):
    """Infrastructure failed after its retries. The failure row is written;
    the caller ends the run or the poll cycle. Never counts toward
    dead-lettering."""
```

**Becomes in Azure:** `Unavailable` becomes an abandon with no completion. The
broker's `MaxDeliveryCount` counts *every* delivery, including infrastructure
failures, which this design deliberately does not. That difference is the
comparison ADR-0005 says is worth being able to explain. In Azure an outage
long enough to exhaust deliveries puts messages on the DLQ, and requeuing
them is a DLQ resubmit. The breaker has no direct equivalent there; the
nearest is alerting on DLQ depth.

## 3. `app/agent.py`: the seam, and two more writers

`agent.py` stays the only `app/` module that writes, so `MODIFY_LABELS_CALLERS`
does not change.

**The seam.** `classify_and_label`'s docstring states that it is the
processing seam of ADR-0005, and what that contract is:
- takes one id;
- runs to completion;
- returns `None` for a message already in a terminal state;
- returns a row, possibly a failure row;
- raises only for run-level conditions.

It also states that a future queue consumer calls it as is. **New test:**
the same message processed twice yields one classification, one row and one
modify. The second call returns `None`. ADR-0002 makes this test required once
a broker can deliver a message twice, and it is the test that shows the seam
works.

**Its order changes for E6.** These steps happen in place of today's single
`fetch` and single `classify`:
1. `fetch_raw` — network.
2. `parse_message` — pure, inside the `extract` catch.
3. The terminal-state check.
4. Routing.
5. For the model route only:
   - `classifier.build_user_message` — pure, inside the `extract` catch;
   - then the Ollama call, which takes the built message.

`classifier.classify` gains (or is split into) a form that takes the built
prompt. Its pure and I/O halves stay separate, as `CLAUDE.md` asks. Exact
signatures go in the step 4 section. The row gains `received` and `thread_id`
from the parsed message.

```python
def dead_letter(svc, message_id: str, reason: str, *, ids_by_name, run_id,
                run_kind, dry_run) -> Record | None
```
- `labels_of`, then the terminal-state check, returning `None` if the message
  is terminal.
- **If `labels_of` fails (E13):**
  - infrastructure: `Unavailable`;
  - a 404 (the message is gone): no write and no row, and the fact is
    printed.
- One modify adding `Agent/Error` alone, from `decision.decide_dead_letter()`
  through `effective_change`. `INBOX` is kept.
- A row: `source="dead_letter"`, `reason` in `note`, `prior_labels`,
  `labels_after`.
- On a dry run, the row is written and no modify is made.
- **Becomes in Azure:** the body of the DLQ handler (LONGTERM §2), called
  with the dead-letter reason the broker records.

```python
def reconcile_needs_review(svc, *, ids_by_name, history: Callable[[], list[Record]],
                           run_id, dry_run) -> list[Record]
```
1. Query `label:"Agent/Needs Review"` and any one of the six category labels.
   The query is built with `label_term`, as `categories.REFILED_QUERY`. The
   agent never puts a category label on a Needs Review message, so every hit
   is a human re-file.
2. If there are no hits, return immediately and leave the log unread. That is
   the normal case each minute.
3. Otherwise read the log once, through `history`. For each hit:
   - `labels_of`.
   - **If exactly one category label is present:**
     - One modify removing `Agent/Needs Review` and nothing else. `Processed`
       stays, and `INBOX` stays as the human left it.
     - A row (E3): `source="correction"`,
       `action.remove=("Agent/Needs Review",)`, `prior_labels` from
       `labels_of`, `labels_after` from the modify. `category` is the human's
       choice; the `original_*` fields come from the newest applied model row
       for that message. If no original row exists, the row is still written,
       with `original_*` `None` and a note.
   - **If two or more category labels are present:** ambiguous. No write, no
     row, and a printed warning.

**Known gap (E13).** A re-file where the human removes `Needs Review` by hand
leaves nothing for the query to find, so no correction row is written. Nothing
is lost: A6 records that corrections can be rebuilt from the log and labels.

**Becomes in Azure:** S5's re-file button writes the correction directly. This
sweep survives as a timer Function, to catch re-files made in Gmail itself.

## 4. `app/runner.py`: finding and driving work

> **Not built in v1 (A13).** Kept as the design, should a later plan want it.

```python
class Systematic(Exception): ...   # the breaker tripped (§2)

# pure: no I/O
def counts_toward_dead_letter(record: Record) -> bool     # fault == "message"
def failure_counts(records: Iterable[Record], *, dry_run: bool) -> Counter[str]
    # per message: rows whose dry_run matches and run_kind != "eval", counting
    # only failures AFTER the message's most recent dead_letter row (E9)

# drives ids through the agent; the backfill and every poll cycle use it
def drain(svc, ids: Sequence[str], *, cfg, ids_by_name, allowlist, run_id,
          run_kind, dry_run, counts: Counter[str], stop: threading.Event,
          out: Callable[[str], None]) -> RunTally
    # for each id, until stop is set:
    #   row = classify_and_label(...)
    #   if the row counts: counts[id] += 1, the breaker streak += 1,
    #       and at cfg.max_failures_before_error, dead_letter(...)
    #   any other row resets the streak
    # Unavailable and Systematic propagate to the caller

def poll(svc, *, cfg, ids_by_name, allowlist, run_id, dry_run,
         stop: threading.Event, out) -> None
    # each cycle: [preflight, only after an infrastructure-ended cycle]
    #   -> reconcile_needs_review
    #   -> search_ids(queue_query(), limit=POLL_BATCH)   # same query as the backfill (A9)
    #   -> drain -> stop.wait(cfg.poll_interval_seconds)

def double_filed(svc, ids_by_name) -> list[str]
    # read-only: processed messages carrying two or more category labels
```

- **Infrastructure errors at any stage of a cycle end the cycle, not the
  process (E4).** That covers `Unavailable` from `drain`, `OllamaError` from
  `preflight`, and a `GmailApiError` from `reconcile_needs_review` or
  `search_ids`. The cycle is reported, the loop waits the interval, and the
  next cycle runs `preflight` first.
- **What exits the process:** `Systematic`, `Forbidden`, `NotAuthenticated`,
  a bug, or a requested stop.
- **Counts are read from the log once at start** and kept in memory. A
  poller's counts persist across its cycles.
- **`stop` is checked between messages**, never inside one. A message always
  runs to completion.
- **`POLL_BATCH` = 50**, so one cycle cannot become an unbounded run while the
  backlog is unfinished.
- **Requeuing a dead-lettered message (E9):** fix the cause, then remove
  `Agent/Error` from the message in Gmail. It re-enters the queue with a fresh
  count of zero, because counting starts after its `dead_letter` row.
- **`double_filed` (E13)** finds the one correction reconciliation cannot see:
  the human relabelling a message the model was *confident* about. Its
  query is `label:"Agent/Processed"` plus one term for each of the 15 pairs of
  category labels, built with `label_term`. Report-only, at the gate. Turning
  these into correction rows is a Future Enhancement. A message the human
  only moved back to the inbox, without relabelling it, is invisible even to
  this.

**`app/runprint.py` (E12).** The per-message lines and the run summary move
out of `run_pass.py` (`_describe`, `_summarise`) into their own module. All
three CLIs then print identically, and `run_pass.py` does not depend on
`runner.py`. `RunTally` gains `dead_lettered`. The summary also gains Needs
Review by received year, and the undo windows (§10).

**Becomes in Azure (E12):**
- `poll` becomes the Pub/Sub webhook plus the `history.list` cursor. Deleted
  in S1.
- `failure_counts` and the breaker become `MaxDeliveryCount`. They stop
  applying to the cloud worker.
- **`drain` survives.** It is how the laptop runs a whole-mailbox
  re-classification as just another queue consumer (ADR-0004, LONGTERM §10).
- `POLL_BATCH` goes away, since the queue is the buffer.

## 5. `app/runlock.py` (A5)

```python
class Busy(Exception): ...

@contextmanager
def exclusive(holder: str) -> Iterator[None]
```

- **How it works:**
  - Opens `data/agent.lock` with `os.open(O_RDWR | O_CREAT)`, never mode
    `"w"`, so a process that loses the race cannot wipe the holder's text
    (E11).
  - Takes `fcntl.flock(LOCK_EX | LOCK_NB)`.
  - Only once the lock is held, truncates the file and writes the holder and
    pid.
  - `Busy` reports what the file says.
- **Who takes it:**
  - `scripts/backfill.py --live`;
  - `scripts/poll.py --live`;
  - `scripts/run_pass.py --live`;
  - `scripts/undo_run.py --apply`;
  - `scripts/rehearse_undo.py`.
- **Dry runs and read-only tools don't take it.** They compete for Ollama or
  quota, which is a slowdown, not a correctness problem.
- **The kernel releases the lock when the process dies**, so a crash leaves no
  stale lock to clear by hand. `fcntl` is in the standard library on Linux.
  Not portable to Windows, which nothing here targets.
- **New test:** every script on any writer list refers to
  `runlock.exclusive`. An AST check in the style of the write guard, so a new
  writer cannot forget the lock.
- **Becomes in Azure:** peek-lock, `maxReplicas: 1` and the label check
  (ADR-0002).

## 6. `scripts/backfill.py`

> **Not built in v1 (A13).** Kept as the design, should a later plan want it.

```
backfill.py [--live] [--limit N] [--query TERMS]
```

- **Dry unless `--live`**, like `run_pass.py`. `--limit` is optional; without
  it, everything. `--query` narrows the queue, so
  `--query "before:2024/01/01"` gives part of the older batch.
- `run_kind="backfill"`, one `run_id` per invocation.
- **Order of a run:**
  1. `require_scopes`.
  2. The lock, if live.
  3. Resolve the per-run inputs once.
  4. Print the header (as `run_pass.py` does).
  5. `preflight`.
  6. List every id, newest first, with `agent.queue_query()`. It has no
     `in:inbox`, so already-archived mail is included (`DESIGN.md` →
     Backfill) and gets a category without being put back in the inbox.
     About 1,700 messages, roughly 1.5 hours. `--query in:inbox` leaves them
     out.
  7. `drain`.
  8. Print the summary: Needs Review by received year, and the undo windows
     (§10).
- **Stop (E13):** SIGINT or SIGTERM sets the `threading.Event`, as in §7. The
  current message finishes and the summary prints. `Unavailable` and
  `Systematic` also end the run with the summary printed. Running it again
  resumes.
- Overnight runs are wrapped by the human in `systemd-inhibit --what=sleep`,
  so the laptop does not suspend partway through. That is an operating note,
  not code.

## 7. `scripts/poll.py`

> **Not built in v1 (A13).** Kept as the design, should a later plan want it.

```
poll.py [--live]
```

- **Start:**
  - `require_scopes`, and print the token's days remaining.
  - The lock, if live.
  - Resolve the per-run inputs once. Config is fixed for the life of the
    process; to change it, restart.
  - `preflight`, then `runner.poll`.
- **Stop:** SIGINT or SIGTERM sets the `threading.Event`. The current message
  finishes and the summary prints.
- **Exit codes:** 0 on a requested stop. Non-zero on:
  - `Systematic`;
  - an account error (`NotAuthenticated`: re-consent, then restart);
  - a bug.
- `run_kind="poll"`, one `run_id` per invocation. Undo of a long poller run
  uses the ≤24 h pieces (§10).

## 8. `app/logbook.py`: schema

- `Source` gains `"dead_letter"`.
- `Record` gains these fields. Every new field defaults to `None`, so old rows
  stay valid.

| Field | Type | Set when |
|---|---|---|
| `original_category`, `original_confidence`, `original_run_id` | `Category \| None`, `float \| None`, `str \| None` | correction rows only |
| `fault` | `Literal["message", "infrastructure"] \| None` | failure rows only (A7, E5) |
| `received` | `dt.datetime \| None` | from `Message.internal_date`, whenever parsing succeeded (E7) |
| `thread_id` | `str \| None` | from `Message.thread_id`, whenever parsing succeeded. For the replied-thread review (E1); recorded now for the same reason as `received` |

- **New validators:**
  - The `original_*` fields are allowed only when `source == "correction"`.
  - `fault` is set if and only if `error` is set. Old failure rows, which have
    `error` but no `fault`, are read tolerantly as uncounted. The log holds no
    Phase 3 failure rows anyway.
  - A `dead_letter` row carries no `error`, and its action is at most
    `+Agent/Error`.
  - A `correction` row's action is at most `-Agent/Needs Review`.

`received` and `thread_id` exist because a field added later is missing from
every row written before it, which is the argument `logbook` already makes for
`run_id`.

## 9. The write guard

> **Not built in v1 (A13).** The guard as it stands after step 6 is final for
> v1. No new writer entry point has a caller.

- `ALLOWED_API_CALLS`: unchanged. `labels_of` uses `messages.get`.
- `MODIFY_LABELS_CALLERS`: unchanged. Only `agent.py` writes from `app/`, and
  undo's writes stay in `scripts/undo_run.py`.
- **Rule 5 is generalised:** a map from each writer entry point to the files
  allowed to refer to it.

| Entry point | Allowed callers |
|---|---|
| `agent.classify_and_label` | `scripts/run_pass.py`, `app/runner.py` |
| `agent.dead_letter`, `agent.reconcile_needs_review` | `app/runner.py` |
| `runner.drain`, `runner.poll` | `scripts/backfill.py`, `scripts/poll.py` |

- Plus the lock test from §5.
- `app/runprint.py` and `scripts/review_run.py` are read-only, and on no list.

## 10. Undo at backfill scale (A11, E2, E3)

**The problem.** Undo was rehearsed on 12 messages. It fetches every message
with `format=full`, unpaced, then fetches each one again to verify. A night is
about 12,000 messages. That is the sweep `docs/BACKLOG.md` measured dying at
the 150th fetch. And `undo_run.py` catches `Exception` per message, so the
rest would become slow failures rather than a halt.

**Changes to `scripts/undo_run.py`:**
- Plans and verifies from `gmail_client.labels_of`. Undo never needs a body.
- Paced with `gmail_client.throttle(0.5)` on every per-message call. That is
  the measured-safe rate. The call's own time comes on top, so a plan-only
  pass over a night of 12,000 is about 173 minutes (step 6).

**Changes to `app/undo.py`:**
- **`select` skips `source == "correction"` rows (E3).** Undo reverses the
  agent's classifications, not the human's re-files. When the original row is
  in the same window, `plan_message`'s "earliest against now" already gives a
  full revert: it removes every `Agent/` label gained since the agent first
  touched the message, the human's category included, and puts `INBOX` back
  only if the agent removed it. A window holding only a correction does
  nothing; a mistaken reconciliation is fixed by hand, by putting
  `Needs Review` back. `UnexpectedRow` stays for any other row that removes an
  `Agent/` label.
- **`dead_letter` rows** add an `Agent/` label and remove nothing, so they fit
  the existing shape unchanged. A test confirms undo strips `Agent/Error` and
  leaves `INBOX` alone.
- **`windows_for_run(records, run_id) -> list[tuple[str, str]]`** replaces
  `window_for_run`'s single window for long runs. The run's applied span is
  cut into consecutive pieces of at most `MAX_WINDOW`. The summary prints one
  undo command per piece, newest first, the order to undo them in (step 6
  R8). A night of about 17 h is normally one piece.

**Tests:**
- A window with the original row plus the correction: a full revert, with no
  `UnexpectedRow`.
- A window with the correction alone: no change.
- Gate step 6's shape: model row, then correction, then undo.
- A dead-letter row.
- A run longer than 24 h, giving two pieces that `parse_window` accepts.

**At the gate:** after night 1, a plan-only `undo_run.py` (no `--apply`) over
every piece of that night must complete before night 2 runs. The only read
failures allowed are 404s the human confirms as mail they permanently
deleted, with the number recorded (step 6 R6). It is read-only.

## 11. `scripts/review_run.py` for Phase 4 runs (A12, E1, E8)

> **Not built in v1 (A13).** `review_run.py` as built in Phase 3 reviews the
> gate's runs, each with one row per message.

- **`review.run_rows` keeps one row per message:** the newest row whose
  source is `model`, `prefilter` or `reply` and that has no error. Failure,
  `dead_letter` and `correction` rows are not classifications, so they are not
  reviewed. Phase 3 runs have one row per message, so they read the same as
  before.
- **New `label` options:**
  - `--archived`: only rows whose action removed `INBOX`.
  - `--sample N`: the first N of the existing seeded shuffle, which is already
    a random draw.
  - `--replied`: adds every archived row whose `thread_id` is in a thread
    containing sent mail. Those threads come from one read-only
    `search_refs(svc, "in:sent")`, about 440 messages and a few calls. That is
    where a wrongly archived human message is most likely.
- The nightly review is
  `review_run.py label --run <night> --archived --sample 30 --replied`.

---

## Becomes in Azure — summary

> After A13, `runner`, `poll.py`, `backfill.py` and `runprint` were never built.
> Their rows record the design. The rest is built.

| Phase 4 component | Azure | Survives? |
|---|---|---|
| `agent.classify_and_label` | called by the worker per delivery | **yes, unchanged** — the seam |
| `agent.dead_letter` | DLQ handler | yes, or ported under ADR-0007 |
| `agent.reconcile_needs_review` | S5 re-file action + a timer sweep | yes |
| `agent.Unavailable` | abandon without complete | the idea; the class maps to it |
| `runner.drain` | the queue trigger in the cloud | **yes, locally** — for re-classification campaigns (LONGTERM §10) |
| `runner.failure_counts`, the breaker | `MaxDeliveryCount`; alerting on DLQ depth | not used by the cloud worker |
| `runner.poll` | Pub/Sub push → webhook → `history.list` | **no** — deleted in S1 |
| `runlock` | peek-lock + `maxReplicas: 1` + label check | local only |
| `scripts/backfill.py` | nothing; the backlog is done locally (ADR-0004) | yes, locally, with `drain` |
| `scripts/poll.py` | Container Apps + KEDA | **no** |
| `app/runprint.py` | App Insights traces | locally |
| `gmail_client` error handling, `labels_of` | same, inside the worker | yes |
| undo changes | same tool, reading Table Storage | yes |
| correction rows | Table Storage rows; the future similarity-search source | yes |

---

## Gate

> **Replaced by A13 §1 (2026-12-02):** two live runs of 25, reviewed by the
> human, under the stop rule below. Its steps 1-6 are the gate as agreed, kept
> as the record. They are not run.

**Guards written 2026-11-21 and revised 2026-11-23, before any batch runs.**
Nothing is tuned against any batch or night (the lock-box rule from Phase 2
and Phase 3 still holds).

**Stop rule, for every step below.** If a message that should have stayed
visible is found archived:
1. undo that run's windows (`undo_run.py --apply --verify`), newest first
   (step 6 R8);
2. stop;
3. go back to planning.

1. **Batch 1:** `backfill.py --live --limit 50`, newest first.
   - The human reads every archived message.
   - Pass: the stop rule does not fire, and `Agent/Error` gets no new members.
   - Reported, not gated: failures by `fault`, Needs Review count, source mix.
2. **Batch 2:** the same, which takes the next 50 newest.
3. **Batch 3, older mail, in two halves (E10):**
   - `backfill.py --live --limit 25 --query "before:2024/01/01"`;
   - `backfill.py --live --limit 25 --query "before:2022/01/01"`.

   Judged the same way. Newest first, an unsplit batch would be almost all
   December 2023. The split makes sure mail from before 2022 is seen.
4. **Uncapped:** `backfill.py --live`, overnight, one `run_id` per night,
   until the queue is empty. **After each night, before the next:**
   - **The tripwire (E1):**
     `review_run.py label --run <night> --archived --sample 30 --replied`.
     Any costly error fires the stop rule. Read as an alarm, not a measure
     (A1).
   - **After night 1 only (E2):** a plan-only `undo_run.py` over every window
     piece of the night completes. The only read failures allowed are 404s
     the human confirms as mail they permanently deleted, with the number
     recorded (step 6 R6). Allow about 3 h for 12,000 messages.
   - **Pass:**
     - message-fault failures at most 0.5% of messages processed
       (infrastructure failures are not counted; E10);
     - every new `Agent/Error` message read and explained;
     - the night's undo commands recorded here.
   - A night that breaks the 0.5% mark, or trips the breaker, stops the
     backfill for investigation.
   - **Reported:** Needs Review by received year, from `received`. This is
     the input to the human's later decision about old mail.
5. **Poller, one day:** `poll.py --live` left running.
   - Pass:
     - it exits only when asked, or on an expired token;
     - `Agent/Error` gains no new members (E10);
     - Needs Review non-empty.
   - Reported:
     - Needs Review share of poll rows. Whether that is "overwhelming" is the
       human's judgement.
     - Cycles ended by infrastructure, and why.
     - `runner.double_filed`: any message carrying two category labels, which
       means a confident classification the human has corrected (E13).
6. **Re-file:** take one message classified less than 24 h earlier out of
   Needs Review in Gmail by adding a category label. On the next cycle:
   - exactly one `correction` row, with the human's category and the
     original category, confidence and run id;
   - the row's `action.remove` is `Agent/Needs Review`;
   - `Needs Review` gone;
   - `Processed` kept;
   - `INBOX` as the human left it, confirmed by re-fetch;
   - a plan-only undo over a window covering both the message's model row
     and its correction plans a full revert without `UnexpectedRow`, and one
     over a window covering only the correction plans no change (E3, step 6
     Q3).

### Gate results

**Passed 2026-12-02 (A13 §1).** Two live runs of 25, newest first:

| Run | Changed | Archived | Needs Review | Failures | Undo window |
|---|---|---|---|---|---|
| `20261202T093308-b8a0cb` | 25 | 22 | 2 | 0 | `2026-12-02T09:33:20Z` to `09:34:53Z` |
| `20261202T093622-aa9797` | 25 | 20 | 4 | 0 | `2026-12-02T09:36:28Z` to `09:37:51Z` |

- **The stop rule did not fire.** The human read all 42 archived messages in
  Gmail, and none should have stayed visible. Claude read them too, against
  the Phase 2 labelling rules, and agreed. Model answers: 38 Promotions,
  3 Receipts, 3 Updates.
- **Wrong labels that still archive:** an Australia Post "being prepared by
  the sender" notice was labelled Receipts. By the rules it is Updates.
  Three Promotions could be Updates. Each stays archived either way.
- **Closest call:** an AFL member presale notice at 0.86, Promotions under
  rule 3 as it stood. After the gate, the human added a labelling rule that
  makes it, and a Spotify ticket alert for a followed artist, `To Action`
  (`docs/PHASE2_PLAN.md`, 2026-12-02). The gate is judged by the rules in
  force when it ran, so the result stands. This batch now helped set a rule,
  so it cannot be used to score the prompt change (lock-box rule).
- **Sources:** all 50 were `model`. No allowlist or reply-rule hits.
- **Needs Review:** a new-device sign-in alert at 0.39. That is safe, but the
  rules say `To Action`; see `docs/BACKLOG.md` → Security alerts.
- `review_run.py` was not used, so there are no figures from `score`.

---

## Build order

**Phase 4 complete 2026-12-02.** The gate passed (A13 §1, Gate results). Steps 1 and 2 done 2026-11-24, step 3 2026-11-25,
steps 4 and 5 2026-11-29, step 6 2026-11-30. Steps 7 and 8 not built (A13).

1. **Re-measure the backlog.** A read-only count of `agent.queue_query()` in
   total and by received year, through `gmail_client.count`, run as a one-off
   command with no new file. Recorded in `docs/BACKLOG.md`.
   - **Done 2026-11-24** (`docs/BACKLOG.md` → Re-measured 2026-11-24). The
     queue is **20,317**: 18,625 in the inbox, 1,692 already archived. Years
     2019-2025 are unchanged from September. No received mail is in a
     terminal state. Arrivals are about 21 a day. A full pass is about
     16.4-22.0 h.
2. **`gmail_client` (§1):**
   - **Done 2026-11-24** (Step 2 implementation). The transport list is
     judged by a predicate, `_transient`, after code review (C1-C10). A
     dropped connection is a fetch failure row until step 4. Startup auth
     (C6) is deferred to step 8.
   - the retry set (`OSError`, `HttpLib2Error`, `HTTPException`,
     `TransportError`);
   - `RefreshError` → `NotAuthenticated`;
   - `httplib2` declared;
   - `fetch_raw` + `parse_message`;
   - `labels_of`.
3. **`logbook` schema (§8):** `dead_letter`, the `original_*` fields, `fault`,
   `received`, `thread_id`, validators.
   - **Done 2026-11-25** (Step 3 implementation). Only `fault ⇒ error` is a
     validator. `error ⇒ fault` goes into `append` in step 4 (Q1). Code
     review added two rules (R2, R3): no model output on a dead-letter or
     correction row, and every successful row that answered carries its
     category. All 524 rows in the real log still load, with
     `skipped == 0`.
4. **`agent` (§2, §3):**
   - **Done 2026-11-29** (Step 4 implementation). `Unavailable` and the
     fault table, the reordered seam, `dead_letter`, `reconcile_needs_review`
     and `REFILED_QUERY`; every label change goes through `agent._modify`,
     which owns the dry run. Reconciliation skips a 400 like a 404 (C1).
   - `Unavailable` and the fault classification;
   - `error ⇒ fault` as a write-time check in `logbook.append` (step 3 Q1);
   - the reordered `classify_and_label`, with the `extract` catch around the
     pure calls and the classifier split;
   - `dead_letter`;
   - `reconcile_needs_review` and `categories.REFILED_QUERY`;
   - the seam docstring and the processed-twice test.
5. **`runlock` (§5),** wired into the existing writers (`run_pass.py`,
   `undo_run.py`, `rehearse_undo.py`), plus the lock test.
   - **Done 2026-11-29** (Step 5 implementation). `runlock.exclusive`, an
     empty never-unlinked `data/agent.lock` with no holder text (H1), and
     `held_if(take)` (C5), taken by the three writer scripts on `--live` or
     `--apply`; a write-guard test that every writer script refers to it.
6. **Undo at scale (§10):** `labels_of` and pacing in `undo_run.py`;
   `select` skips corrections; `windows_for_run`; the five tests.
   - **Done 2026-11-30** (Step 6 implementation). One message at a time,
     every per-message call paced, only a 400 or 404 on the planning read
     goes on, and `INBOX` is never restored to mail in Trash or Spam.
     Rehearsed on real mail, M7 included.
7. **Not built (A13).** The backfill (§4, §6, §9, §11):
   - `runner.drain`, the counting and the breaker;
   - `app/runprint.py`, moved from `run_pass.py`, with a test that it prints
     every undo window, newest first (step 6 C2);
   - `scripts/backfill.py`;
   - the guard map;
   - `review_run.py` / `review.py` for Phase 4 runs;
   - **one place that decides whose fault an error is** (step 4 code
     review): a `fault_of(error)` beside a context manager for "`Forbidden`
     escapes, the rest become `Unavailable`", replacing the per-site
     `except` ladders in `agent.py`. Behaviour unchanged, §2's table the
     test.

   `DESIGN.md` → Backfill and Concurrency amended.
8. **Not built (A13).** The poller (§4, §7): `runner.poll`, `runner.double_filed` and
   `scripts/poll.py`. Also startup auth, deferred from step 2 (C6): a
   retryable `RefreshError` or a `TransportError` in `auth.load_credentials`,
   and what the dashboard shows while it lasts. `DESIGN.md` amended:
   - Scope of processing (A9);
   - Error handling (A7, A10);
   - Needs Review reconciliation (A6);
   - Webapp & control flow.
9. **Gate,** as A13 §1. **Done 2026-12-02:** 50 live, 42 archived, no costly
   error (Gate results). **Phase 4 is complete.**

Steps 5 and 6 come before any live batch, so the lock and undo at scale
exist before the gate runs. Per `CLAUDE.md`, each
step is planned in its own section before it is written, and nothing is
committed by Claude.

---

## Step 2 implementation

**Status: AGREED 2026-11-24**, with Q1-Q3 as recommended. **Amended twice the
same day.** First, at review (finding 8), the transport list was narrowed to
the classes that are actually transient, replacing §1's whole `HttpLib2Error`
and `HTTPException`. Then, after an independent code review of the built
step, the list became a predicate, `_transient`, and a retryable
`RefreshError` stopped being retried (see Decisions taken (code review)). Where
the code block below and that section disagree, the later section holds. Covers §1. The agent keeps calling
`fetch`, and the reordering that uses `fetch_raw` + `parse_message`
separately is step 4. One agent behaviour does change, in the interim; see
Changed during build.

### What reading the code turned up

Checked against the installed packages (`google-auth` 2.57.1,
`google-auth-httplib2` 0.4.2, `httplib2` 0.32.0,
`google-api-python-client` 2.200.0, Python 3.12):

1. **None of the four transport exceptions overlap `HttpError`, and three of
   them are not `OSError`.** `google.auth.exceptions.TransportError` and
   `RefreshError` both derive from `GoogleAuthError` → `Exception`.
   `httplib2.HttpLib2Error` and `http.client.HTTPException` derive straight
   from `Exception`. Only socket errors are `OSError`. Today any of these
   escapes `_execute` raw. Which members of those hierarchies to catch is
   finding 8.
2. **A token refresh mid-run happens inside `request.execute()`.**
   `google_auth_httplib2.AuthorizedHttp` refreshes the hourly access token
   in-line. A network failure there is re-raised as `TransportError`, and a
   rejected refresh as `RefreshError`. So `_execute` is the right place to
   catch both. `auth.load_credentials` only covers the refresh made when
   `service()` is built.
3. **`RefreshError` is not always "re-consent".** It carries `.retryable`.
   google-auth sets it to `True` for token-endpoint 5xx, `server_error` and
   `temporarily_unavailable`, after its own retries. It sets it to `False`
   for `invalid_grant`, which is what an expired or revoked refresh token
   gives (seen live on 2026-11-24). §1 maps every `RefreshError` to
   `NotAuthenticated`, so a short Google auth outage would stop the poller
   with a wrong "reconnect" message. See Q1.
4. **A hung connection cannot block forever.** `googleapiclient` builds its
   `httplib2.Http` with `DEFAULT_HTTP_TIMEOUT_SEC` = 60 unless a socket
   default is set, and nothing here sets one. A stall therefore becomes
   `TimeoutError`, an `OSError`, after 60 s. That matters for an unattended
   poller. No change is needed, but a test pins it (below).
5. **`fetch` falls back to the requested id** (`response.get("id",
   message_id)`). A pure `parse_message(response)` cannot, because it is
   never given the id. See Q2.
6. **`scripts/undo_run.py` already catches `RefreshError` itself.** It
   imports it from `google.auth.exceptions`. Once `_execute` maps it, that
   catch becomes unreachable. It is left until step 6, which rewrites
   `undo_run.py`'s reads anyway. Its per-message `except Exception` would also
   swallow the new `GmailApiError(status=None)` as a per-message failure,
   which is also step 6's problem (§10).
7. **`tests/fakes.FakeHttpResponse`'s docstring** says `httplib2` is
   deliberately not reached in tests because it is undeclared. Declaring it
   removes that reason. The stub stays, since `HttpError` needs only two
   attributes, but the docstring is corrected.
8. **Most of httplib2's and `http.client`'s exceptions are not transient**
   (added at review, 2026-11-24). httplib2 defines eleven classes. On the
   request path, only **`ServerNotFoundError`** is a network failure:
   `httplib2/__init__.py:1402-1404` catches the stdlib's DNS failure
   (`socket.gaierror`, an `OSError`) and re-raises it as this type, so a
   Wi-Fi drop arrives as httplib2's class, not as `OSError`. The other ten
   (`RedirectLimit`, `RedirectMissingLocation`, `RelativeURIError`,
   `MalformedHeader`, the digest-auth and proxy errors, and
   `FailedToDecompressContent`) describe a bug or a misconfiguration. Catching
   the whole `HttpLib2Error` would retry those seven times and then report a
   bug as "infrastructure". The same holds in `http.client`: `IncompleteRead`,
   `BadStatusLine` (which `RemoteDisconnected` subclasses) and
   `ImproperConnectionState` mean a connection that broke or went stale, but
   `InvalidURL`, `LineTooLong` and `UnknownProtocol` do not. So the list
   names the transient classes only, and everything else propagates as a
   bug. Rejected ways to avoid naming httplib2:
   - matching on the class name as a string, which hides the dependency
     rather than removing it;
   - replacing `googleapiclient` with direct REST calls through google-auth's
     `AuthorizedSession`. That rewrites `gmail_client`'s I/O, the guard and
     the fakes, and belongs to the ADR-0007 decision.

### `app/gmail_client.py`

```python
import http.client

import httplib2
from google.auth.exceptions import RefreshError, TransportError

# SUPERSEDED by `_transient` after code review (C1, C2); kept as agreed.
# Raised below HttpError: the connection, not the API, failed. Retried with
# the same backoff; what survives is GmailApiError(status=None), which
# agent (step 4) treats as infrastructure. Transient classes ONLY (finding 8):
# the rest of each hierarchy is a bug and must propagate, not be retried.
TRANSPORT_ERRORS: tuple[type[Exception], ...] = (
    OSError,                              # socket timeout, reset, SSL
    httplib2.ServerNotFoundError,         # DNS failure, re-raised by httplib2
    http.client.IncompleteRead,           # connection cut mid-body
    http.client.BadStatusLine,            # incl. RemoteDisconnected
    http.client.ImproperConnectionState,  # a stale kept-alive connection
    TransportError,                       # network failure during token refresh
)
```

`_execute` gains two `except` clauses after `HttpError`:

```python
        except RefreshError as error:
            if not error.retryable:                       # Q1
                raise NotAuthenticated(
                    "The refresh token was rejected mid-run. Reconnect via "
                    "/auth/start, then restart."
                ) from error
            failure = error
        except TRANSPORT_ERRORS as error:
            failure = error
        # both: retried with the same equal-jitter backoff, counted in
        # retry_count; on the final attempt
        #   raise GmailApiError(f"{type(failure).__name__}: {failure}",
        #                       status=None) from failure
```

The backoff loop is shared, not copied. The `HttpError` branch keeps its own
`_retryable` check, and the delay computation moves to a small `_backoff
(attempt)` helper so all three branches sleep the same way.

```python
def fetch_raw(svc, message_id: str) -> dict
    # unchanged call; docstring now says it is the network half of fetch,
    # and the agent's (from step 4), not only the measurement scripts'

def parse_message(response: dict) -> Message
    # pure: the body of today's fetch, moved. No I/O, no svc.
    # id = response["id"] (Q2); every other field keeps today's tolerant .get

def fetch(svc, message_id: str) -> Message
    return parse_message(fetch_raw(svc, message_id))   # existing callers unchanged

def labels_of(svc, message_id: str) -> tuple[str, ...]
    # messages.get(userId="me", id=..., format="minimal") through _execute;
    # returns tuple(response.get("labelIds") or ()). No body, no headers.
```

**Retrying non-idempotent calls on a transport error.** `modify` sets labels
rather than toggling them, so a retry is a no-op (§1). `labels.create` can
409 on a retry if the first call landed, which is the same case its docstring
already covers for a lost 5xx. `list` and `get` are reads.

### `pyproject.toml`

`uv add httplib2`: a bare name, like every other entry (Q3). The comment says
it is declared to catch one class, `ServerNotFoundError`, and is never used to
make a request; the transport is `googleapiclient`'s choice, not ours. It is
already installed at 0.32.0, so the lock file should change only to list it
as a direct dependency.

`google-auth` and `requests` are left out of this step, although both are
imported directly and declared nowhere. They are recorded in
`docs/BACKLOG.md` → Undeclared direct dependencies, a pre-existing issue
this step only makes one import worse.

### The guard

No change. `labels_of` is `("messages", "get")`, already on
`ALLOWED_API_CALLS`. The guard records the call chain, not its arguments, so
`format="minimal"` needs no entry. `parse_message` makes no API call.

### Tests (`tests/test_gmail_client.py`, using `FlakyRequest`)

- Each class in `TRANSPORT_ERRORS`, one instance each (parametrised), is
  retried until it succeeds. `RemoteDisconnected` is included as the case that
  is both an `OSError` and a `BadStatusLine`.
- A non-transient member of each hierarchy (`httplib2.RedirectLimit`,
  `httplib2.RelativeURIError`, `http.client.InvalidURL`) is raised on the
  first attempt: unchanged, not retried, and not wrapped as `GmailApiError`
  (finding 8).
- A transport error that outlasts every attempt becomes `GmailApiError` with
  `status is None`, `__cause__` the original, and the type name in the text.
- Transport retries count in `retry_count` and use the same capped,
  equal-jitter delays. This is checked through the existing sleep-recording
  fixture.
- A non-retryable `RefreshError` becomes `NotAuthenticated` on the first
  attempt, with no retries.
- A retryable `RefreshError` is retried, and if it survives it becomes
  `GmailApiError(status=None)`, not `NotAuthenticated` (Q1).
- `NotAuthenticated` is not a `GmailApiError`. This pins that the agent's
  `except GmailApiError` cannot turn an expired token into a failure row
  per message.
- `parse_message` with the existing `fetch` test's response gives the same
  `Message`. The test touches no fake service, which shows it is pure.
- `parse_message` on a response without `"id"` raises (Q2).
- `fetch` equals `parse_message(fetch_raw(...))`. The existing fetch test is
  kept unchanged as the regression check.
- `labels_of` sends `format="minimal"` and returns the label ids as a tuple.
  A response with no `labelIds` gives `()`.
- A real `httplib2.Http` from `googleapiclient.http.build_http()` has a
  non-`None` timeout (finding 4). This pins the property the retry relies on.

### Not in this step

- The agent's use of the split, `fault`, and `Unavailable`: step 4.
- `undo_run.py`'s `RefreshError` catch and per-message `except Exception`:
  step 6 (finding 6).
- Startup auth, deferred to step 8 (C6). A retryable `RefreshError` while
  `service()` refreshes at startup (`auth.load_credentials`) still reads as
  "re-consent". A `TransportError` there still propagates as a traceback. This
  happens only at process start, where exiting is the right outcome; the
  poller is started by a human.

### Files touched

`app/gmail_client.py`, `tests/test_gmail_client.py`, `tests/fakes.py`
(docstring), `tests/test_agent.py` (see below), `pyproject.toml`, `uv.lock`.

### Design questions

- **Q1 — `RefreshError` by `.retryable`.** *Recommended:* non-retryable →
  `NotAuthenticated`; retryable → retried as transport, then
  `GmailApiError(None)` (infrastructure, so the poller ends the cycle and
  tries again later). This departs from §1's "every `RefreshError`". The
  rejected option, mapping all of them, treats a Google 503 at the token
  endpoint as an expired consent, which stops the poller for a fault that
  fixes itself.
- **Q2 — `parse_message` and a missing id.** *Recommended:* `response["id"]`,
  strict. A `messages.get` response without an id is malformed. Under A10
  it becomes an `extract:` failure, and the agent never writes using an id it
  invented. The rejected option, `parse_message(response, message_id)`, keeps
  today's fallback but gives the pure function an argument that exists only
  to cover a response Gmail never sends.
- **Q3 — `httplib2` unpinned.** *Recommended:* a bare name, like the rest of
  `pyproject.toml`, with `uv.lock` doing the pinning. The exception classes
  caught here have existed across httplib2's 0.x history.

### Changed during build, 2026-11-24

- **The agent's handling of a dropped connection changes now, not in step 4.**
  This section first said nothing outside `gmail_client` would change, but
  `test_agent.test_mailbox_wide_errors_halt_the_run` showed otherwise. A
  `TimeoutError` used to escape `_execute` raw and halt the run. Now it is
  retried and then raised as `GmailApiError(status=None)`. The agent catches
  `GmailApiError` on fetch, so it writes a `fetch:` failure row and the run
  continues. Each message costs about 47 s of backoff when the connection
  fails at once (unreachable, refused). When every attempt times out, it is
  seven 60 s timeouts plus the backoff, about 8 minutes, so a 25-message live
  run through an outage would take about 3 hours (code review C4). `--live`
  is not blocked; it is simply not run before step 4. That holds until step 4
  makes it `fault="infrastructure"` and raises `Unavailable`. It is
  harmless meanwhile: no live run is planned before step 4, and a row with
  `error` but no `fault` reads as uncounted (§8). The case moved out of the
  halt test into
  `test_a_transport_failure_after_retries_is_a_fetch_failure_row`, which says
  step 4 replaces it.
- **A rejected refresh still halts, as `NotAuthenticated`.** The halt test's
  two `RefreshError("invalid_grant")` cases now expect `NotAuthenticated`
  (Q1). They still assert that no row is written.
- **`pyproject.toml` was edited by hand, then `uv lock` was run,** rather
  than `uv add`, which would have written a `>=` bound (Q3). The lock gained
  only the two lines listing `httplib2` as a direct dependency. 0.32.0 is
  unchanged.
- **The negative test was checked against the mistake it guards against.**
  With `ServerNotFoundError` put back to `HttpLib2Error`, the `RedirectLimit`
  and `RelativeURIError` cases fail. Restored afterwards.

### Decisions taken (code review, 2026-11-24)

An independent review of the built step, before commit, made ten findings.
Each was checked against the installed source before being accepted. The
human agreed the choices below on 2026-11-24.

| # | Finding | Choice |
|---|---|---|
| C1 | Catching every `TransportError` is too broad: during a refresh, `google_auth_httplib2` wraps *every* `HttpLib2Error` and `HTTPException` in it, so a wrapped `RedirectLimit` was retried as an outage | Judge what it wraps: `_transient(error.args[0])`. A `TransportError` wrapping no exception is not transient |
| C2 | Catching all of `OSError` is too broad: a substituted certificate (`SSLCertVerificationError`), a missing CA bundle (`FileNotFoundError`) | A predicate, `_transient`, over four caught families. **The review's suggested fix was rejected:** `TimeoutError` + `ConnectionError` + SSL would have missed `ENETUNREACH`, `EHOSTUNREACH` and `ENETDOWN`, which are *plain* `OSError` (checked), and "network is unreachable" is what a wifi drop raises at connect. Those count by errno |
| C3 | `parse_message`'s docstring described step 4's `extract:` handling as current | Docstring corrected: until step 4 the `KeyError` halts the run like any unexpected exception. Behaviour kept (Q2): Gmail never sends a response without an id |
| C4 | A sustained outage costs about 8 minutes a message before step 4 | Recorded under Changed during build, with the corrected figure. No code |
| C5 | `agent.py`'s module docstring still said a transport error halts the run | Corrected |
| C6 | `auth.load_credentials` still reads a *retryable* `RefreshError` at startup as "re-consent" | **Deferred to step 8.** `load_credentials` also backs `auth.status()`, which drives the dashboard, so re-raising there would turn a token-endpoint blip into a 500 page. That is a design question about startup and the dashboard, and `poll.py`'s start is where startup auth is handled. Joins the startup `TransportError` under Not in this step. A shared helper for `error.retryable` was rejected: one attribute does not need a name |
| C7 | google-auth retries a refresh up to 3 times itself, so 7 attempts here meant up to 21 token requests | A retryable `RefreshError` becomes `GmailApiError(status=None)` on the first attempt, with no retries of our own. This amends Q1's "retried as transport" |
| C8 | `labels_of` has no caller; `undo_run.py` still fetches bodies to read labels, and its `except RefreshError` is now dead | Step 6, as planned |
| C9 | The timeout test checked a fresh `build_http()`, not the `Http` that `service()` builds | Pins `service(Credentials(token=...))._http.http.timeout`, reading private attributes, which is accepted in a pin test. It builds offline, as checked under `unshare -n` |
| C10 | The coverage self-check only required a positive case per class, so widening to a whole family would pass it | One table of `(error, transient?)` in both directions. A self-check requires a positive case for every type and errno rule and a negative one for every caught family |

**What the code is now** (`app/gmail_client.py`):

```python
TRANSPORT_FAMILIES = (OSError, httplib2.HttpLib2Error,
                      http.client.HTTPException, TransportError)   # caught, then judged
TRANSIENT_TYPES = (TimeoutError, ConnectionError, ssl.SSLError, socket.gaierror,
                   httplib2.ServerNotFoundError, http.client.IncompleteRead,
                   http.client.BadStatusLine, http.client.ImproperConnectionState)
UNREACHABLE_ERRNOS = frozenset({errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN})

def _transient(error: BaseException) -> bool
    # TransportError -> judge args[0]; SSLCertVerificationError -> False;
    # TRANSIENT_TYPES -> True; else OSError with an UNREACHABLE_ERRNOS errno

# in _execute, after HttpError:
#   RefreshError, not retryable -> NotAuthenticated
#   RefreshError, retryable     -> GmailApiError(status=None), first attempt
#   TRANSPORT_FAMILIES          -> not _transient: re-raised untouched;
#                                  else retried, then GmailApiError(status=None)
```

`socket.gaierror` is in the list although httplib2 normally converts it to
`ServerNotFoundError`. It is transient by definition and costs nothing.

**Each fix was checked against the regression it guards against.** One at a
time, with the file restored after each:
- widening to every family member fails 24 tests;
- dropping the errno rule fails 7;
- not unwrapping `TransportError` fails 8;
- retrying a retryable refresh again fails 1.

### Recorded when done

744 tests pass, up from 677, and ruff is clean. Built 2026-11-24, amended
after code review the same day, and left uncommitted for the human.

---

## Step 3 implementation

**Status: AGREED 2026-11-25.** Q1 (a) and Q2 as recommended; Q3 declined;
Q4 and Q5 as recommended. Covers §8. Schema only: nothing
that sets the new fields is built here. The agent sets `fault`, `received`,
`thread_id` and writes `dead_letter` and `correction` rows in step 4. Undo
learns to skip corrections in step 6.

### What reading the code turned up

1. **Every row in the real log loads under the proposed schema.** Checked
   read-only on 2026-11-24 with a one-off scratch script, outside the repo
   and not kept (review R4). It subclasses today's `Record` with the six fields, the `Source` value
   and the validators below, then validates every line of
   `data/classifications.jsonl` twice: once under today's `Record` as a
   baseline and once under the subclass. It prints counts only, no ids,
   senders or subjects. Result:
   - 524 non-blank lines; 524 load under today's schema, 524 under the
     proposed one.
   - Shapes: 510 `model` dry, 12 `model` live, 2 `reply` dry. All
     `run_kind="manual"`. **No failure rows**, no `correction` or
     `dead_letter` rows, and no row removes an `Agent/` label.
   - No row already carries any of the six new keys, and no key on disk is
     missing from the proposed model.

   The check is repeated against the built code, through `logbook.read_all`
   (expecting `skipped == 0`), before the step is recorded as done.
2. **"`fault` is set if and only if `error` is set" cannot land whole in
   this step.** Two reasons:
   - **Writers that exist today build failure rows without `fault`.**
     `agent.classify_and_label` has three (`fetch`, `classify`, `modify`),
     and step 2's interim behaviour (Changed during build) means a dropped
     connection writes one now. Test fixtures do the same:
     `test_review.failure_row`, `test_undo.row(error=...)`, and five tests
     in `test_logbook.py`. Requiring `fault` now means doing step 4's
     fault classification in step 3.
   - **A validator cannot be strict on write and tolerant on read.**
     Validators run on construction *and* in `read_all`'s
     `model_validate_json`. `read_all` turns a validator failure into a
     skipped line. So an old failure row with no `fault` would not be "read
     tolerantly as uncounted", as §8 says. It would vanish and be counted as
     damage. See Q1.
3. **Two parsing fallbacks would become recorded facts.**
   `gmail_client._internal_date` returns the epoch (1970-01-01) when
   `internalDate` is missing, and `parse_message` gives `thread_id=""` when
   `threadId` is missing. Copied straight into `received` and `thread_id`,
   that would put 1970 in the "Needs Review by received year" report, and
   `""` as a thread. Gmail always sends both, so this is a robustness
   point, not a measured problem. Mapping them to `None` is the row
   builder's job, in step 4 (Q4).
4. **Consumers of `Record`, and when each first meets a new row shape.**
   Nothing writes the new shapes before step 4, and no live run happens
   before step 7, so none of these breaks in this step:
   - **`undo.applied` / `select`:** a `dead_letter` row adds `Agent/Error`,
     which is in `AGENT_LABELS`, and removes nothing, so it already passes
     the shape check and counts as applied. That is the intended result
     (§10), and it means `orphans` treats it as explained. A `correction`
     row raises `UnexpectedRow` until step 6 makes `select` skip it. That
     is what `undo.py`'s docstring predicted.
   - **`review.run_rows`** raises on two rows for one message in a run.
     A failure row followed by a `dead_letter` row in the same run would
     trigger it. Step 7 (§11) replaces it.
   - **`agent.RunTally.add`** would count a `dead_letter` row under
     `by_source`. It is never passed one until `drain` (step 7).
   - **`scripts/run_pass.py`'s `_describe`** formats `row.source` only on
     the success branch, so it is unaffected.
   - **`test_agent`'s `logged() == [row]` equalities** compare two
     `Record`s whose new fields are both `None`, so they hold.
5. **Every new row grows by six `null` keys.** `append` uses
   `model_dump_json()` with no exclusions. That is about 120 bytes on a
   row averaging about 860 bytes today (452,224 bytes / 524 rows), or
   roughly 2.4 MB across a 20,000-message backfill. See Q5.
6. **A Needs Review decision always carries a category and a confidence.**
   `decision.decide` sets both before checking the threshold. So the
   correction's original, which is the newest applied *model* row (§3),
   always has all three `original_*` values. That was the argument for
   Q3's rule, which was declined.
7. **A correction or dead-letter attempt that fails is not specified.**
   §3 says a 404 on `labels_of` in `dead_letter` writes no row, and an
   infrastructure failure raises `Unavailable`. It does not say whether
   either, or a failed reconciliation modify, writes a failure row, and
   under which `source`. The validators below allow a failed `correction`
   row with an empty change, and forbid a `dead_letter` row with an error
   (§8). That is a step 4 decision, recorded here so it is not made by
   accident.

### `app/logbook.py`

```python
from app.categories import ERROR, NEEDS_REVIEW, Category

# `dead_letter` is `agent.dead_letter` (§3): Agent/Error alone, INBOX kept.
Source = Literal["model", "prefilter", "reply", "correction", "dead_letter"]

# Whose fault a failure was (A7, §2). Only "message" counts toward
# dead-lettering; "infrastructure" ends the run or the poll cycle.
Fault = Literal["message", "infrastructure"]


class Record(BaseModel):
    ...
    message_id: str
    sender: str = ""
    subject: str = ""
    # When Gmail received the message (`Message.internal_date`), and its
    # thread. Set whenever parsing succeeded (step 4). Recorded from Phase 4
    # for the same reason as run_id: a field added later is absent from every
    # row written before it. `received` gives Needs Review by received year
    # (E7); `thread_id` gives the replied-thread review (E1).
    received: dt.datetime | None = None
    thread_id: str | None = None

    source: Source | None
    category: Category | None = None        # on a correction: the human's choice
    confidence: float | None = None
    # Correction rows only (§3): the model row the human overrode. Structured
    # fields, not note text, so a correction can be joined to its original
    # without parsing (planning session decisions table).
    original_category: Category | None = None
    original_confidence: float | None = None
    original_run_id: str | None = None
    ...
    error: str | None = None
    # Failure rows only. Whose fault, so counting never parses `error` (A7).
    fault: Fault | None = None
    note: str | None = None
```

Placement is for reading the row: message facts beside `sender`/`subject`,
the original beside the category it was replaced by, `fault` beside
`error`. JSON key order changes for new rows; nothing reads by position.

`_consistent` gains four rules. It stays one validator, and its docstring
becomes "eight rules":

```python
        originals = (self.original_category, self.original_confidence,
                     self.original_run_id)
        if self.source != "correction" and any(v is not None for v in originals):
            raise ValueError("original_* fields belong only on a correction row")
        if self.fault is not None and self.error is None:                # Q1
            raise ValueError("a row with a fault must carry an error")
        if self.source == "dead_letter":
            if self.error is not None:
                raise ValueError("a dead_letter row carries no error")
            if self.action.remove or set(self.action.add) - {ERROR}:    # Q2
                raise ValueError("a dead_letter row's change is at most +Agent/Error")
        if self.source == "correction":
            if self.action.add or set(self.action.remove) - {NEEDS_REVIEW}:  # Q2
                raise ValueError("a correction row's change is at most -Agent/Needs Review")
```

These rules sit beside the existing four, which already apply to the new
shapes:
- a `dead_letter` or `correction` row with a change must carry
  `prior_labels` (rule 1); both get them from `labels_of`;
- a dry run has no `labels_after` (rule 3);
- a failed row changes nothing (rule 2).

The `retained_mass` comment ("None for prefilter hits and corrections")
gains dead-letter rows. `read_all` and `append` are unchanged.

### Tests (`tests/test_logbook.py`)

**Old rows stay valid:**
- A line shaped exactly like a Phase 3 row (today's `record()` dumped, with
  the six new keys removed from the JSON) reads with `skipped == 0` and all
  six fields `None`.
- A Phase 3 failure row (`error` set, no `fault`) reads as a row, not as a
  skipped line (Q1).

**Round trips:**
- `received` (tz-aware) and `thread_id` survive `append` → `read_all`, and
  `received` is written as ISO 8601 with its offset.
- A correction row with all three `original_*` values, and
  `action.remove == (NEEDS_REVIEW,)`, round-trips. `original_category`
  serialises as its label name, like `category`.
- A failure row with `fault="message"`, and one with
  `fault="infrastructure"`.
- A live `dead_letter` row adding `Agent/Error` with `prior_labels` and
  `labels_after`, and a dry one without `labels_after`.

**Refused at construction (strict writes):**
- `fault` on a row with no error.
- `fault="whenever"`, and `source="dead_letter"` accepted while
  `"dead-letter"` is refused. These extend the existing parametrised
  unknown-enum test.
- Each `original_*` field on a `model` row (parametrised over the three).
- A correction that adds anything, or removes `INBOX` (parametrised).
- A `dead_letter` row that removes `INBOX`, adds `Agent/Processed`, or
  carries an `error` (parametrised).

**Pinned as the step 3 state, to change in step 4:**
- A failure row with an `error` and no `fault` can still be built and
  appended. Its docstring says step 4 moves `error ⇒ fault` into `append`
  (Q1), and that this test changes then.

The existing tests, and every consumer's (`test_agent`, `test_undo`,
`test_review`), run unchanged. That is the check that nothing reading
`Record` broke. Ruff clean.

### Not in this step

- Setting any of the fields: `fault`, `received`, `thread_id` on the
  agent's rows; `dead_letter` and `correction` rows (step 4).
- The `error ⇒ fault` direction, as a write-time check in `append` (step 4,
  Q1).
- Mapping the epoch and `""` fallbacks to `None` (step 4, finding 3).
- Whether a failed `dead_letter` or reconciliation writes a row, and with
  which `source` (step 4, finding 7).
- `undo.select` skipping corrections, and the dead-letter undo test (step 6,
  §10).
- `review.run_rows`, `RunTally` and `failure_counts` reading the new rows
  (step 7).

### Files touched

`app/logbook.py`, `tests/test_logbook.py`, and this plan (Build order, once
done). After code review, also `tests/test_undo.py`, for its `row()`
fixture (R3). Nothing in `data/` is changed or committed; the log is only read.

### Design questions

- **Q1 — `fault` and `error`: which direction is enforced, and where.**
  **Agreed 2026-11-25 (option a).** The validator enforces `fault ⇒ error` now. Step 4 adds
  `error ⇒ fault` as a check in `logbook.append`, not in the validator,
  in the same diff that makes the agent set `fault` on every failure.
  Writes are then strict both ways, and reads still accept old and
  interim failure rows as rows, which is what §8's "read tolerantly as
  uncounted" needs (finding 2). `runner.counts_toward_dead_letter`
  already reads `fault == "message"`, so a row with no `fault` is
  uncounted by construction. Rejected:
  - **the full "iff" validator now:** it pulls step 4's fault
    classification into this step and turns old failure rows into skipped
    lines;
  - **pydantic validation context** (strict when built, lenient when
    read): `Record(...)` takes no context, so `append` would have to
    re-validate anyway. That is more machinery than one `if`;
  - **never enforcing `error ⇒ fault`, leaving it to the agent's tests:**
    a counted failure the writer forgot to classify would then be
    silently uncounted, and the breaker would never see it.
- **Q2 — "at most", not "exactly", for the dead-letter and correction
  changes.** **Agreed 2026-11-25**, as §8 words it. The validators guard what undo
  must be able to invert safely: nothing outside `+Agent/Error`, nothing
  outside `-Agent/Needs Review`. Whether the change is *non-empty* is the
  writer's behaviour. The terminal-state check makes it always so for
  `dead_letter`, and step 4's tests assert that. Rejected: "exactly",
  which would also forbid the failed, empty-change correction that
  finding 7 leaves open for step 4.
- **Q3 — `original_*` all set or all `None`.** **Decided 2026-11-25: no.**
  The human judged it unnecessary protection. Only §8's rule stays: the
  `original_*` fields may appear only on a correction row. Finding 6 still
  holds, so a partial set would be a bug, but step 4's tests are where that
  is caught.
- **Q4 — No validators on `received` or `thread_id`.** **Agreed
  2026-11-25.**
  types only, like `timestamp`, which has no timezone check either. The
  epoch and `""` fallbacks are mapped to `None` where the row is built
  (step 4), which is the only place that knows they are fallbacks.
  Rejected: `logbook` refusing `received == epoch` or `thread_id == ""`.
  That makes the log schema know `gmail_client`'s fallback values, and
  makes a whole row unwritable over one optional field.
- **Q5 — Keep writing `null` for unset fields.** **Agreed 2026-11-25**, as
  today. About 2.4 MB over the backfill (finding 5) is not worth a
  behaviour change. `exclude_none` would also change every existing field's
  on-disk shape, and an absent key cannot be told apart from a row written
  before the field existed. Rejected: `model_dump_json(exclude_none=True)`.

### Changed during build, 2026-11-25

- **The correction rule is one `if`, not two.** The agreed snippet nests
  `if self.action.add or ...` inside `if self.source == "correction":`, and
  ruff's SIM102 refuses that. The two conditions are joined with `and`,
  which behaves the same. The dead-letter block stays nested because it
  holds two rules.
- **The unknown-enum test now checks *which* field was refused.** Extending
  it with `fault="whenever"` exposed a weakness. `record()` has no `error`,
  so the row would break `fault ⇒ error` too, and a bare
  `pytest.raises(ValueError)` could not tell the two refusals apart. Field
  errors stop pydantic before the `after` validator runs, so today it is the
  enum that fails. The test now asserts that the error's `loc` is exactly
  that field, for all four cases, including the two that existed before.
- **`_consistent`'s docstring explains why only one direction is checked**,
  so step 4 finds the reason in the code as well as here.
- **Two rules were added, and a fourth file touched, after code review.**
  See the table below.

### Decisions taken (code review, 2026-11-25)

The human reviewed the built step before committing and made four findings.
Each was checked against the code. The choices below were agreed on
2026-11-25.

| # | Finding | Choice |
|---|---|---|
| R1 | `_consistent`'s docstring said "eight rules", but it has nine `raise`s, because the plan counted the dead-letter block as one rule | The count is dropped: "The rules a row cannot break". A number is one more thing to keep in sync |
| R2 | Nothing stopped a `dead_letter` row carrying model output (`category`, `confidence`, `distribution`, `retained_mass`). If step 4 built one by copying the classify row, reports would count it as a classification | Enforced in `_consistent`, which restates what `decision.decide_dead_letter` already returns. **Extended to `correction` rows**, except `category`, which is the human's choice there: a confidence next to it could not say whose it was, and the overridden one belongs in `original_confidence`. `model`, `prompt_id` and the thresholds stay allowed. They are settings in force, not output |
| R3 | A successful correction with `category=None` was accepted, which is useless to the correction corpus. A separate question from Q3, which stands | **Generalised:** a row with no error from `model`, `prefilter`, `reply` or `correction` must carry a `category`. `decision` leaves it None only on a failure or a dead-letter, and all 524 real rows comply. A failed correction may still lack one, which keeps finding 7 open for step 4. Rejected: corrections only, as the review worded it, which is the same `if` with fewer sources |
| R4 | Finding 1 cited a scratch-directory path that will not survive | Replaced by prose. The check was a one-off, and Recorded when done repeats it through the real `read_all`. Rejected: moving the script into `scripts/` |

**R3 broke a consumer's fixture, and the fixture was changed.**
`test_undo.row()` built successful `model` rows with no category, because
undo never reads it. That is a row no writer produces, and the new rule
exists to forbid exactly that, so the human chose to fix the fixture over
narrowing the rule. `row()` takes `category=Category.RECEIPTS` and passes
`None` when `error` is set. Undo's code and every assertion in
`test_undo.py` are unchanged.

### Recorded when done

- **Tests:** 776 pass, up from 744, and ruff is clean. `test_logbook.py`
  collects 60, up from 28: 30 new tests (12 of them from the review) and 2
  new cases on the unknown-enum parametrisation. `test_agent` and
  `test_review` run unchanged. `test_undo` runs with its `row()` fixture
  changed and its assertions unchanged (R3).
- **Each new rule was checked against the regression it guards against.**
  One at a time, each was disabled (`if False and ...`) and the file was
  restored afterwards. The first five were measured before the review
  changes:
  - `original_*` only on corrections: 3 tests fail;
  - `fault ⇒ error`: 1;
  - a dead-letter row with no error: 1;
  - a dead-letter change of at most `+Agent/Error`: 2;
  - a correction change of at most `-Agent/Needs Review`: 2;
  - a successful row carries its category (R3): 4;
  - no model output on a dead-letter or correction row (R2): 7.
- **The real log, through the built `logbook.read_all`, read-only:** 524
  non-blank lines, 524 loaded, `skipped == 0`. Shapes are unchanged from
  finding 1: 510 `model` dry, 12 `model` live, 2 `reply` dry, all `manual`.
  No row has an error, and no row carries any of the six new fields. Counts
  only were printed. Nothing in `data/` was written.

Built 2026-11-25 and left uncommitted for the human.

---

## Step 4 implementation

**Status: AGREED 2026-11-29.** Drafted 2026-11-25, trimmed to Plan style
2026-11-29.
Covers §2 and §3, and what step 3 handed on (Q1, findings 3 and 7). Runs
about 260 lines against an app/ diff of about 200, most of it `agent.py`:
the fault table and two new writers each need a test list. Plan review
2026-11-29: R1-R8 accepted; Q1 and Q2 as recommended.

### What reading the code turned up

1. **§3's order breaks the seam's contract.** With the terminal check after
   `parse_message`, a dead-lettered poison message that is delivered again
   writes a fresh `extract:` row and is counted again, instead of returning
   `None` (Q1).
2. **`classifier.classify` holds three things** (`classifier.py:501-541`):
   `build_user_message` is content; `system_prompt` is configuration, whose
   `KeyError` means a bad `prompt_id` and inside the A10 catch would
   dead-letter every message; the HTTP call is I/O. The catch wraps
   `build_user_message` only.
3. **`run_pass.py` would print a traceback after its summary** on
   `Unavailable`: its loop has `finally` and no `except`
   (`run_pass.py:83-95`). §2 says it "prints its summary and stops".
4. **§3's `reconcile_needs_review` has no `run_kind`**, which `Record`
   requires, and its `history` callable has one possible value,
   `logbook.read_all`.
5. **A correction built from `labels_of` has no sender, subject, received or
   thread.** Its original model row has them.
6. **`labelIds` is read inline three times** (`gmail_client.py:497, 526,
   608`); Q1's check on the raw response would be a fourth.
7. **`append`'s `error ⇒ fault` check breaks only rows this diff changes:**
   the agent's three failure paths, the pinned
   `test_a_failure_without_a_fault_can_still_be_written`
   (`test_logbook.py:522`) and `test_a_failure_before_routing_has_no_source`
   (`:258`, R4). `rehearse_undo.py` writes successes only, and
   the `test_review` and `test_undo` fixtures never append.
8. **The nine `Agent/` labels exist, but no message carries one** after
   Phase 3's undo, so `REFILED_QUERY` finds nothing yet. Its `OR` is
   checked below with a stand-in.
9. **`FakeMessages` cannot hold per-id state** (`tests/fakes.py:40-50`):
   `get` returns one message for every id and `modify` changes nothing, so
   the processed-twice and reconciliation tests need a new fake (R8).
10. **A fetch 400 would block every cycle at the limit** (R3): `labels_of`
    is the same `messages.get` and returns 400 again.

### Read-only check: `REFILED_QUERY`'s syntax

Expected, written before running: Gmail accepts `REFILED_QUERY` and counts
0. The same shape with real mail, `label:"INBOX" (label:"STARRED" OR <the
six category terms>)`, counts the same as `label:"INBOX" label:"STARRED"`.
**Stops the step if** Gmail rejects either query, or those two counts
differ, which would mean a quoted `OR` group does not group.

Result, 2026-11-29, through `gmail_client.count`, counts only: both
accepted; parenthesised `REFILED_QUERY` 0, `label:"Agent/Needs Review"` 0,
grouped 20, plain 20. That showed only that quoting parses inside a group.
Re-run in `undo.SWEEP_QUERY`'s `{}` form after R6: `REFILED_QUERY` 0,
grouped 20, and `{label:"INBOX" label:"STARRED"}` 18,827 = INBOX 18,822 +
STARRED 25 − both 20, so `{}` over quoted labels is `OR`. The step
proceeds.

### `app/gmail_client.py`

- `MISSING_INTERNAL_DATE`, returned by `_internal_date`, so the agent maps
  that fallback to `None` by name (step 3 Q4).
- `response_labels(response) -> tuple[str, ...]` replaces the three inline
  reads (finding 6).
- `parse_message`'s "Until Phase 4 step 4" paragraph goes.

### `app/classifier.py`

- `classify_user_message(user_message: str, *, model, prompt_id, order,
  url, timeout) -> Interpretation`: today's `classify` from the payload on,
  same defaults.
- `classify` returns `classify_user_message(build_user_message(...), ...)`.
  Its callers (`preflight`, `evalrun`, `smoke_classify`) are unchanged.

### `app/logbook.py`

`append` raises `ValueError` when `error` is set and `fault` is not. Not a
validator, so `read_all` still accepts old rows (step 3 Q1). `_consistent`'s
docstring loses its step 4 forecast. Step 3's R3 rule drops its `error is
None` exemption for `correction`, so a correction always carries its
category (R7, T9).

### `app/agent.py` — 4a, the seam

```python
class Unavailable(Exception):
    """Infrastructure failed after its retries; never counts toward dead-lettering (A7)."""
    def __init__(self, message: str, record: Record | None): ...  # R1

MESSAGE_FAULT_STATUSES = frozenset({400, 404})   # §2
```

`classify_and_label`'s signature is unchanged; its docstring states §3's
seam contract, including `Unavailable`.

| # | Step | On failure | `fault` |
|---|---|---|---|
| 1 | `fetch_raw` | `fetch:` row, `source=None` | message if the status is in `MESSAGE_FAULT_STATUSES`, else infrastructure |
| 2 | terminal check on `response_labels(raw)` (Q1) | `None`, no row | — |
| 3 | `parse_message`, inside `except Exception` | `extract:` row, `source=None`, `prior_labels`, traceback in `note` | message |
| 4 | route: reply rule, allowlist, model | — | — |
| 5 | model route: `build_user_message`, inside `except Exception` | `extract:` row, `source="model"`, traceback in `note` | message |
| 6 | `_classify(user_message, cfg, notes)` | `NoCategoryLetter`: `classify:` row | message |
|   |  | `OllamaError` after five tries: `classify:` row | infrastructure |
| 7 | decide, `effective_change`, `modify_labels` | `modify:` row, intended change in `note` | infrastructure |

`Forbidden` and `NotAuthenticated` still propagate uncaught.
`_failed(row, stage, error, fault, notes) -> Record` appends every failure
row and raises `Unavailable(record=row)` after an infrastructure one; the
Q2 paths raise it with `record=None` (R1). From step 3 on,
every row carries `sender`, `subject`, `received` (`None` at
`MISSING_INTERNAL_DATE`) and `thread_id` (`None` for `""`).

**`scripts/run_pass.py`** catches `agent.Unavailable`, tallies and prints
its `record` like any row, prints `stopped, infrastructure unavailable:
<error>` and returns 1; the summary still prints from `finally` (finding 3,
R1).

### `app/categories.py` — 4b

```python
REFILED_QUERY = (f"{label_term(NEEDS_REVIEW)} "
                 f"{{{' '.join(label_term(label_for(c)) for c in Category)}}}")
```

The `{}` form `undo.SWEEP_QUERY` already uses (R6).

### `app/agent.py` — 4b, two more writers

The terminal check and the `REQUIRED_LABELS` check become `_terminal` and
`_names_by_id`, now that each has a second caller.

`dead_letter(svc, message_id, reason, *, ids_by_name, run_id, run_kind,
dry_run) -> Record | None`, as §3:
1. `labels_of`: a status in `MESSAGE_FAULT_STATUSES` propagates as the
   `GmailApiError`, no row, for step 7's `drain` to print (R2, R3);
   `Forbidden` propagates; any other `GmailApiError` → `Unavailable`, no
   row.
2. Terminal → `None`.
3. `effective_change(decide_dead_letter(), ...)`: exactly `+Agent/Error`.
4. Live: one modify. A `GmailApiError` → `Unavailable`, no row (Q2).
5. Row: `source="dead_letter"`, `note=reason`, `prior_labels`,
   `labels_after`.

`reconcile_needs_review(svc, *, ids_by_name, run_id, dry_run) ->
tuple[list[Record], list[str]]`, the rows written and the ambiguous ids:
1. `search_ids(REFILED_QUERY)`. No hits → `([], [])`, log unread.
2. Else `logbook.read_all()` once. A message's original is its newest live
   `model` row that added `Needs Review` (T6).
3. Per hit, `labels_of`:
   - 404, `Needs Review` already gone, or no category label: skip;
   - two or more category labels: ambiguous, no write, no row;
   - exactly one: live, one modify removing only `Needs Review`; then a row
     with `source="correction"`, `run_kind="poll"`, the human's `category`,
     `original_*` and sender, subject, received, thread from the original,
     `action.remove=(NEEDS_REVIEW,)`, `prior_labels`, `labels_after`. With
     no original: `original_*` `None`, `note="no model row found"`.
4. Any other `GmailApiError` → `Unavailable`; rows already written stay.

### Guards to break

- The `extract` catch widened to the whole function → the bug test fails.
- The terminal check moved after `parse_message` → the unparseable-terminal
  test fails.
- `_failed` not raising, or `MESSAGE_FAULT_STATUSES` gaining 429 → the fault
  table fails; `Unavailable` raised without its row → the `record` assertion
  fails (R1).
- `dead_letter` mapping a 400 to `Unavailable` → its 400 test fails (R3).
- The correction exemption restored → the refused-correction test fails
  (R7).
- `append`'s check removed → the refused-failure test fails.
- `classify_user_message` named outside `classifier`/`agent` → the guard
  test fails.
- Reconciliation's modify removing more than `Needs Review`, or the log read
  on no hits → their tests fail.

### Tests

**4a, `test_agent`:**
- **A parametrised fault table**, each case checking stage, `fault`,
  whether `Unavailable` is raised, and the row on disk:
  - fetch 404 and 400 → message; fetch 500, 429, 409 and `status=None` →
    infrastructure (replaces the interim transport test), each
    `Unavailable` carrying the row on disk as `record` (R1);
  - a payload with no `"id"` → `extract`, message, `source=None`,
    `prior_labels` set;
  - `build_user_message` raising → `extract`, `source="model"`;
  - `NoCategoryLetter` → message; `OllamaError` ×5 → infrastructure, with
    the retries note;
  - modify 500 and 400 → infrastructure, with the intended-change note.
- A `Processed` or `Error` message with an unparseable payload → `None`, no
  row (Q1).
- The model receives exactly `build_user_message`'s output. `run()`
  patches `classifier.classify_user_message`, and
  `test_a_model_row_records_its_parameters` loses its `args` and
  `body_chars` assertions, which this test replaces (R5).
- `received` and `thread_id` set; both `None` when the payload lacks them.
- **Processed twice:** the new mailbox fake, whose `modify` updates the
  message. Two calls: one classify, one modify, one row; the second returns
  `None`.
- The halt test and the bug test run unchanged.

**4a, elsewhere:**
- `test_logbook`: the pinned step 3 test becomes
  `test_append_refuses_a_failure_without_a_fault`, asserting the file is
  not created; `test_failure_row_carries_an_error_and_no_labels` and
  `test_a_failure_before_routing_has_no_source` gain `fault=` (R4);
  `test_a_failed_correction_may_lack_a_category` becomes a test that `Record`
  refuses that row (R7).
- `tests/fakes.py`: a per-id mailbox fake, whose `modify` updates the
  message and which can fail on a named id (R8). The 21 existing uses of
  `FakeMessages` stay unchanged.
- `test_classifier`: `classify_user_message` sends its argument verbatim.
- `test_write_guard`: only `classifier.py` and `agent.py` name
  `classify_user_message` (T2).

**4b, `test_agent`:**
- `dead_letter`: live, a `minimal` get and a modify adding only `Error`'s
  id; dry, no modify and no `labels_after`; terminal → `None`; `labels_of`
  404 and 400 → that `GmailApiError`, no modify, no row (R2, R3);
  `labels_of` 500 or the modify failing → `Unavailable` with `record=None`,
  no row; `Forbidden` propagates.
- `reconcile_needs_review`: no hits, log unread; the query sent is
  `REFILED_QUERY`; one re-file, the modify body and the full row; the
  original is the newest live NR row (dry, failed and confident rows
  ignored); no original, the note; ambiguous and changed-since-search,
  skipped; a failure partway, `Unavailable` with earlier rows kept; dry run.

**4b, `test_categories`:** `REFILED_QUERY`'s terms.

### Defaults taken

- **T1** Built and reviewed as 4a then 4b: 4b raises 4a's `Unavailable`,
  and nothing calls 4b before steps 7-8.
- **T2** The classifier splits as `classify_user_message(str)`, with a guard
  test keeping `build_user_message` the only way to build model input;
  rejected: building the prompt twice, a `Prompt` type.
- **T3** `reconcile_needs_review` takes no `history` and no `run_kind`
  (finding 4): its rows are `poll` (A6).
- **T4** `agent.py` keeps no `print`: reconciliation returns ambiguous ids,
  and a 404 or 400 in `dead_letter` propagates; §3's "printed" (E13) is
  `drain`'s, in step 7 (R2).
- **T5** A correction copies sender, subject, received and thread from its
  original (finding 5).
- **T6** §3's "newest applied model row" is read as the newest live `model`
  row that added `Needs Review`: a dry or confident row is not what the
  human overrode.
- **T7** `run_pass.py` catches `Unavailable` (finding 3), a file the Build
  order does not list.
- **T8** A dry reconciliation writes its row and makes no modify, like every
  writer.
- **T9** A correction always carries its category, failed or not: Q2 means
  nothing writes a failed one (R7).

### Not in this step

- **Step 7:** `drain`, the counts, the breaker, `RunTally` reading
  dead-letter rows, the guard map. `drain` must dead-letter at `>=` the
  limit, so a dead-letter that raised `Unavailable` retries on the next
  failure (Q2); it tallies `Unavailable.record` (R1) and catches and prints
  `dead_letter`'s 404 and 400 (R2, R3). A message that 400s keeps one
  counted failure row a cycle but no longer ends the cycle.
- **Step 8:** `poll` catching reconciliation's `Unavailable`; a dry-run
  poller, which applies no `Processed` and so re-rows the same 50 messages
  and re-files every cycle.
- **Step 6:** undo skipping corrections. No live reconciliation runs
  before step 8.

### Files touched

- **4a:** `app/agent.py`, `app/classifier.py`, `app/gmail_client.py`,
  `app/logbook.py`, `scripts/run_pass.py`; `tests/fakes.py` (R8),
  `tests/test_agent.py`, `tests/test_classifier.py`,
  `tests/test_logbook.py`, `tests/test_write_guard.py`. `run_pass.py` has
  no test file, so its change is checked by hand.
- **4b:** `app/agent.py`, `app/categories.py`; `tests/test_agent.py`,
  `tests/test_categories.py`.
- This plan. Nothing in `data/`.

### Design questions

- **Q1 — The terminal check runs before `parse_message`, on the raw
  labels.** Departs from §3's agreed order, and changes what the log holds
  for a redelivered dead-lettered message. **Agreed 2026-11-29: yes**
  (finding 1).
  Terminal messages are then never parsed, and the seam's `None` holds even
  for one that cannot be. Rejected: §3's order, which writes a fresh
  `extract:` row and re-counts every redelivered poison message.
  **Would change if:** the check needed anything `parse_message` derives;
  today it reads only `labelIds`.
- **Q2 — A failed dead-letter or reconciliation writes no row** (step 3
  finding 7). **Agreed 2026-11-29: no row.** The Gmail error raises `Unavailable`,
  and both retry on their own: the message stays at the limit, the re-file
  stays in the query. A modify that landed but lost its response leaves
  `Agent/Error` with no row, which undo's sweep reports as an orphan, or an
  unrecorded correction, which A6 says can be rebuilt. Rejected: a failure
  row with `source="dead_letter"` (E9 counts after the newest `dead_letter`
  row, so a failed one would reset the count with `Agent/Error` never
  applied, and "a dead_letter row carries no error" would have to go);
  `source=None` with a `dead_letter:` prefix (telling which write failed
  means parsing `error`, which A7 avoids). Nothing then writes a failed
  correction, so step 3's allowance for one goes (R7, T9).
  **Would change if:** a report or count had to see failed dead-letters;
  step 7's tally reads only return values.

### Decisions taken (plan review, 2026-11-29)

| # | Reviewer | Finding | Outcome | Change |
|---|---|---|---|---|
| R1 | plan-reviewer | `Unavailable` carries no row, so the run's ending failure misses the tally | accepted | `Unavailable.record`, `None` on the Q2 paths; `run_pass.py` tallies it |
| R2 | plan-reviewer | `dead_letter` returns `None` for both gone and terminal | accepted, other fix | The 404 propagates; `drain` prints it in step 7; T4 amended |
| R3 | plan-reviewer | A fetch 400 at the limit raises `Unavailable` every cycle | accepted | Every `MESSAGE_FAULT_STATUSES` status propagates like the 404 |
| R4 | plan-reviewer | `test_a_failure_before_routing_has_no_source` breaks under `append`'s check | accepted | Gains `fault=`; finding 7 extended |
| R5 | plan-reviewer | `run()` patches `classify`; one test asserts the old arguments | accepted | `run()` patches `classify_user_message`; assertions moved |
| R6 | plan-reviewer | `REFILED_QUERY` invents `( OR )` where `{}` is proven | accepted | `{}` form; check re-run, `OR` shown by counts |
| R7 | plan-reviewer | A test and an allowance for a correction shape nothing writes | accepted | R3 exemption dropped for corrections; test inverted (T9) |
| R8 | plan-reviewer | `FakeMessages` cannot express per-id state | accepted | Mailbox fake in `tests/fakes.py`, listed under 4a |


### Changed during build, 2026-11-29

- Built 4a and 4b in one diff, reviewed together (T1 said two passes): nothing calls 4b, and splitting the review would have meant two snapshots of one file.
- `_modify`: a third helper, not in the plan. Its final shape came from review (C5, H1).
- `row` starts with `source=None`, so the fetch and first `extract` failures need no override.
- Reconciliation's `search_ids` failing → `Unavailable`; `Forbidden` propagates from both new writers (§2).
- Both A10 catches carry `# noqa: BLE001 - A10`, as `message_body.py` does.
- R7's refused failed correction is a case (`failed-correction`) of `test_a_successful_row_without_a_category_is_refused`, not its own test.
- `test_a_modify_failure_is_a_failure_row_noting_the_intended_change` became `test_a_modify_failure_notes_the_intended_change`; the fault table took its row assertions.
- app/ diff is 365 lines against the estimated ~200: `agent.py` alone is 285, mostly the two writers' docstrings and error mapping.

### Decisions taken (code review, 2026-11-29)

| # | Reviewer | Finding | Outcome | Change |
|---|---|---|---|---|
| C1 | code-reviewer | One re-file that 400s on `labels_of` raises `Unavailable` every cycle, stalling the poller | accepted, other fix | Reconciliation skips every `MESSAGE_FAULT_STATUSES` status per message, like the 404; return contract unchanged |
| C2 | code-reviewer | `dead_letter` and `reconcile_needs_review` are on no guard list | deferred to step 7 | §9's guard map lists both under `app/runner.py` |
| C3 | code-reviewer | `r.error is None` in `originals` cannot fire; the test's failed row tests nothing | accepted | Condition and fixture row dropped |
| C4 | quality-reviewer | id→name comprehension written three times | accepted | `_prior_names` |
| C5 | quality-reviewer | `_modify` repeats `classify_and_label`'s inline modify | accepted, option (a) | `_modify` is dry run + names→ids + the call, no error handling; all three writers call it and map errors themselves. Chosen (b) first, reversed once H1 made the split pointless |
| C6 | quality-reviewer | Same as C3 | accepted | Covered by C3 |
| C7 | quality-reviewer | Comments over one line restating their plan ids | accepted, narrowed | CLAUDE.md and the quality-reviewer brief now prefer one or two lines; only the three-line `REFILED_QUERY` comment was cut. The `test_undo` item was withdrawn (step 3's diff) |
| C8 | quality-reviewer | A fetch-failure test's docstring describes assertions it no longer makes | accepted | Renamed `test_a_fetch_failure_neither_classifies_nor_modifies` |
| C9 | quality-reviewer | The `REFILED_QUERY` test rebuilds the query the way the code does | accepted | Asserts the literal string |
| C10 | quality-reviewer | Two-line test docstrings | accepted, narrowed | Cut to one line; "every test needs a docstring" half withdrawn |
| C11 | quality-reviewer | `classify_user_message` docstring restates A10 | accepted | One line |
| C12 | quality-reviewer | Bare `(Q3)` reads as step 4's | accepted | `Phase 3 step 7 Q3` |
| H1 | human | The dry-run check is repeated at every write call site | accepted | Moved into `_modify`, so no writer can modify without passing `dry_run` |
| H2 | human | Fault classification is spread across six `except` ladders | deferred to step 7 | `fault_of` plus a context manager, added to step 7 in the Build order |
| H3 | human | The writers mix ids and names for a message's current labels | accepted | Each writer reads `prior` and `prior_names` once; `_terminal` takes names; `prior_labels` joins the row straight after the terminal check |
| H4 | human | Extract `_from_original` from the reconcile loop | rejected | Adds lines and no logic |

T1 (build and review 4a, then 4b) was not followed: both were built and reviewed as one diff, and the human proceeded on it.

### Recorded when done

- **Tests:** 840 pass, up from 798; ruff clean.
- **Real-data check**, through the built `REFILED_QUERY`, counts only:
  `REFILED_QUERY` 0, grouped 20, plain 20, as expected.
- **Guard breaks**, each restored with a clean `cmp`:
  - `extract` catch widened over the model call: 1 fails;
  - terminal check after `parse_message`: 2;
  - `_failed` not raising: 9; `MESSAGE_FAULT_STATUSES` with 429: 1;
    `Unavailable` without its row: 9;
  - `dead_letter` mapping a 400 to `Unavailable`: 1;
  - correction exemption restored: 1; `append`'s check removed: 1;
  - `classify_user_message` named in `evalrun.py`: 1;
  - reconciliation removing INBOX too: 1; reading the log on no hits: 1.
- **After review:** reconciliation back to `== 404`: 1 (C1); `_modify`'s
  dry-run check removed: 10 (H1); `_terminal` always False: 7, terminal
  check after parse: 2, `prior_labels` set after parse: 1 (H3).

## Step 5 implementation

**Status: AGREED 2026-11-29.** Rewritten after plan review to drop the
holder text (H1); R1-R4 applied.
Covers §5 and the lock test. App/ diff about 20 lines (`runlock.py`, one
line of `config.py`); the three scripts add about 20 more.

### What reading the code turned up

1. **Reused:** `config.DATA_DIR`, beside `LOG_PATH` (`config.py:15-20`);
   `conftest.isolate_data_dir`, which gains one patch; the write guard's
   `refers_to` and its two writer lists (`test_write_guard.py:60-75`).
   `backfill.py` and `poll.py` will join neither list: §9 lists them only
   under `runner.drain` and `runner.poll`, so step 7's map must feed the
   lock test (R1).
2. **The writer scripts on a list are three:** `run_pass.py`,
   `undo_run.py`, `rehearse_undo.py`. `setup_labels.py` touches no message.
3. **`rehearse_undo.py --apply` needs the lock too:** its fixtures are
   received mail without `Agent/Processed`, so a live poller would classify
   them (`rehearse_undo.py:118-128`).
4. **§5's "dry runs are only a slowdown" holds for the shared log:** a
   50,000-char `logbook.append` row traced as one `O_APPEND` `write`.
5. **The file is never unlinked.** Deleting a lock file races: a waiter that
   opened the old inode would hold a lock nobody else can see.

### Read-only check: the filesystem under `data/`

Expected, written before running: `config.DATA_DIR` is on a local
filesystem (`stat -f` type ext2/ext3, btrfs, xfs or tmpfs), and
`config.DATA_DIR / "agent.lock"` does not exist. **Stops the step if** the
type is a network or FUSE filesystem (nfs, cifs, fuseblk), where `flock`
may be emulated or not seen across hosts, or the name is already taken.

Result, 2026-11-29, through `config.DATA_DIR`: type `ext2/ext3` (ext4
reports so), `agent.lock` absent. The step proceeds.

### `app/runlock.py`

```python
class Busy(Exception): ...

@contextmanager
def exclusive() -> Iterator[None]
```

`config.LOCK_PATH = DATA_DIR / "agent.lock"`, read at call time. Opens it
with `open("a")`, which creates without truncating; takes
`flock(LOCK_EX | LOCK_NB)`; on `BlockingIOError` closes and raises
`Busy("another live writer holds <path>; fuser <path> shows its pid")`;
else yields, and on exit unlocks and closes. The file stays empty and is
never removed (finding 5). No holder text, so §5's `holder` parameter and
E11's ordering go (H1).

### The three scripts

Each takes the lock straight after `require_scopes`, as §6 orders it, and
only when it writes:

| Script | Taken when |
|---|---|
| `run_pass.py` | `--live` |
| `undo_run.py` | `--apply`, before the log is read, so the plan is made under the lock |
| `rehearse_undo.py` | `--apply` |

The body after that point moves into `_run(args, ...) -> int`, which takes
what `main` resolved before the lock: `days_left` in `run_pass.py`,
`window` and `log_path` in `undo_run.py`, nothing more in
`rehearse_undo.py` (R4). `main` does `with (runlock.exclusive() if live
else nullcontext()): return _run(...)`, catching `Busy` to print it and
return 1.

### Guards to break

- `LOCK_NB` dropped → the busy test hangs; run under `timeout`.
- Release skipped on an exception → the reacquire-after-raise test fails.
- The `with` removed from any listed script → the lock guard test fails.
- **Limit (R2):** the guard test proves a mention, not the condition. At
  build time the condition is inverted by hand in each of the three
  scripts and a second live run shown to start, recorded under Recorded
  when done.

### Tests

- **`tests/test_runlock.py`**, in-process (a second open is a second open
  file description, so `flock` conflicts within one process): held → a
  second `exclusive` raises `Busy`; released on normal exit and after an
  exception, so a third succeeds.
- **`test_write_guard`:** every `scripts/` path allowed to call a writer
  entry point refers to `exclusive` (R1). Today that is
  `MODIFY_LABELS_CALLERS ∪ CLASSIFY_AND_LABEL_CALLERS`. `exclusive` alone,
  since `refers_to` matches an imported alias but not `ImportFrom.module`
  (R2).
- `conftest`: patch `config.LOCK_PATH`.

### Defaults taken

- **L1** Lock only around writes (`--live`, `--apply`), as §5; plan-only
  undo and dry runs stay free.
- **L2** `_run(...)` plus a conditional `with`, not re-indenting each
  `main`; rejected `ExitStack`, which adds a name and no clarity.
- **L3** `Busy` is printed and exits 1 by each script, not left as a
  traceback: it is an expected refusal, like `undo_run.py`'s.
- **L4** No test that the kernel releases on death: it tests Linux, not
  this code.
- **L5** `open("a")` rather than `os.open`: with no text to protect, E11's
  flags no longer matter.

### Not in this step

- **Step 7/8:** `backfill.py --live` and `poll.py --live` take the lock.
  Step 7's §9 map replaces the union above with all its values filtered to
  `scripts/`, plus a guard break: `with` removed from `backfill.py` → the
  lock test fails (R1). `DESIGN.md` → Concurrency
  amended in step 7.

### Files touched

`app/runlock.py` (new), `app/config.py`, `scripts/run_pass.py`,
`scripts/undo_run.py`, `scripts/rehearse_undo.py`; `tests/test_runlock.py`
(new), `tests/test_write_guard.py`, `tests/conftest.py`. This plan. Nothing
in `data/`.

### Design questions

None open. H1 below departs from §5 and E11.

### Decisions taken (plan review, 2026-11-29)

| # | Reviewer | Finding | Outcome | Change |
|---|---|---|---|---|
| H1 | human | The holder text is cost with no protection; Azure replaces the lock anyway | accepted | No text in the file, no `holder` parameter; `Busy` points at `fuser`. Supersedes §5's holder write and E11 |
| R1 | plan-reviewer | The lock test reads two lists `backfill.py` and `poll.py` never join | accepted | Test defined over every script allowed to call a writer; step 7's map feeds it, with its own guard break |
| R2 | plan-reviewer | The guard test proves a mention, not the condition; `runlock` half fails on `from app.runlock import` | accepted | Checks `exclusive` only; limit stated; condition hand-broken at build |
| R3 | plan-reviewer | Finding 6 is false: a forked child keeps the lock | accepted | Finding dropped |
| R4 | plan-reviewer | `_run(args)` cannot carry `window`, `log_path`, `days_left` | accepted | `_run(args, ...)` takes what `main` resolved before the lock |
| R5 | plan-reviewer | Holder text left on release names a dead process | rejected | Moot after H1: there is no text |
| R6 | plan-reviewer | The size line understates the section | rejected | Rewrite after H1 re-sized it; nothing further |

### Changed during build, 2026-11-29

- R2's hand-break stubbed `_run`, `require_scopes` and `auth.status` and called `main()` under a held lock, instead of starting a second live run: nothing could reach Gmail.
- `run_pass.py` was overwritten by a wrong restore during a hand-break and rebuilt from the inverted copy; its diff against HEAD was checked to be exactly the step's change.
- After done: `exclusive` annotated `-> Generator[None]`, not `Iterator[None]`; typeshed deprecates the `Iterator` overload of `contextmanager` (Pylance).

### Decisions taken (code review, 2026-11-29)

| # | Reviewer | Finding | Outcome | Change |
|---|---|---|---|---|
| C1 | code-reviewer | The explicit `LOCK_UN` cannot be broken: closing the handle releases the lock | accepted, option (a) | `try/finally` and `LOCK_UN` dropped; the guard row becomes "handle not closed → the reacquire test fails" |
| C2 | code-reviewer | R2's hand-break not recorded | accepted | It had run at build; re-run after C5 and recorded below, with a Changed during build line for the stubbed `_run` |
| C3 | quality-reviewer | The `runlock` comment restates finding 5 | rejected | Kept as is |
| C4 | quality-reviewer | Three blank lines before the lock guard test | accepted | One removed |
| C5 | quality-reviewer | The conditional lock written three times | accepted | `runlock.held_if(take)`; the scripts drop `nullcontext`; the guard test checks `held_if`. Supersedes L2's per-script conditional |
| C6 | guard | "Release skipped on an exception" breaks nothing | accepted | Covered by C1 |

### Recorded when done

- **Tests:** 846 pass, up from 840; ruff clean.
- **Real-data check**, through `config.DATA_DIR`: `ext2/ext3`, `agent.lock`
  absent, as expected.
- **Guard breaks**, each restored with a clean `cmp`:
  - `LOCK_NB` dropped: the suite hangs, killed by `timeout`;
  - handle not closed (C1): 2 fail; `held_if` inverted: 2;
  - `held_if` replaced by a no-op in `run_pass.py`, `undo_run.py`,
    `rehearse_undo.py`: 1 each.
- **R2 hand-break**, `_run` and auth stubbed, lock held: as built, each of
  the three scripts refuses and exits 1; with its flag negated in
  `held_if(...)`, each starts and exits 0 and the suite still passes 846.
  The limit R2 names stands.

## Step 6 implementation

**Status: AGREED 2026-11-30.**
Covers §10. The app/ diff is about 40 lines (`undo.py`, and a constant
moved from `agent.py` to `gmail_client.py`), but most of the
step is `scripts/undo_run.py` (about 100 lines, its loop restructured under
Q1) and its first tests. This section is sized to those, and to three
questions that touch writes or the gate.

### What reading the code turned up

1. **Reused:** `gmail_client.labels_of` and `throttle`, `undo.applied`,
   `_format_moment`, `undo_command`, `MESSAGE_FAULT_STATUSES` (moved, R10),
   `FakeMailbox`, and `test_labelloop.py:278-284`'s way of loading a script,
   with the module put in `sys.modules` first: `rehearse_undo.py` has a
   dataclass and fails to load without it (R1).
2. **`applied` is the one place to exclude corrections, not `select`
   (§10).** `orphans` uses it too (`undo.py:262`). Excluding them only in
   `select` lets a correction "explain" a message whose original row was
   never logged (the "no model row found" case). Undo would neither select
   that message nor report it as an orphan.
3. **The apply loop is unpaced under §10**, which paces reads only.
   `modify_labels` goes through the same API, and nothing measured says the
   limit excludes it. Every per-message call is paced instead.
4. **The per-message `except Exception` (`undo_run.py:128, 172, 198`) also
   catches `Forbidden`, a 5xx and a dropped connection.** Each has already
   been through `_execute`'s seven tries. Its `RefreshError` clauses are
   dead: `_execute` has converted that error since step 2.
5. **`labels_of` has no subject,** so the plan prints `rows[0].subject`
   from the log. It is blank for a `dead_letter` row (step 4 T5).
6. **`rehearse_undo.py --apply` has been broken since step 3.** M3's row is
   `source="model"` with no category, which `logbook` refuses (step 3 R3). That
   happens after M3's modify, so M3 is left labelled with no row and M4-M5
   are never reached. Confirmed by building that row. `"dead_letter"`
   builds cleanly.
7. **Labels go stale during a paced undo.** Today it reads every message,
   then writes every change, then verifies. At the pace measured below,
   those are hours apart (Q1).

### Read-only check: the logs, and the pace past the 175th read

Expected, written before running (counts only, through app code):

- **The real log:** 0 unreadable rows; `undo.select` raises nothing over
  a 24 h window starting at each applied row; no `correction` or
  `dead_letter` rows; every applied row has a non-empty `subject`.
- **The rehearsal log:** at least one unreadable row (finding 6).
- **`labels_of`:** 300 reads of queue messages at `throttle(0.5)`, well past
  the 150th-175th call where unpaced sweeps died, finish with
  `gmail_client.retry_count` unchanged and no error. The mean time a read
  gives the real length of a pass over a night.

**Stops the step if** the real log has an unreadable row or a row `select`
refuses, or if any of the 300 reads is retried or fails: the 0.5 s pace
would then not hold for `labels_of`, and E2 rests on it.

Result, 2026-11-30: as expected; the step proceeds.
- **Real log:** 524 rows, 0 unreadable, 12 applied, none without a subject,
  no window refused; sources are model and reply only.
- **Rehearsal log:** 4 readable, **1 unreadable**. `undo_run.py --apply`
  refuses a log with an unreadable row, so a new rehearsal needs a fresh
  file (Q2).
- **`labels_of`:** 300 reads, 0 retries. The call itself averages 0.365 s
  (slowest 0.569 s), so each paced read takes **0.865 s**. A pass over
  12,000 messages is **about 173 minutes, not §10's 100**. With `--apply
  --verify`, at three paced calls a message, that is about 8.7 h if a
  modify takes as long as a read (not measured).

### `app/undo.py`

- **`applied(record)`** also requires `source != "correction"`. `select`,
  `orphans` and the windows all follow it (finding 2). `UnexpectedRow` stays
  for any other row that removes an `Agent/` label. The docstrings that
  predict reconciliation, and `MAX_WINDOW`'s comment, are brought up to date.
- **`windows_for_run(records, run_id) -> list[tuple[str, str]]`** replaces
  `window_for_run`, with the same rounding and the same `ValueError`. The
  span is cut into consecutive half-open pieces of at most `MAX_WINDOW`, so
  each applied row is in exactly one piece. Pieces are returned, and
  printed, newest first, the order to undo them in (R8): oldest first can
  give a false mismatch when a message has rows in two pieces.
- **Trash and spam are the reader's choice (R5).** `plan_message` never
  restores `INBOX` to a message whose labels now include `TRASH` or `SPAM`,
  but still takes its `Agent/` labels off. `verify` matches: if either label
  was there before undo, `INBOX` must stay as it was then.
- `UndoReport` does not change (R6).

### `app/gmail_client.py` and `app/agent.py`

`MESSAGE_FAULT_STATUSES` moves next to `GmailApiError`, and `agent.py`'s
three references follow it. Behaviour does not change. Undo can then use it
without importing the classification code through `agent` (R10). Step 7's
`fault_of` uses it from there.

### `scripts/undo_run.py`

Steps 1-6 keep their order: window, scope, lock, labels, log, select, sweep.
The orphans are printed straight after the sweep, before the first write.
Then one loop, one message at a time (Q1):

| Per message | When | On a Gmail error |
|---|---|---|
| `labels_of`, plan, print `n/total` | always | `MESSAGE_FAULT_STATUSES` (400, 404): a failure, go on to the next message; anything else halts |
| one `modify_labels`, then its report line | `--apply`, with a change to make | halts |
| `labels_of`, `undo.verify`, report line | `--verify`, unless held | halts |

- `PACE_SECONDS = 0.5`; one `throttle` wait before each of the three calls.
- **A failed planning read (R6)** is printed and counted, makes the exit
  code 1, and under `--apply` writes a `failed` line. A 404 is mail that was
  permanently deleted, or a sign of something systematic such as the wrong
  log, so it never passes unnoticed. Ordinary deletion moves mail to Trash,
  which R5 covers. The script's exit-code docstring says the same.
- **A mismatch (R9)** is printed as it happens and makes the exit code 1,
  but the loop carries on. Stopping could block undo for good: a message
  whose earlier `Agent/` label the reader removed mismatches on every rerun.
- **The undo report (R7).** Any final `GmailError` from a modify, including
  `NotAuthenticated`, writes a `failed` line before it is re-raised. The line
  carries the planned change, and its detail says the result may be unknown,
  since Gmail may have applied it before the response was lost. Under
  `--apply`, held and already-reverted messages keep their lines.
- **Halting** lets the error propagate (CLAUDE.md, no swallowed errors).
  To recover, run the same command again (R4). Planning uses current
  labels, so finished messages need no second change, with one exception:
  mail undo put back in the inbox, and the reader has archived since, is put
  back again. Today's code does the same. Each finished message that is not
  held costs two paced reads with `--verify`, or one without: about 4.8 h or
  2.4 h for 10,000.
- `--window-for` prints one command per piece, newest first, and says to
  run them in that order (R8).

`scripts/run_pass.py::_summarise` prints them the same way, until step 7
moves it into `runprint`. In `scripts/rehearse_undo.py`, M3's row
becomes `source="dead_letter"`, chosen by `fixture.distribution is None`.

### Guards to break

- `TRASH` or `SPAM` dropped from either check, in `plan_message` or in
  `verify` → that label's test fails (R5).
- The `failed` line dropped before the re-raise, or after a failed read →
  its report test fails (R6, R7).
- Pieces returned oldest first → the order test fails (R8).
- `source != "correction"` dropped from `applied` → the correction tests
  fail, the orphan one included.
- Piece length raised above `MAX_WINDOW` → the `parse_window` test fails;
  only the interior `--until` made one second early → the "exactly one
  piece" test fails (R3).
- Either read, planning or verify, swapped back to `fetch` → the
  `format="minimal"` test fails (R3).
- Any one of the three waits dropped → the waits no longer match the calls.
- The loop split back into three passes → the read-order test fails;
  verify run before its modify → the clean-verify assertion fails (R2).
- The read's halt widened to skip a 503, or the modify's to skip a 400 →
  its halt test fails.
- A failed read left out of the exit code → the 400/404 test fails (R6).
- The loop stopped at a mismatch, or the mismatch left out of the exit
  code → the mismatch test fails (R9).
- M3's source put back to `"model"` → the rehearsal-row test fails.

### Tests

- **`tests/test_undo.py`**, §10's five and five more:
  - a window with the original row and the correction: the human's category
    and `Processed` come off, and `INBOX` is left as it is;
  - gate step 6's shape: model row, correction, then undo; `verify` passes;
  - a correction alone selects nothing;
  - a `dead_letter` row: only `Agent/Error` comes off, `INBOX` is untouched;
  - a run longer than 24 h: `parse_window` accepts every piece, and each
    applied row is in exactly one, including one on a boundary and one half
    a second before it (R3);
  - a correction does not explain an orphan;
  - a run whose only change is a correction has no window;
  - a span of exactly 24 h is one piece;
  - an archived message now in `TRASH`, and one in `SPAM`: the `Agent/`
    labels come off, `INBOX` is not added, and `verify` passes but reports
    an added `INBOX` (R5);
  - pieces come back newest first (R8).

  The existing `window_for_run` tests move to the new function.
- **`tests/test_undo_run.py`** (new) drives `_run` over a `FakeMailbox`.
  One loader serves both scripts. It calls `monkeypatch.setitem(sys.modules,
  ...)` before `exec_module` (R1), and runs after `conftest` redirects
  `DATA_DIR`, because `REPORT_DIR` and `REHEARSAL_LOG` are set at import. It
  covers:
  - plan-only: no modify, one wait per read;
  - `--apply --verify` over two messages: the reads go m1, m1, m2, m2 and
    both verify clean, which needs each modify to come first (R2). Every get
    uses `format="minimal"` (R3), `throttle` is given 0.5, and there are as
    many waits as calls. A wait in the wrong place is not caught;
  - a 503 on a read halts with later messages unread; a 400 on a modify
    halts with later messages unmodified, using `FakeMessages`' existing
    `modify_request`;
  - a 400 and a 404 on the planning read each go on to the next message and
    exit 1 (R6);
  - a mismatch on m1 does not stop m2, and the run exits 1 (R9);
  - the report: a `failed` line with the planned change when a modify
    halts, and one for a failed planning read (R6, R7).

  `tests/fakes.py` does not change (R2). Errors on the verify read have no
  test of their own: they have no special case (R3).
- **The rehearsal row:** row-building moves out of `_run` into a function
  the test calls for all six fixtures, M7 included (finding 6,
  R5). A test that only checks for the word `"dead_letter"` would pass on a row that cannot be built.

### The rehearsal (Q2, R5)

Run by the human before this step is done, and before batch 1: Phase 3
step 6's procedure A-I, with these changes.

- **Before A:** rename `data/rehearsal/classifications.jsonl`, so the script
  starts a fresh log.
- **M7 is new,** and starts in the inbox. Its fixture is M1's: Receipts at
  0.95, `+Processed +Receipts -INBOX`. `ALL_TAGS` covers M1-M7, and the
  script labels M1-M5 and M7. M6 is still the planted orphan.
- **In D,** also move M7 to Trash.
- **Expected for M7, written before the rehearsal:** the plan removes
  `Processed` and `Receipts` and does not add `INBOX`. After F it has no
  `Agent/` label, is still in Trash without `INBOX`, and verifies. In G it
  is already reverted, like M1-M5. **Any other result stops the step.**
- `SPAM` is covered by unit tests only.

### Defaults taken

- **U1** Corrections are excluded in `applied`, not only in `select`
  (finding 2).
- **U2** Every per-message call is paced, not only reads (finding 3). The
  sweep stays unpaced: one `messages.list` covers 500 ids.
- **U3** An error that is not about one message halts undo. Rejected:
  carrying on through it, at up to a minute of backoff a message, and a
  breaker, which is more state for a tool run by hand.
- **U4** A 400 halts a modify but not a read. On a modify it is about the
  request, such as a stale label id, so every later one would fail (§2).
- **U5** The wait stays a fixed 0.5 s on top of the call. Rejected:
  subtracting the call's own time, which runs faster than anything measured.
- **U6** Consecutive pieces, as §10 says, even if one holds no rows:
  undoing an empty piece does nothing. Listed newest first (R8).

### Not in this step

- **Step 7:** `runprint` takes over the summary and its undo commands.
- **Gate:** the plan-only undo over night 1. Allow about 3 h for 12,000
  messages.
- A resume command, a progress file, or using undo reports to see what
  was already restored (R4). Revisit if halts turn out to be common.

### Files touched

`app/undo.py`, `app/gmail_client.py`, `app/agent.py`,
`scripts/undo_run.py`, `scripts/run_pass.py`,
`scripts/rehearse_undo.py`; `tests/test_undo.py`, `tests/test_undo_run.py`
(new). `docs/BACKLOG.md` (the measured pace; `undo_run.py` no longer imports
`google.auth`), `DESIGN.md` (the undo section, if it describes the passes).
This plan: §10's read time; the gate's stop rule and
step 4 (undo a run's pieces newest first, R8); §10 and gate step 4, where
the only read failures allowed are 404s the human confirms as mail they
permanently deleted, with the number recorded (R6); gate step 6
(Q3). Nothing in `data/`, apart from the human's file move in Q2.

### Design questions

**Q1 — One message at a time, or three passes?** **Answered 2026-11-30:
one message at a time.** *Recommended:* read, plan,
modify and verify each message before starting the next.
- With three passes of about 3 h each, `--apply` acts on labels read hours
  earlier. A re-file made in between keeps its category label.
- `verify` would compare against labels that old too. Reading one email in
  between removes `UNREAD`, which is reported as "labels undo does not own
  changed". Enough of those would hide a real mismatch.
- *Cost:* `--apply` no longer prints the whole plan before its first write.
  A run without `--apply` still does.
- *Rejected:* three passes as now; a second read just before each modify,
  which adds about 3 h and leaves `verify` comparing across passes.
- **Would change if:** undo only ever ran on batches of minutes, not nights.

**Q2 — Rehearse again before this step is done?** **Answered 2026-11-30:
yes** (see The rehearsal). *Recommended:* yes, by the
human: Phase 3 step 6's procedure A-I on seven new tagged emails, after first
moving `data/rehearsal/classifications.jsonl` to a dated name. This step
changes how undo writes. Phase 3 Q9 kept the script for this, and the hard
rule wants undo shown to work on real messages. It has to be before batch 1:
the sweep covers the whole mailbox, so against the rehearsal log every
message the gate labels would be listed as an orphan.
- *Rejected:* tests alone, since the fakes do not show what Gmail does;
  using gate batch 1 as the rehearsal, which is real mail.
- **Would change if:** Q1 is rejected and the write loop gains only waits.

**Q3 — Correct gate step 6's undo check?** **Answered 2026-11-30: yes,
both windows.** It expects a plan-only undo over
"the cycle's window" to plan a full revert. If that window holds only the
correction, §10 says undo does nothing, so the check would fail on correct
code. *Recommended:* re-file a message classified less than 24 h earlier, then
check a window covering both its model row and its correction (full revert),
and one covering only the correction (no change). This is a gate guard, so
it is settled now, before any batch runs.
- *Rejected:* making undo act on a correction alone, which reverses E3.
- **Would change if:** E3 is reopened.

### Decisions taken (plan review, 2026-11-30)

| # | Reviewer | Finding | Outcome | Change |
|---|---|---|---|---|
| R1 | plan-reviewer | The script loader cannot load `rehearse_undo.py` | accepted | One loader for both scripts, which registers the module first |
| R2 | plan-reviewer | `FakeMailbox` cannot express the order or modify-failure tests | rejected | Existing fakes are enough: read order plus a clean verify, and `FakeMessages` for a failed modify. Tried in three loop orders |
| R3 | plan-reviewer | Four breaks that no listed test catches | accepted in part | Kept: `format="minimal"` on every get, and a row just before a boundary. Dropped: tests for a 404 on modify and for verify-read errors, as neither is special after R6 |
| R4 | plan-reviewer | A rerun can un-archive mail, and costs more than stated | accepted in part | Both claims corrected; no resume command. Option (b) withdrawn: it can leave mail archived |
| R5 | plan-reviewer | A trashed message still gets `INBOX` back | accepted | Never for `TRASH` or `SPAM`; `verify` matches; M7 in the rehearsal |
| R6 | plan-reviewer | A 404 can hide an unverified write, and changes a gate guard | accepted in part | Only a 400 or 404 on the planning read goes on, and it exits 1; anything else halts. Gate step 4 allows only confirmed 404s |
| R7 | plan-reviewer | The undo report is not specified, above all when a modify halts | accepted, amended by R6 | `failed` line, then re-raise; held and already-reverted lines kept; the `gone` outcome dropped |
| R8 | plan-reviewer | Undoing pieces oldest first can give a false mismatch | accepted | Newest first wherever pieces are returned, printed or run |
| R9 | plan-reviewer | Nothing says whether to go on after a mismatch | accepted | Go on, exit 1, one test. Stopping could block every rerun |
| R10 | plan-reviewer | `agent.MESSAGE_FAULT_STATUSES` does not fit, and makes undo depend on `agent` | accepted in part | Moved to `gmail_client`, with no import of `agent`; after R6 undo treats both statuses alike |

### Changed during build, 2026-11-30

- A plan-only run also prints its counts (already reverted, held, failed) and
  `Clean.` / `Not clean`, so gate step 4's number of failed reads is printed.
- The halted-modify test also runs with `NotAuthenticated`, which R7 names.
- `tests/undo_rows.py` is new: the rows both undo test modules use (C3).
- The dead-letter test is merged into the M3 plan test (C8).
- Pacing is checked by the sleeps of the real `throttle`, not a stand-in (C4).

### Decisions taken (code review, 2026-11-30)

| # | Reviewer | Finding | Outcome | Change |
|---|---|---|---|---|
| C1 | code-reviewer | Held, orphan, already-reverted and unreadable-log behaviour is untested | accepted, other fix | Four tests; already-reverted starts from a reverted mailbox |
| C2 | code-reviewer | Neither printer is tested to print every piece | accepted, other fix | A `_print_window` test; the `run_pass.py` copy is deferred to step 7's `runprint` |
| C3 | quality-reviewer | Rows and ids copied from `test_undo.py` | accepted (b) | `tests/undo_rows.py`; (a) loads `test_undo.py` twice |
| C4 | quality-reviewer | `Pace` rebuilds an existing way of recording sleeps | accepted | A `slept` fixture through the real `throttle` |
| C5 | quality-reviewer | `verify` has a second reason for the reader's choice | accepted | Merged into `readers_choice`; the text no longer names Trash or Spam |
| C6 | quality-reviewer | Three helper parameters are never passed | accepted | Removed |
| C7 | quality-reviewer | Two correction tests overlap | accepted (b) | Both kept; the second docstring says what breaks |
| C8 | quality-reviewer | The dead-letter test repeats M3 | accepted, merged by the human | M3 selects a `dead_letter` row; the separate test is deleted. The recommendation was to keep both |
| C9 | quality-reviewer | The rehearsal test's `sources` repeats `logbook`'s rules | accepted | Removed; the tag list is kept |
| C10 | quality-reviewer | The summary is printed in two branches | accepted | One summary; plan-only also prints `0 changed` |
| C11 | quality-reviewer | Edited docstrings in `undo.py` repeat the code and the plan | accepted in part, after rebuttal | `applied`'s summary replaced and one line re-wrapped; untouched text left alone, as the reviewer agreed |
| C12 | quality-reviewer | Plan references do not name their step | accepted | Named, on lines this step added only |
| C13 | quality-reviewer | Test docstrings missing or inaccurate | accepted | Three docstrings; a redundant length assertion removed |
| C14 | quality-reviewer | `load`'s docstring repeats the plan | accepted | Shortened; the `sys.modules` reason moved beside its line |

### Recorded when done

**The rehearsal (Q2, R5) passed, 2026-11-30.** Run by the human over
`2026-11-30T09:54:24Z` to `11:54:24Z`, on the final code.

- **C:** the plan matched. `--apply` wrote 6 readable rows, 0 unreadable; M3's
  is `dead_letter` (finding 6).
- **E:** matched, and M7 had no add-back. M2's To Action was the only stray
  and M6 the only orphan. Exit 1.
- **F:** 6 changed, 6 verified, 0 mismatched; exit 1 for M6
  (`data/undo/20261130T115800-35cd6b.jsonl`).
- **G:** 6 already reverted, 6 verified, from its report
  (`20261130T115946-0eab61.jsonl`). The human reported it correct; its
  printed output was not pasted.
- **H:** `Orphans: none.`, 6 already reverted, `Clean.`, exit 0.
- **M7, as predicted:** in Trash, without `INBOX` or an `Agent/` label, in
  F's and G's verify reads and a separate read-only check after H. That check
  stands in for the human's look in Gmail, which was not reported item by
  item. In all three, M1 was in the inbox and starred, M2-M4 in the inbox and
  M5 archived, none with an `Agent/` label. After H, M6 was in the inbox
  with none.

- **Tests:** 871 pass, up from 846; ruff clean.
- **Real-data check** through the built code, 2026-11-30, before the review
  fixes, all as expected:
  - real log: 524 rows, 0 unreadable, 12 applied, 0 blank subjects, 0 windows
    refused; sources model and reply only;
  - rehearsal log: 4 readable, 1 unreadable;
  - `labels_of`: 300 reads at 0.5 s, 0 retries, mean 0.374 s, slowest 0.838 s.
- **Guard breaks,** rerun after the review fixes, each restored with a clean
  `cmp`:
  - `TRASH`, `SPAM` dropped from `plan_message`: 1 each; from `verify`: 1 each;
  - `failed` line dropped before the re-raise: 2; after a failed read: 2;
  - pieces oldest first: 2; correction not excluded: 5;
  - piece length above `MAX_WINDOW`: 3; interior `--until` a second early: 3;
  - planning or verify read by `fetch`: 1 each;
  - wait dropped: planning 2, modify 1, verify 1;
  - planning reads in their own pass: 3 (the three-pass split was broken at
    its first pass only); verify read before its modify: 2;
  - read skips a 503: 1; modify skips a 400: 1;
  - failed read left out of the exit code: 2;
  - loop stops at a mismatch: 1; mismatch left out of the exit code: 1;
  - M3's source `"model"`: 1.
- **Breaks added at code review:** held or orphans left out of the exit code:
  1 each; orphans not printed: 2; `held` or `already_reverted` line dropped:
  1 each; verify skipped when already reverted: 1; unreadable log accepted: 1;
  `_print_window` prints only the newest piece: 1; `applied` excludes
  `dead_letter` rows (C8): 1.
