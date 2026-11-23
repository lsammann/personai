# Phase 4 — Automation

Companion to `docs/PLAN.md`, which says what Phase 4 contains and what has to
be true before the Azure stages begin. This document says *how* it gets built.

**Start at [Build order](#build-order).** It says which step is current and
what each finished one produced. Then read the amendment log, which lists every
place the build knowingly departs from `docs/PLAN.md` → Phase 4 and from
`DESIGN.md`.

How to read the rest: the numbered sections are the plan as agreed in the
planning session of 2026-11-21. Each step gets a more detailed
`Step N implementation` section, written just before it is built, near the
end. Where the two disagree, the step section is newer.

> **Status: DRAFT, awaiting sign-off.** Planned 2026-11-21. The review points
> were settled on 2026-11-23 (see [Decisions taken (plan review,
> 2026-11-23)](#decisions-taken-plan-review-2026-11-23)). Nothing in this
> phase is built until the human signs it off.

---

## Amendment log

**A1 — The gate drops the full dry-run backfill.** `docs/PLAN.md` gates
Phase 4 on a full dry-run backfill inspected via aggregates, then a full live
backfill. Decided by the human on 2026-11-21: the classifier has already been
through the Phase 2 eval, the Phase 3 review of 300 and a live run that was
undone, so a ~18-hour dry pass over ~20,000 messages would mostly repeat
that. Replaced by three live batches of 50, checked by hand, with a stop rule.
One of the three is drawn from older mail, which no instrument has examined.
After that, the backfill runs uncapped. See [Gate](#gate).

What this costs, recorded so later readers know: no aggregate view of the
whole backlog exists before anything is written. What covers that instead:
- undo, which works per window and was rehearsed on real mail;
- the stop rule on every batch;
- the older-mail batch, the one place the backlog differs from what was
  measured.

**A2 — The poll loop leaves `agent.py`.** `docs/PLAN.md` puts it in
`app/agent.py`. ADR-0005 requires a seam between *finding work* and
*processing one message*. So `agent.py` keeps only the processing, and the
loops that find and drive work move to a new `app/runner.py` (§4).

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

`DESIGN.md` → Backfill is amended when step 6 lands.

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
the model was unsure of. `DESIGN.md` is amended when step 7 lands.

**A7 — Two kinds of failure, only one of which counts toward dead-lettering.**
`DESIGN.md` → Error handling counts every failure toward `Agent/Error`. Agreed
2026-11-21: only failures caused by the message itself count. Infrastructure
failures (Ollama down, the network down, Gmail's servers failing) end the run,
or the poll cycle, and never count. Otherwise one Ollama outage across three
poll cycles would dead-letter every queued message. See §2.

**A8 — Transport errors are retried in `_execute`.** `docs/BACKLOG.md` →
Transport errors records that a socket error currently halts a run. The poller
cannot work that way. See §1.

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
2026-11-23: exceptions raised while decoding or extracting one message's
content become an `extract:` failure row, with the traceback in `note`, and
count toward dead-lettering. The message lands in `Agent/Error`, which is
where `DESIGN.md` wants a bug to surface. The catch covers that step only.
`except Exception` around the whole of `classify_and_label` stays rejected,
for the reason Phase 3 gave.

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
  run once against a live run with a clean `--verify`.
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
  on step 3. 2.6 s is inference alone.

**The backlog.** 18,668 messages on 2026-09-08 (`docs/BACKLOG.md`), growing
by about 18 a day, so roughly 20,000 now. Re-measured in step 1. At about 3 s
a message, one pass is **16-22 hours**. That is short enough that strategy A,
process everything, is the right one (see Decisions).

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
| Finding work | `app/runner.py`: drive a list of ids, count failures, dead-letter at the limit, the poll loop (A2) | The poll loop in `agent.py`; separate `app/backfill.py` and `app/poller.py` modules (two modules for one loop) |
| Resumability | Gmail labels are the cursor. A backfill lists every id up front; an interrupted run is resumed by running it again | Following `pageToken` while labelling: the result set changes underneath it, so pages can skip messages. A cursor or progress file: duplicates state Gmail already holds |
| Progress | Per-message lines as in `run_pass.py`, plus every 50 messages `n/total`, rate and ETA | A progress file or UI (Phase 5 is superseded) |
| Dead-letter: counting | Pure functions in `runner.py` over the log. Only failures caused by the message count (A7). Dry-run and live failures are counted separately | Counting every failure (`DESIGN.md`'s original); a broker-style count of every attempt |
| Dead-letter: applying | `agent.dead_letter()`, reusable: `Agent/Error` alone, `INBOX` kept, one atomic modify, a `"dead_letter"` log row | Applying it inline in the loop, where a DLQ handler could not reuse it |
| Concurrency | `fcntl.flock` on `data/agent.lock`, taken by every process that writes (A5) | A PID file (stale after a crash). The terminal-state check alone (two processes can both fetch a message before either writes). One process with modes (nothing stops a second one) |
| Reconciliation | At the start of each poll cycle only (A6). Removes `Needs Review` only; `INBOX` stays the human's | During the backfill too; archiving re-filed mail automatically |
| Correction record | Structured fields: `original_category`, `original_confidence`, `original_run_id` | The original prediction in `note` text. These are the rows a future similarity search would draw on, so they must be queryable |
| Poll CLI | `scripts/poll.py [--live]`, foreground. Ctrl-C or SIGTERM stops it after the current message | Daemonising; systemd (Phase 6 is superseded); webapp routes (Phase 5 is superseded) |
| Transport errors | Retried in `_execute` like an `HttpError`, then raised as `GmailApiError(status=None)` (A8) | Leaving them to halt the run |
| Caps | `run_pass.py` keeps `LIVE_LIMIT_CAP` = 25; the backfill and the poller do not use it. `undo.MAX_WINDOW` stays 24 h | Removing the cap from `run_pass.py`; widening undo's window |
| Gate | Three live batches of 50, one from older mail; then uncapped; then the poller for a day; then a re-file (A1) | `PLAN.md`'s full dry-run backfill; a spot review of old mail (declined by the human, 2026-11-21) |
| Needs Review on old mail | Decided later by the human, in practice. Reported by received year, not gated | An age rule now |
| Dependencies | `httplib2` declared, used directly (§1). Nothing new installed | — |

### Decisions taken (plan review, 2026-11-23)

| # | Decision | Choice |
|---|---|---|
| R1 | A bug reading one message's content | An `extract:` failure row that counts toward dead-lettering (A10) |
| R2 | The poller's query | No `in:inbox`: the same query as the backfill (A9) |
| R3 | `POLL_BATCH` and the failure mark | `POLL_BATCH` = 50; a night with more than 0.5% failures stops the backfill. Judgement, not measurement: the log's 524 Phase 3 rows (512 dry, 12 live) hold no failure |
| — | Reconciliation | Kept (A6), for the Needs Review to-do list; removing the label by hand rejected |

---

## 1. `app/gmail_client.py`: transport errors, and labels without a body

**Transport retry (A8).** `_execute` catches two more kinds of error beside
`HttpError`:
- `OSError`, which covers socket timeouts, connection resets and DNS
  failures;
- `httplib2.HttpLib2Error`.

They get the same backoff. What survives is raised as `GmailApiError(...,
status=None)`.

**Why declare `httplib2`.** It is already installed, as the transport
`google-api-python-client` uses. Catching its exceptions makes it a direct
dependency, and the standard library cannot stand in for it, because it is
not our choice of transport. Today the project uses it without declaring it.

**Retrying a modify is safe.** A modify that landed and is then retried after
a reset adds labels that are already present and removes ones already absent.
Gmail treats that as a no-op and returns the same `labels_after`. So the
retry needs no special case, and Phase 3's ambiguous-modify note (step 7 Q6)
now applies only when every retry fails.

**`labels_of(svc, message_id) -> tuple[str, ...]`.** Uses `messages.get` with
`format="minimal"`: the label ids, no body. It is the same allowlisted call
chain, so the guard does not change. Used by `dead_letter` and reconciliation,
which need a message's labels but not its content. That matters for
dead-lettering, because the message may be one whose content is the problem.

**The HTTP status is put into the error text.** `agent._error` formats a
`GmailApiError` as `fetch: GmailApiError(404): …`, or `(None)` for transport
errors, so the log row says which failures were the message's (§2).

**Becomes in Azure:** unchanged while Python owns Gmail I/O (LONGTERM §7.5,
ADR-0007 pending). Under the other shape it is ported to C# along with the
guard.

## 2. Failure: the message's fault, or the infrastructure's (A7)

A failure row is still written for the message in hand in every case below,
so the log stays complete. What differs is what happens next.

| Failure | Whose | After the row |
|---|---|---|
| `classify: NoCategoryLetter` | the message | counts toward dead-lettering; the run continues |
| `fetch` / `modify`: `GmailApiError` with a 4xx status | the message | counts; the run continues |
| `extract`: an exception while decoding or extracting the body (A10) | the message | counts; the run continues; traceback in `note` |
| `classify: OllamaError` after its five tries | infrastructure | **raises `agent.Unavailable`**; never counts |
| `GmailApiError` with status `None` or 5xx after retries | infrastructure | raises `agent.Unavailable`; never counts |
| `Forbidden`, `NotAuthenticated` | the account | propagates as today; the process exits |
| anything else | a bug outside extraction | propagates as today; the process exits |

**Where `extract` is caught.** Body decoding happens in `gmail_client.fetch`
(the MIME walk), and body extraction in `classifier.classify` (through
`message_body`). Before any code is written, the step 4 section names the
exact call that is wrapped and the exception types caught. The rule is that
the wrapped region contains only work on one message's content, so a bug in
routing, the decision or the write still halts the run.

A 404 needs no special rule. A deleted message drops out of the query, so it
is never retried and never reaches the limit.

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
them is a DLQ resubmit.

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

```python
def dead_letter(svc, message_id: str, reason: str, *, ids_by_name, run_id,
                run_kind, dry_run) -> Record | None
```
- `labels_of`, then the terminal-state check, returning `None` if the message
  is terminal.
- Then one modify adding `Agent/Error` alone, from
  `decision.decide_dead_letter()` through `effective_change`. `INBOX` is kept.
- Then a row: `source="dead_letter"`, `reason` in `note`, `prior_labels`,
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
   - If exactly one category label is present, make one modify removing
     `Agent/Needs Review` and nothing else. `Processed` stays, and `INBOX`
     stays as the human left it.
   - Write a row: `source="correction"`, `category` = the human's choice,
     `original_*` from the newest applied model row for that message.
   - If no original row exists, the row is still written, with the
     `original_*` fields `None` and a note.
   - Two or more category labels is ambiguous: no write and no row, and a
     printed warning.
- **Becomes in Azure:** S5's re-file button writes the correction directly.
  This sweep survives as a timer Function, to catch re-files made in Gmail
  itself.

**Known interaction, tested rather than changed.** Undo over a window that
contains a correction re-adds `Needs Review` and removes `Agent/` labels
gained since the agent first touched the message, which includes the human's
re-file label. That is a full revert, which is what undo is for. A test
records it.

## 4. `app/runner.py`: finding and driving work

Everything here is what Service Bus replaces. That is the reason it is one
module: in S1 the whole file is deleted, and nothing in `agent.py` changes.

```python
# pure: no I/O
def counts_toward_dead_letter(record: Record) -> bool
def failure_counts(records: Iterable[Record], *, dry_run: bool) -> Counter[str]
    # rows whose dry_run matches and run_kind != "eval"

# drives ids through the agent; the backfill and every poll cycle use it
def drain(svc, ids: Sequence[str], *, cfg, ids_by_name, allowlist, run_id,
          run_kind, dry_run, counts: Counter[str], stop: threading.Event,
          out: Callable[[str], None]) -> RunTally
    # for each id, until stop is set:
    #   row = classify_and_label(...)
    #   if the row counts: counts[id] += 1
    #       and at cfg.max_failures_before_error, dead_letter(...)
    # Unavailable propagates to the caller

def poll(svc, *, cfg, ids_by_name, allowlist, run_id, dry_run,
         stop: threading.Event, out) -> None
    # each cycle: reconcile_needs_review
    #   -> search_ids(queue_query(), limit=POLL_BATCH)   # same query as the backfill (A9)
    #   -> drain -> stop.wait(cfg.poll_interval_seconds)
    # Unavailable ends the cycle; the next cycle runs agent.preflight first
```

- **Counts are read from the log once at start** and kept in memory. A
  poller's counts persist across its cycles.
- **`stop` is checked between messages**, never inside one. A message always
  runs to completion.
- **The per-message lines and the run summary** move from `run_pass.py`
  (`_describe`, `_summarise`) into `runner.py`, so all three CLIs print
  identically. `RunTally` gains `dead_lettered`.
- **`POLL_BATCH` = 50**, so one cycle cannot become an unbounded run while
  the backfill is unfinished.

**Becomes in Azure:**
- `drain` becomes the queue trigger: one delivery, one call.
- `failure_counts` becomes `MaxDeliveryCount`.
- `poll` becomes the Pub/Sub webhook plus the `history.list` cursor.
- `POLL_BATCH` becomes nothing, since the queue is the buffer.

## 5. `app/runlock.py` (A5)

```python
class Busy(Exception): ...

@contextmanager
def exclusive(holder: str) -> Iterator[None]
    # fcntl.flock(LOCK_EX | LOCK_NB) on data/agent.lock;
    # writes holder and pid into the file once held, for Busy's message
```

- **Who takes it:**
  - `scripts/backfill.py --live`;
  - `scripts/poll.py --live`;
  - `scripts/run_pass.py --live`;
  - `scripts/undo_run.py --apply`;
  - `scripts/rehearse_undo.py`.
- **Dry runs don't take it.** They write nothing to Gmail. They still compete
  for Ollama, but that is a slowdown, not a correctness problem.
- **The kernel releases the lock when the process dies**, so a crash leaves no
  stale lock to clear by hand. `fcntl` is in the standard library on Linux.
  Not portable to Windows, which nothing here targets.
- **New test:** every script on any writer list refers to
  `runlock.exclusive`. An AST check in the style of the write guard, so a new
  writer cannot forget the lock.
- **Becomes in Azure:** peek-lock, `maxReplicas: 1` and the label check
  (ADR-0002).

## 6. `scripts/backfill.py`

```
backfill.py [--live] [--limit N] [--query TERMS]
```

- **Dry unless `--live`**, like `run_pass.py`. `--limit` is optional; without
  it, everything. `--query` narrows the queue, so
  `--query "before:2024/01/01"` gives the older batch.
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
  8. Print the summary, the undo command for the run's window, and Needs
     Review by received year.
- Overnight runs are wrapped by the human in `systemd-inhibit --what=sleep`,
  so the laptop does not suspend partway through. That is an operating note,
  not code.
- **One full run is about 17 hours, inside `undo.MAX_WINDOW`.** A run that
  went past 24 hours would be undone in two windows. The window comes from
  explicit `--since/--until`, so nothing breaks.

## 7. `scripts/poll.py`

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
- **Exit codes:** 0 on a requested stop. Non-zero on an account error
  (`NotAuthenticated`: re-consent, then restart) or a bug.
- `run_kind="poll"`, one `run_id` per invocation. Undo of a long poller run
  goes a day at a time, using explicit windows.

## 8. `app/logbook.py`: schema

- `Source` gains `"dead_letter"`.
- `Record` gains `original_category: Category | None`,
  `original_confidence: float | None` and `original_run_id: str | None`.
- New validators:
  - The `original_*` fields are allowed only when `source == "correction"`.
  - A `dead_letter` row carries no `error`, and its action is at most
    `+Agent/Error`.
- Old rows stay valid: every new field defaults to `None`.

## 9. The write guard

- `ALLOWED_API_CALLS`: unchanged. `labels_of` uses `messages.get`.
- `MODIFY_LABELS_CALLERS`: unchanged. Only `agent.py` writes from `app/`.
- **Rule 5 is generalised:** a map from each writer entry point to the files
  allowed to refer to it.

| Entry point | Allowed callers |
|---|---|
| `agent.classify_and_label` | `scripts/run_pass.py`, `app/runner.py` |
| `agent.dead_letter`, `agent.reconcile_needs_review` | `app/runner.py` |
| `runner.drain`, `runner.poll` | `scripts/backfill.py`, `scripts/poll.py` |

- Plus the lock test from §5.

---

## Becomes in Azure — summary

| Phase 4 component | Azure | Survives? |
|---|---|---|
| `agent.classify_and_label` | called by the worker per delivery | **yes, unchanged** — the seam |
| `agent.dead_letter` | DLQ handler | yes, or ported under ADR-0007 |
| `agent.reconcile_needs_review` | S5 re-file action + a timer sweep | yes |
| `agent.Unavailable` | abandon without complete | the idea; the class maps to it |
| `runner.drain` | Service Bus queue trigger | **no** — deleted in S1 |
| `runner.failure_counts` | `MaxDeliveryCount` | **no** |
| `runner.poll` | Pub/Sub push → webhook → `history.list` | **no** |
| `runlock` | peek-lock + `maxReplicas: 1` + label check | **no** |
| `scripts/backfill.py` | nothing; the backlog is done locally (ADR-0004) | kept for re-classification campaigns (LONGTERM §10) |
| `scripts/poll.py` | Container Apps + KEDA | **no** |
| `gmail_client` transport retry | same, inside the worker | yes |
| correction rows | Table Storage rows; the future similarity-search source | yes |

---

## Gate

**Guards written 2026-11-21, before any batch runs.** Nothing is tuned against
any batch (the lock-box rule from Phase 2 and Phase 3 still holds).

**Stop rule, for every step below.** If a message that should have stayed
visible is found archived:
1. undo that run's window (`undo_run.py --apply --verify`);
2. stop;
3. go back to planning.

1. **Batch 1:** `backfill.py --live --limit 50`, newest first.
   - The human reads every archived message.
   - Pass: the stop rule does not fire, and `Agent/Error` gets no new members.
   - Reported, not gated: failures, Needs Review count, source mix.
2. **Batch 2:** the same, which takes the next 50 newest.
3. **Batch 3, older mail:** `backfill.py --live --limit 50 --query
   "before:2024/01/01"`, judged the same way. This is the first look at mail
   older than anything measured.
4. **Uncapped:** `backfill.py --live`, run overnight until the queue is empty,
   one `run_id` per night.
   - Pass:
     - failures at most 0.5% of messages processed;
     - every `Agent/Error` message read and explained;
     - the undo command for every night recorded here.
   - A night that breaks the 0.5% stops the backfill for investigation.
   - Reported: Needs Review by received year, the input to the human's later
     decision about old mail.
5. **Poller, one day:** `poll.py --live` left running.
   - Pass:
     - it exits only when asked, or on an expired token;
     - `Agent/Error` empty;
     - Needs Review non-empty.
   - Reported: Needs Review share of poll rows. Whether that is
     "overwhelming" is the human's judgement, in keeping with the decision
     above.
6. **Re-file:** take one message out of Needs Review in Gmail by adding a
   category label. On the next cycle:
   - exactly one `correction` row, with the human's category and the
     original category, confidence and run id;
   - `Needs Review` gone;
   - `Processed` kept;
   - `INBOX` as the human left it, confirmed by re-fetch.

### Gate results

*None yet.*

---

## Build order

**Current step: none. The plan awaits sign-off.**

1. **Re-measure the backlog.** A read-only count of `agent.queue_query()` in
   total and by received year, through `gmail_client.count`, run as a one-off
   command with no new file. Recorded in `docs/BACKLOG.md`.
2. `gmail_client`: transport retry, `httplib2` declared, `labels_of`, and the
   status in the error text (§1).
3. `logbook` schema (§8).
4. `agent`:
   - `Unavailable`, the failure split and the `extract` catch (§2, A10);
   - `dead_letter`;
   - `reconcile_needs_review` and `categories.REFILED_QUERY`;
   - the seam docstring and the processed-twice test (§3).
5. `runlock`, wired into the existing writers (`run_pass.py`, `undo_run.py`,
   `rehearse_undo.py`), plus the lock test (§5).
6. `runner.drain` and the counting, the printing moved from `run_pass.py`,
   `scripts/backfill.py`, and the guard map (§4, §6, §9). `DESIGN.md` →
   Backfill and Concurrency amended.
7. `runner.poll` and `scripts/poll.py` (§4, §7). `DESIGN.md` amended:
   - Scope of processing (A9);
   - Error handling (A7, A10);
   - Needs Review reconciliation (A6);
   - Webapp & control flow.
8. Gate.

Per `CLAUDE.md`, each step is planned in its own section before it is written,
and nothing is committed by Claude.

---
