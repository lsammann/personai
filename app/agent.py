"""One message, end to end: fetch, route, decide, write, log.

`classify_and_label` is the agent's only job, and its order is the point
(Phase 3 plan, §7 and the Step 7 section):

  1. fetch               the raw response; its label ids are `prior_labels`
  2. terminal state?     already Processed or Error -> None, nothing done
  3. parse               pure, so an exception here is the message's own
  4. route               reply rule, then the allowlist, then the model
  5. decide              `decision` owns the table; nothing here re-derives it
  6. effective change    the decision against the labels the message has
  7. modify              ONE atomic call, unless this is a dry run
  8. log                 the row is appended AFTER the modify

The reply rule runs before the allowlist so a `Re:` from an allowlisted
promotional domain stays visible - the order the Phase 2 eval scored.

**Failure is not low confidence** (CLAUDE.md). A failure becomes a row with
an error and no labels, not even `Agent/Processed`, so the message retries.
Its `fault` says whose it was (Phase 4 §2): the message's, which counts
toward dead-lettering, or the infrastructure's, which raises `Unavailable`
after the row is written. Errors about the whole mailbox - auth, any 403
(`gmail_client.Forbidden`) - halt the run, as does a bug anywhere outside the
pure content calls (step 7 decision Q2, Phase 4 A10).

Two more writers share its checks: `dead_letter` applies `Agent/Error`
alone, and `reconcile_needs_review` records a human's re-file. Counting
failures towards a dead-letter is the caller's (Phase 4 §4).

Around it, the run-level pieces a caller needs and Phase 4's poller will
reuse (step 8): `queue_query` and `check_limit` say which messages a run may
take, `preflight` stops a run before its first row if Ollama cannot answer,
and `RunTally` counts what happened. `scripts/run_pass.py` is their caller.

The only module in `app/` allowed to call `gmail_client.modify_labels`,
which `tests/test_write_guard.py` enforces. It joined after the undo
rehearsal passed on 2026-11-03 (A1).
"""

from __future__ import annotations

import time
import traceback
from collections import Counter
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field

from app import classifier, decision, gmail_client, logbook, prefilter
from app.categories import (
    NEEDS_REVIEW,
    RECEIVED_ONLY,
    REFILED_QUERY,
    REQUIRED_LABELS,
    STOP_LABELS,
    UNPROCESSED_TERMS,
    Category,
    label_for,
)
from app.classifier import Interpretation, NoCategoryLetter, OllamaError
from app.config import Config
from app.logbook import Action, Fault, Record, RunKind

# Waits between tries of a call that raised OllamaError: 4 retries after the
# first attempt, 5 tries and 30 s in total (plan review, 2026-11-02; delays
# step 7 Q7). Long enough to outlast an Ollama restart. NoCategoryLetter is
# never retried: for the same input the distribution is reproducible, so a
# retry asks the same question and gets the same answer.
OLLAMA_RETRY_DELAYS: tuple[float, ...] = (2.0, 4.0, 8.0, 16.0)

# Seconds per classify call, replacing classifier.DEFAULT_TIMEOUT's 600 for
# live runs - five tries at 600 s would hold one message for 50 minutes. A
# warm call takes ~2.6 s; the margin is for a cold model load. Checked
# against a measured cold start by step 7's procedure B.
CLASSIFY_TIMEOUT = 120.0

# The most messages one live run may take (§8). Phase 4 removes it
# deliberately, in its own diff. Dry runs are not capped: the gate's large
# dry run is 300 messages and writes nothing.
LIVE_LIMIT_CAP = 25

# Classified once before a run's first message (step 8 Q2). Synthetic and
# fixed, so the preflight reads no mail.
PREFLIGHT_EMAIL = (
    "preflight@personai.invalid",
    "Preflight check",
    "This message checks that the model loads and answers before a run.",
    "",
)


# Fetch statuses that are the message's fault (§2): the rest are infrastructure.
MESSAGE_FAULT_STATUSES = frozenset({400, 404})


