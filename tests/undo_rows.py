"""Log rows, label ids and a window, shared by the two undo test modules."""

import datetime as dt

from app import undo
from app.categories import AGENT_LABELS, INBOX, PROCESSED, Category, label_for
from app.logbook import Action, Record

IDS = {name: f"Label_{n}" for n, name in enumerate(sorted(AGENT_LABELS), start=2)}
IDS[INBOX] = INBOX
RECEIPTS, TO_ACTION = label_for(Category.RECEIPTS), label_for(Category.TO_ACTION)


def ids(*names):
    return {IDS[name] for name in names}


def row(*, at="2026-11-03T14:00Z", add=(), remove=(), prior=(INBOX, "UNREAD"),
        after=None, message_id="m1", dry_run=False, error=None,
        category=Category.RECEIPTS, source="model"):
    # Undo never reads `category`, but a successful model row always has one
    # (logbook's rule, Phase 4 step 3 R3), and a failure never does.
    return Record(
        timestamp=dt.datetime.fromisoformat(at), run_id="r", run_kind="manual",
        message_id=message_id, source=source,
        category=None if error else category,
        action=Action(add=add, remove=remove),
        prior_labels=prior, labels_after=after, dry_run=dry_run, error=error,
    )


def archived_receipt(**overrides):
    """M1's row: filed as Receipts, taken out of the inbox."""
    fields = {"add": (PROCESSED, RECEIPTS), "remove": (INBOX,),
              "after": ("UNREAD", IDS[PROCESSED], IDS[RECEIPTS])}
    return row(**(fields | overrides))


WINDOW = undo.Window(
    dt.datetime(2026, 11, 3, 13, 0, tzinfo=dt.UTC),
    dt.datetime(2026, 11, 3, 15, 0, tzinfo=dt.UTC),
)
