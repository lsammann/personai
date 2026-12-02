"""The classification log: one JSON object per attempt, appended to a file.

Guiding principle from DESIGN.md: record the decision's inputs AND its
parameters. A row should carry enough to recompute why a message was labelled
the way it was, and to segment any metric by anything that was tuned. Anything
tunable that is not logged becomes a variable that cannot be controlled for
later - if the model changes mid-backfill and the rows do not say which
produced them, the Metrics view silently averages across two models.

This is not a database and does not undermine the no-DB decision: an
append-only file with no migrations and no queries beyond "read it all and
aggregate". It exists because three things are impossible without it -
threshold tuning (Gmail labels retain none of the distribution), dry-run
inspection (a dry run writes no labels by definition), and the correction
corpus that Phase 2's tuning and any future few-shot work both feed on.
"""

from __future__ import annotations

import datetime as dt
import json
import secrets
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.categories import ERROR, NEEDS_REVIEW, Category
from app.config import LOG_PATH

# Where a row's ANSWER came from. Orthogonal to `run_kind` below.
# `reply` is the reply rule (`decision.decide_reply_hit`), added with its call
# site in Phase 3 step 7. `dead_letter` is `agent.dead_letter` (Phase 4 §3):
# Agent/Error alone, INBOX kept.
Source = Literal["model", "prefilter", "reply", "correction", "dead_letter"]

# Whose fault a failure was (Phase 4 A7, §2). Only "message" counts toward
# dead-lettering; "infrastructure" ends the run or the poll cycle.
Fault = Literal["message", "infrastructure"]

# Which INVOCATION produced the row. `manual` is the CLI entry point - trying
# the thing out on a handful of emails - which otherwise lands in the same file
# as real traffic and quietly skews metrics like "% hitting Needs Review".
# `eval` keeps scoring runs out of the live numbers entirely.
RunKind = Literal["poll", "backfill", "eval", "manual"]


class Action(BaseModel):
    """The label change, always populated - including on a dry run.

    DESIGN.md originally defined `action` as "labels added/removed, OR
    dry_run", which destroys exactly what a dry run exists to show: what it
    WOULD have done. The intent and whether it was applied are two facts, so
    they are two fields - see `Record.dry_run`.

    The EFFECTIVE change, not the intended one (Phase 3 step 6): adds that
    were not already present, removes that were - see
    `decision.effective_change`. Undo inverts exactly this, so an INBOX
    remove on mail that was already archived must not appear here. The
    intended change is still recoverable from `category` and the thresholds.
    Names, for readability; `prior_labels` and `labels_after` are ids.
    """

    add: tuple[str, ...] = ()
    remove: tuple[str, ...] = ()