class Unavailable(Exception):
    """Infrastructure failed after its retries; never counts toward dead-lettering (A7).

    `record` is the failure row already written, or None where no row is
    (step 4 Q2), so a caller can still tally it (R1).
    """

    def __init__(self, message: str, record: Record | None):
        super().__init__(message)
        self.record = record


def queue_query(extra: str | None = None) -> str:
    """The run's Gmail query: received mail not yet in a terminal state,
    narrowed by `extra` if given.

    `extra` is parenthesised, so an `OR` inside it groups with itself and
    cannot loosen the base terms (step 8 Q1). It is a human's flag, so it is
    not otherwise parsed.
    """
    base = f"{RECEIVED_ONLY} {UNPROCESSED_TERMS}"
    extra = (extra or "").strip()
    return f"{base} ({extra})" if extra else base


def check_limit(limit: int, *, live: bool) -> None:
    """ValueError unless `limit` is at least 1 and, for a live run, at most
    `LIVE_LIMIT_CAP`. Called before any network call."""
    if limit < 1:
        raise ValueError(f"--limit must be at least 1 (got {limit})")
    if live and limit > LIVE_LIMIT_CAP:
        raise ValueError(
            f"--live takes at most {LIVE_LIMIT_CAP} messages in Phase 3 (got {limit})"
        )


def preflight(cfg: Config) -> float:
    """Classify `PREFLIGHT_EMAIL` once and return the wall time in seconds.

    No retries, and any ClassifierError propagates, so a run with Ollama
    down halts before it has fetched or logged anything, rather than
    spending ~30 s of retries per message on failure rows (step 8 Q2). It
    also takes the model load, so the run's first message is timed warm.
    """
    started = time.perf_counter()
    classifier.classify(
        *PREFLIGHT_EMAIL,
        model=cfg.ollama_model,
        body_chars=cfg.body_chars,
        prompt_id=classifier.DEFAULT_PROMPT_ID,
        timeout=CLASSIFY_TIMEOUT,
    )
    return time.perf_counter() - started


def classify_and_label(
    svc,
    message_id: str,
    *,
    cfg: Config,
    ids_by_name: Mapping[str, str],
    allowlist: Collection[str],
    run_id: str,
    run_kind: RunKind,
    dry_run: bool,
) -> Record | None:
    """Classify one message, label it unless `dry_run`, and log the row.

    The processing seam of ADR-0005: it takes one id and runs it to
    completion, so a queue consumer can call it as is. It returns the row it
    appended, possibly a failure row, or None - with no write and no row - if
    the message is already in a terminal state, which makes a second delivery
    of the same message harmless. It raises only for run-level conditions:
    `Unavailable` after an infrastructure failure's row, a mailbox-wide
    error, or a bug.

    The queue query excludes terminal messages, but this function takes any
    id, and labelling one would put a second category beside the first, or
    `Processed` beside `Error` (step 7 Q4).

    `ids_by_name` is `gmail_client.label_ids()` over `REQUIRED_LABELS`,
    resolved once per run by the caller. `dry_run` is a parameter rather than
    read from config, so the CLI's `--live` is the only thing that writes.
    """
    names_by_id = _names_by_id(ids_by_name)

    # Phase 3 step 7 Q3: no source is true before routing.
    row: dict = {
        "run_id": run_id, "run_kind": run_kind,
        "message_id": message_id, "dry_run": dry_run, "source": None,
    }
    notes: list[str] = []

    try:
        raw = gmail_client.fetch_raw(svc, message_id)
    except gmail_client.Forbidden:
        raise
    except gmail_client.GmailApiError as error:
        fault = "message" if error.status in MESSAGE_FAULT_STATUSES else "infrastructure"
        return _failed(row, "fetch", error, fault, notes)

    prior = gmail_client.response_labels(raw)
    prior_names = _prior_names(prior, names_by_id)
    # Before parsing, so a dead-lettered message that cannot be parsed is
    # still None on redelivery (step 4 Q1).
    if _terminal(prior_names):
        return None
    row["prior_labels"] = prior

    try:
        message = gmail_client.parse_message(raw)
    except Exception as error:  # noqa: BLE001 - A10
        notes.append(traceback.format_exc())
        return _failed(row, "extract", error, "message", notes)

    row |= {
        "sender": message.sender, "subject": message.subject,
        "received": (None if message.internal_date == gmail_client.MISSING_INTERNAL_DATE
                     else message.internal_date),
        "thread_id": message.thread_id or None,
    }
    # The model's output and the thresholds that judged it. Added to the row
    # only once the label change has succeeded (or was not attempted).
    classified: dict = {}

    if prefilter.is_reply(message.subject):
        row["source"] = "reply"
        chosen = decision.decide_reply_hit()
    elif prefilter.matches(message.sender, allowlist):
        row["source"] = "prefilter"
        chosen = decision.decide_prefilter_hit()
    else:
        # Only what was used goes in the row (Q10): rule rows carry no model
        # fields and no thresholds, since neither decided them.
        row |= {
            "source": "model", "model": cfg.ollama_model,
            "prompt_id": classifier.DEFAULT_PROMPT_ID, "body_chars": cfg.body_chars,
        }
        try:
            user_message = classifier.build_user_message(
                message.sender, message.subject, message.text_plain, message.text_html,
                cfg.body_chars,
            )
        except Exception as error:  # noqa: BLE001 - A10
            notes.append(traceback.format_exc())
            return _failed(row, "extract", error, "message", notes)
        try:
            result = _classify(user_message, cfg, notes)
        except NoCategoryLetter as error:
            return _failed(row, "classify", error, "message", notes)
        except OllamaError as error:
            return _failed(row, "classify", error, "infrastructure", notes)
        if result.missing_letters:
            notes.insert(0, f"missing letters: {', '.join(result.missing_letters)}")
        chosen = decision.decide(
            result.distribution,
            confidence_threshold=cfg.confidence_threshold,
            to_action_floor=cfg.to_action_floor,
        )
        classified = {
            "distribution": result.distribution, "retained_mass": result.retained_mass,
            "confidence_threshold": cfg.confidence_threshold,
            "to_action_floor": cfg.to_action_floor,
        }

    add, remove = decision.effective_change(chosen, prior_names)

    # Never an empty change: past the terminal-state check every decision
    # adds Processed, which cannot already be present.
    try:
        labels_after = _modify(svc, message.id, add, remove, ids_by_name, dry_run=dry_run)
    except gmail_client.Forbidden:
        raise
    except gmail_client.GmailApiError as error:
        # Probably nothing was applied. If a call that timed out had in
        # fact landed, the message carries Processed with no applied
        # row: the undo sweep reports it as an orphan, and this note says
        # what it most likely received (Q6). The row keeps the shape of
        # a failure - a row with an error is never also a classification.
        category = chosen.category.value if chosen.category else "-"
        notes.append(f"intended: {category}; {_describe(add, remove)}")
        return _failed(row, "modify", error, "infrastructure", notes)

    return _append(Record(
        **row,
        **classified,
        category=chosen.category,
        confidence=chosen.confidence,
        action=Action(add=add, remove=remove),
        labels_after=labels_after,
        note=_note(notes),
    ))


def _classify(user_message: str, cfg: Config, notes: list[str]) -> Interpretation:
    """`classifier.classify_user_message`, retried on OllamaError only.

    Retries are recorded in `notes` whether or not a try finally succeeds, so
    a slow or flaky Ollama is visible in the log, not only in the wall time.
    """
    for attempt, delay in enumerate((*OLLAMA_RETRY_DELAYS, None)):
        try:
            result = classifier.classify_user_message(
                user_message,
                model=cfg.ollama_model,
                prompt_id=classifier.DEFAULT_PROMPT_ID,
                timeout=CLASSIFY_TIMEOUT,
            )
        except OllamaError:
            if delay is None:
                notes.append(f"ollama retries: {attempt}")
                raise
            time.sleep(delay)
            continue
        if attempt:
            notes.append(f"ollama retries: {attempt}")
        return result
    raise AssertionError("unreachable: the last try either returns or raises")