class Record(BaseModel):
    timestamp: dt.datetime = Field(
        default_factory=lambda: dt.datetime.now(dt.UTC)
    )

    # Run identity. Stamped on every row of one invocation, so a hand-run over
    # twenty emails is separable from the overnight backfill afterwards. Added
    # now rather than later because it is uniquely lossy - a field added in a
    # later phase is absent from every row written before it.
    run_id: str
    run_kind: RunKind

    message_id: str
    sender: str = ""
    subject: str = ""
    # When Gmail received the message (`Message.internal_date`), and its
    # thread. Set whenever parsing succeeded (Phase 4 step 4). Recorded from
    # Phase 4 for the same reason as run_id: a field added later is absent
    # from every row written before it. `received` gives Needs Review by
    # received year (E7); `thread_id` gives the replied-thread review (E1).
    received: dt.datetime | None = None
    thread_id: str | None = None

    # None only on a row that failed before routing was reached - a fetch
    # failure - where no value would be true (Phase 3 step 7, Q3).
    source: Source | None

    # On a correction row: the human's choice.
    category: Category | None = None
    confidence: float | None = None
    # Correction rows only (Phase 4 §3): the model row the human overrode.
    # Structured fields, not note text, so a correction can be joined to its
    # original without parsing.
    original_category: Category | None = None
    original_confidence: float | None = None
    original_run_id: str | None = None
    # All six probabilities, not just the winner. The runner-up drives the
    # asymmetric To Action rule, and a saturated distribution - the failure
    # mode that killed qwen2.5:3b in Phase 0 - is only visible here.
    distribution: dict[Category, float] = Field(default_factory=dict)
    # Share of the returned top-20 that sat on category letters at all, before
    # renormalising. `confidence` is conditional on the answer being a category
    # letter, so a barely-engaged response reports the same confidence as a
    # certain one - this is the only field that separates them. None for
    # prefilter hits, corrections and dead-letter rows, which never called
    # the model.
    retained_mass: float | None = None

    # The three tuning knobs Phase 2 iterates on. Without them in the row, a
    # mixed log cannot be segmented and the eval numbers become uninterpretable
    # the first time something changes mid-run.
    model: str | None = None
    # A string id (`"v1"`, `"v3-letters"`), not the integer version this
    # started as. Phase 2 sweeps named prompt variants, and a row saying
    # `prompt_version: 3` cannot be read back against a table of hypotheses.
    # Renamed rather than merely retyped while the log has no real rows in it -
    # cheap now, painful after a backfill.
    prompt_id: str | None = None
    body_chars: int | None = None

    # The thresholds in force, so a past decision can be recomputed against the
    # values that actually produced it.
    confidence_threshold: float | None = None
    to_action_floor: float | None = None

    # Label IDS at fetch time, before any write. None only when the fetch
    # itself failed. Ids rather than names because a user label can be
    # renamed, and ids are what messages.modify takes. Added in Phase 3 step 6
    # because it cannot be recovered afterwards: it is what undo restores to.
    prior_labels: tuple[str, ...] | None = None
    # Label ids Gmail reported after the modify (`modify_labels`' return).
    # None when no modify was made - a dry run, a failure, an empty change.
    # Compared with the labels at undo time, it is what tells the reader's own
    # changes since the write apart from the agent's.
    labels_after: tuple[str, ...] | None = None

    action: Action = Field(default_factory=Action)
    dry_run: bool = False

    # Failure reason, None on success. A row with an error and no labels is the
    # retry path; a row with an error is never also a classification.
    error: str | None = None
    # Failure rows only. Whose fault, so counting never parses `error` (A7).
    fault: Fault | None = None
    # e.g. a category letter falling outside the returned top-20.
    note: str | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Record:
        """The rules a row cannot break, checked whenever one is built.

        Writes are strict, so a row that fails here is never appended. Reads
        stay tolerant: `read_all` counts such a line as skipped.

        Only `fault => error` is checked here. `error => fault` is checked
        in `append`, since validators also run in `read_all`, and an old
        failure row with no `fault` must read as an uncounted row rather than
        a skipped line (step 3 Q1).
        """
        changes = bool(self.action.add or self.action.remove)
        if changes and self.prior_labels is None:
            # Undo cannot trust a change it has nothing to compare against.
            raise ValueError("a row with a label change must carry prior_labels")
        if self.error is not None and changes:
            # CLAUDE.md: failure is not low confidence. A failure applies no
            # labels, not even Processed, so the message retries.
            raise ValueError("a failed row must carry no label change")
        if self.dry_run and self.labels_after is not None:
            raise ValueError("a dry run made no change, so it has no labels_after")
        if self.source is None and self.error is None:
            # Only a failure before routing has no source to record.
            raise ValueError("a row without a source must carry an error")

        originals = (self.original_category, self.original_confidence,
                     self.original_run_id)
        if self.source != "correction" and any(v is not None for v in originals):
            raise ValueError("original_* fields belong only on a correction row")
        if self.fault is not None and self.error is None:
            raise ValueError("a row with a fault must carry an error")
        # "At most", not "exactly" (step 3 Q2): these guard what undo must be
        # able to invert safely. Whether the change is non-empty is the
        # writer's behaviour, tested there.
        if self.source == "dead_letter":
            if self.error is not None:
                raise ValueError("a dead_letter row carries no error")
            if self.action.remove or set(self.action.add) - {ERROR}:
                raise ValueError("a dead_letter row's change is at most +Agent/Error")
        if self.source == "correction" and (
            self.action.add or set(self.action.remove) - {NEEDS_REVIEW}
        ):
            raise ValueError("a correction row's change is at most -Agent/Needs Review")

        # A success that answered carries its answer: `decision` leaves
        # category None only on a failure or a dead-letter (review R3). A
        # correction always does, since nothing writes a failed one (step 4 T9).
        if self.category is None and (
            self.source == "correction"
            or (self.source in ("model", "prefilter", "reply") and self.error is None)
        ):
            raise ValueError("a successful row must carry its category")
        # Neither source called the model, so model output on one is a row
        # copied from another and would be counted as a classification (R2).
        # A correction's category is the human's; the overridden confidence
        # belongs in original_confidence.
        if self.source in ("dead_letter", "correction") and (
            self.confidence is not None or self.distribution
            or self.retained_mass is not None
            or (self.source == "dead_letter" and self.category is not None)
        ):
            raise ValueError(f"a {self.source} row carries no model output")
        return self


def new_run_id() -> str:
    """A sortable, human-readable run identifier.

    Timestamp-prefixed so runs order chronologically when read back by eye, with
    a short random suffix so two runs started in the same second cannot collide.
    One function so the poller, the backfill, the eval harness and the CLI
    cannot invent four formats between them.
    """
    stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%S")
    return f"{stamp}-{secrets.token_hex(3)}"


def append(record: Record, path: Path | None = None) -> None:
    """Append one row. Writes are strict - a malformed row never gets written.

    `path=None` resolves LOG_PATH at call time rather than binding it as a
    default argument, which would freeze the module-level value at import and
    make the test suite's redirect into tmp_path silently ineffective.

    Raises ValueError for a failure without a `fault` (step 3 Q1).
    """
    if record.error is not None and record.fault is None:
        raise ValueError("a failed row must carry its fault")
    path = LOG_PATH if path is None else path
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(record.model_dump_json() + "\n")


def read_all(path: Path | None = None) -> tuple[list[Record], int]:
    """Every readable row, plus a count of the ones that could not be parsed.

    Reads are tolerant where writes are strict. The log outlives prompt-version
    bumps and schema edits, and it is the only thing the Metrics view reads -
    so one stale or half-written line must degrade the numbers slightly rather
    than take the page down. The skipped count is returned rather than swallowed
    so the caller can surface it instead of quietly under-reporting.
    """
    path = LOG_PATH if path is None else path
    if not path.exists():
        return [], 0

    records: list[Record] = []
    skipped = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            records.append(Record.model_validate_json(line))
        except (ValueError, json.JSONDecodeError):
            skipped += 1
    return records, skipped