def dead_letter(
    svc,
    message_id: str,
    reason: str,
    *,
    ids_by_name: Mapping[str, str],
    run_id: str,
    run_kind: RunKind,
    dry_run: bool,
) -> Record | None:
    """Apply `Agent/Error` alone, keeping INBOX, and log a `dead_letter` row (§3).

    Returns None, with no write and no row, for a message already terminal.
    A `MESSAGE_FAULT_STATUSES` status reading its labels propagates as the
    `GmailApiError` (R2, R3); any other Gmail error raises `Unavailable`
    with no row written (Q2).
    """
    names_by_id = _names_by_id(ids_by_name)
    try:
        prior = gmail_client.labels_of(svc, message_id)
    except gmail_client.Forbidden:
        raise
    except gmail_client.GmailApiError as error:
        if error.status in MESSAGE_FAULT_STATUSES:
            raise
        raise Unavailable(_error("dead_letter", error), None) from error
    prior_names = _prior_names(prior, names_by_id)
    if _terminal(prior_names):
        return None

    add, remove = decision.effective_change(decision.decide_dead_letter(), prior_names)
    try:
        labels_after = _modify(svc, message_id, add, remove, ids_by_name, dry_run=dry_run)
    except gmail_client.Forbidden:
        raise
    except gmail_client.GmailApiError as error:  # Q2: no row
        raise Unavailable(_error("dead_letter", error), None) from error
    return _append(Record(
        run_id=run_id, run_kind=run_kind, message_id=message_id, dry_run=dry_run,
        source="dead_letter", action=Action(add=add, remove=remove),
        prior_labels=prior, labels_after=labels_after, note=reason,
    ))


def reconcile_needs_review(
    svc, *, ids_by_name: Mapping[str, str], run_id: str, dry_run: bool,
) -> tuple[list[Record], list[str]]:
    """Remove `Needs Review` from each message the human re-filed, logging a
    correction row for each (§3, A6).

    Returns the rows written and the ids skipped as ambiguous, carrying two
    or more category labels. A message whose labels read 404 or 400 is
    skipped; any other Gmail error raises `Unavailable`, and rows already
    written stay.
    """
    names_by_id = _names_by_id(ids_by_name)
    try:
        hits = gmail_client.search_ids(svc, REFILED_QUERY)
    except gmail_client.Forbidden:
        raise
    except gmail_client.GmailApiError as error:
        raise Unavailable(_error("reconcile", error), None) from error
    if not hits:
        return [], []

    records, _ = logbook.read_all()
    # T6: what the human overrode was a live model row that sent it to review.
    originals = {
        r.message_id: r for r in records
        if r.source == "model" and not r.dry_run and NEEDS_REVIEW in r.action.add
    }
    by_label = {label_for(c): c for c in Category}

    rows: list[Record] = []
    ambiguous: list[str] = []
    for message_id in hits:
        try:
            prior = gmail_client.labels_of(svc, message_id)
        except gmail_client.Forbidden:
            raise
        except gmail_client.GmailApiError as error:
            if error.status in MESSAGE_FAULT_STATUSES:  # step 4 C1
                continue
            raise Unavailable(_error("reconcile", error), None) from error
        prior_names = _prior_names(prior, names_by_id)
        filed = [by_label[name] for name in prior_names if name in by_label]
        if NEEDS_REVIEW not in prior_names or not filed:
            continue
        if len(filed) > 1:
            ambiguous.append(message_id)
            continue

        try:
            labels_after = _modify(svc, message_id, (), (NEEDS_REVIEW,), ids_by_name,
                                   dry_run=dry_run)
        except gmail_client.Forbidden:
            raise
        except gmail_client.GmailApiError as error:  # Q2: no row
            raise Unavailable(_error("reconcile", error), None) from error
        original = originals.get(message_id)
        copied = {"note": "no model row found"} if original is None else {
            "original_category": original.category,
            "original_confidence": original.confidence,
            "original_run_id": original.run_id,
            # T5: labels_of carries no content.
            "sender": original.sender, "subject": original.subject,
            "received": original.received, "thread_id": original.thread_id,
        }
        rows.append(_append(Record(
            run_id=run_id, run_kind="poll", message_id=message_id, dry_run=dry_run,
            source="correction", category=filed[0],
            action=Action(remove=(NEEDS_REVIEW,)),
            prior_labels=prior, labels_after=labels_after, **copied,
        )))
    return rows, ambiguous


def _names_by_id(ids_by_name: Mapping[str, str]) -> dict[str, str]:
    """id -> name, refusing a map that lacks any of `REQUIRED_LABELS`."""
    missing = REQUIRED_LABELS - set(ids_by_name)
    if missing:
        raise ValueError(f"ids_by_name is missing labels: {sorted(missing)}")
    return {label_id: name for name, label_id in ids_by_name.items()}


def _prior_names(label_ids: Collection[str], names_by_id: Mapping[str, str]) -> list[str]:
    """The names of the labels the agent knows; the rest are dropped."""
    return [names_by_id[i] for i in label_ids if i in names_by_id]


def _terminal(prior_names: Collection[str]) -> bool:
    return bool(set(STOP_LABELS) & set(prior_names))


def _modify(svc, message_id: str, add: Collection[str], remove: Collection[str],
            ids_by_name: Mapping[str, str], *, dry_run: bool) -> tuple[str, ...] | None:
    """Every agent label change: `modify_labels` by name, or None on a dry run.
    Gmail errors propagate; each writer decides what one means."""
    if dry_run:
        return None
    return gmail_client.modify_labels(
        svc, message_id,
        add_ids=[ids_by_name[name] for name in add],
        remove_ids=[ids_by_name[name] for name in remove],
    )


def _failed(row: dict, stage: str, error: Exception, fault: Fault,
            notes: list[str]) -> Record:
    """Log a failure row and return it, raising `Unavailable` instead after
    an infrastructure one (A7)."""
    record = _append(Record(**row, error=_error(stage, error), fault=fault,
                            note=_note(notes)))
    if fault == "infrastructure":
        raise Unavailable(record.error, record) from error
    return record


def _append(record: Record) -> Record:
    """Log the row - always the last thing done for a message - and return it."""
    logbook.append(record)
    return record


def _error(stage: str, error: Exception) -> str:
    """`<stage>: <type>: <message>`, for a human; counting reads `fault` (A7)."""
    return f"{stage}: {type(error).__name__}: {error}"


def _describe(add: Collection[str], remove: Collection[str]) -> str:
    parts = [f"+{name}" for name in add] + [f"-{name}" for name in remove]
    return " ".join(parts) or "no change"


def _note(notes: list[str]) -> str | None:
    return "; ".join(notes) or None


@dataclass
class RunTally:
    """What one run did, counted from what `classify_and_label` returned.

    Pure: it sees each return value and how long it took, and nothing else.
    """

    skipped: int = 0
    failures: int = 0
    needs_review: int = 0
    by_source: Counter[str] = field(default_factory=Counter)
    by_category: Counter[Category] = field(default_factory=Counter)
    seconds: list[float] = field(default_factory=list)

    def add(self, row: Record | None, seconds: float) -> None:
        self.seconds.append(seconds)
        if row is None:
            self.skipped += 1
            return
        if row.error is not None:
            self.failures += 1
            return
        self.by_source[row.source] += 1
        if row.category is not None:
            self.by_category[row.category] += 1
        if NEEDS_REVIEW in row.action.add:
            self.needs_review += 1

    @property
    def messages(self) -> int:
        return len(self.seconds)

    @property
    def classified(self) -> int:
        return self.messages - self.skipped - self.failures

    @property
    def per_minute(self) -> float:
        """Messages per minute of agent time: the pacing figure §8 asks for."""
        total = sum(self.seconds)
        return 60 * self.messages / total if total else 0.0

