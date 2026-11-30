#!/usr/bin/env python3
"""Reverse what the agent did in a time window. Phase 3 step 6.

    undo_run.py --since 2026-11-03T14:00Z --until 2026-11-03T14:30Z
    undo_run.py --since … --until … --apply [--verify]
    undo_run.py --since … --until … --log data/rehearsal/classifications.jsonl
    undo_run.py --window-for 20261104T201500-a1b2c3

`--since` and `--until` are REQUIRED, with no default (CLAUDE.md). They are
matched on the log row's timestamp, when the agent changed the label, not on
when the email arrived. At most `undo.MAX_WINDOW` apart; `--until` may not
be in the future.

`--window-for RUN_ID` does not undo anything. It reads the log, prints the
command above for each window that covers that run's applied rows, newest
first, and exits: no Gmail call and no scope check (step 8 decision Q4). Run
them in the order printed (Phase 4 step 6 R8). It is for when
`run_pass.py`'s own printout of that command has been lost.

Prints the plan by default. Writes only with `--apply`: one atomic
`modify_labels` per message, reversing exactly what the log says the agent
changed, measured against the labels the message has now. A message the
reader changed since keeps their changes. `--verify` re-reads each message
right after its change and checks it. A mismatch does not stop the rest.

A message whose labels cannot be read because of a 400 or 404 is a failure,
and the rest go on. Any other Gmail error halts. To recover, run the same
command again: finished messages are planned against their current labels,
so they need no second change - except mail undo put back in the inbox and
the reader has archived since, which is put back again (Phase 4
step 6 R4).

Always sweeps the whole mailbox for `Agent/Processed` and `Agent/Error`, and
reports any match with no log row as an orphan. Orphans are never touched.

Decisions live in `app/undo.py`; this script only calls Gmail and prints.
Writes its report to `data/undo/<stamp>.jsonl`, never to the classification
log. Exit 0 means clean: no failures, no mismatches, no orphans, and no
message held because its log rows contradict its prior labels. A 404 is a
failure: it is mail permanently deleted, or a sign of something systematic
such as the wrong log, so it never passes unnoticed (Phase 4 step 6 R6).
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from collections import Counter
from pathlib import Path

from app import auth, config, gmail_client, logbook, runlock, undo
from app.categories import REQUIRED_LABELS

REPORT_DIR = config.DATA_DIR / "undo"

# The pace measured to finish without a retry (Phase 4 step 6); see `throttle`.
PACE_SECONDS = 0.5


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    # Required unless --window-for is given, which only prints a command.
    # Checked by hand below, because argparse cannot say "required unless".
    parser.add_argument("--since", help="ISO 8601 with timezone, inclusive (required)")
    parser.add_argument("--until", help="ISO 8601 with timezone, exclusive (required)")
    parser.add_argument(
        "--window-for", metavar="RUN_ID",
        help="print the undo command for one run's window, then exit; changes nothing",
    )
    parser.add_argument("--apply", action="store_true", help="make the changes")
    parser.add_argument("--verify", action="store_true", help="after --apply, check every message")
    parser.add_argument(
        "--log", type=Path, default=None,
        help="the classification log to read (default: the real one)",
    )
    args = parser.parse_args()
    log_path = args.log if args.log is not None else config.LOG_PATH

    if args.window_for is not None:
        if args.since or args.until or args.apply or args.verify:
            parser.error("--window-for only prints a command; give it alone (with --log)")
        return _print_window(args.window_for, log_path, args.log)

    if args.since is None or args.until is None:
        parser.error("--since and --until are required, with no default")
    if args.verify and not args.apply:
        parser.error("--verify checks what --apply did, so it needs --apply")

    # 1. The window, before any Gmail call.
    try:
        window = undo.parse_window(args.since, args.until, now=dt.datetime.now(dt.UTC))
    except ValueError as error:
        parser.error(str(error))

    # 2-3. Scope as granted, then every label id. Both fail closed.
    if args.apply:
        auth.require_scopes(auth.MODIFY)
    else:
        auth.require_scopes(auth.READONLY)
    try:
        with runlock.held_if(args.apply):
            return _run(args, window, log_path)
    except runlock.Busy as error:
        print(f"Refusing --apply: {error}")
        return 1


def _run(args: argparse.Namespace, window: undo.Window, log_path: Path) -> int:
    svc = gmail_client.service()
    ids_by_name = gmail_client.label_ids(svc, sorted(REQUIRED_LABELS))

    # 4. The log. A skipped line could be a row that should be undone.
    records, skipped = logbook.read_all(log_path)
    print(f"Log: {log_path} - {len(records)} rows, {skipped} unreadable")
    if skipped and args.apply:
        print("Refusing --apply: an unreadable line could be a row that needs undoing.")
        return 1

    # 5. The rows to undo. A row undo cannot invert stops everything here.
    try:
        selected = undo.select(records, window)
    except undo.UnexpectedRow as error:
        print(f"Refusing to run: {error}")
        return 1
    print(f"Window: {window.since.isoformat()} to {window.until.isoformat()} - "
          f"{sum(map(len, selected.values()))} rows, {len(selected)} messages\n")

    # 6. The sweep: report only, and printed before the first write.
    orphan_ids = sorted(undo.orphans(gmail_client.search_ids(svc, undo.SWEEP_QUERY), records))
    _print_orphans(orphan_ids)

    # 7. One message at a time (Phase 4 step 6 Q1): read, plan, modify, verify.
    report_path = REPORT_DIR / f"{logbook.new_run_id()}.jsonl"
    print(f"\nApplying. Report: {report_path}" if args.apply else "\nPlan:")
    wait = gmail_client.throttle(PACE_SECONDS)
    tally: Counter[str] = Counter()
    for number, (message_id, rows) in enumerate(selected.items(), start=1):
        head = f"  {number}/{len(selected)}  {message_id}  {rows[0].subject[:50]!r}"
        row_timestamps = tuple(row.timestamp for row in rows)

        wait()
        try:
            before = gmail_client.labels_of(svc, message_id)
        except gmail_client.GmailApiError as error:
            if error.status not in gmail_client.MESSAGE_FAULT_STATUSES:
                raise
            tally["failed"] += 1
            print(f"{head}\n      READ FAILED: {error}")
            if args.apply:
                _report(report_path, undo.UndoReport(
                    message_id=message_id, outcome="failed",
                    row_timestamps=row_timestamps, detail=(str(error),),
                ))
            continue

        plan = undo.plan_message(rows, before, ids_by_name)
        print(_describe(head, plan, ids_by_name))
        tally["held"] += plan.held is not None
        tally["already reverted"] += plan.already_reverted
        if not args.apply:
            continue

        entry = {
            "message_id": message_id,
            "removed": tuple(undo.label_names(plan.remove_ids, ids_by_name)),
            "added": tuple(undo.label_names(plan.add_ids, ids_by_name)),
            "stray": tuple(undo.label_names(plan.stray, ids_by_name)),
            "row_timestamps": row_timestamps,
        }
        if plan.held:
            _report(report_path, undo.UndoReport(outcome="held", detail=(plan.held,), **entry))
            continue  # untouched on purpose; nothing to verify
        if plan.already_reverted:
            _report(report_path, undo.UndoReport(outcome="already_reverted", **entry))
        else:
            wait()
            try:
                after = gmail_client.modify_labels(
                    svc, message_id, add_ids=plan.add_ids, remove_ids=plan.remove_ids
                )
            except gmail_client.GmailError as error:  # Phase 4 step 6 R7
                _report(report_path, undo.UndoReport(
                    outcome="failed",
                    detail=(str(error), "result may be unknown: Gmail may have applied it"),
                    **entry,
                ))
                raise
            tally["changed"] += 1
            _report(report_path, undo.UndoReport(outcome="applied", labels_after=after, **entry))

        if args.verify:
            wait()
            now_ids = gmail_client.labels_of(svc, message_id)
            problems = undo.verify(rows, before, now_ids, ids_by_name)
            outcome = "mismatch" if problems else "verified"
            tally[outcome] += 1
            print(f"      {'MISMATCH: ' + '; '.join(problems) if problems else 'verified'}")
            _report(report_path, undo.UndoReport(
                message_id=message_id, outcome=outcome, labels_after=now_ids, detail=tuple(problems),
            ))

    print(f"\n{tally['changed']} changed, {tally['already reverted']} already reverted, "
          f"{tally['held']} held, {tally['failed']} failed")
    if args.verify:
        print(f"{tally['verified']} verified, {tally['mismatch']} mismatched")
    if not args.apply:
        print("Plan only. Rerun with --apply to make these changes.")

    clean = not (tally["failed"] or tally["mismatch"] or tally["held"] or orphan_ids)
    print("\nClean." if clean else "\nNot clean - see above.")
    return 0 if clean else 1


def _print_window(run_id: str, log_path: Path, log_arg: Path | None) -> int:
    records, skipped = logbook.read_all(log_path)
    if skipped:
        print(f"Warning: {skipped} unreadable lines in {log_path}; the window "
              "is built from the readable rows only.")
    try:
        windows = undo.windows_for_run(records, run_id)
    except ValueError as error:
        print(error)
        return 1
    if len(windows) > 1:
        print("Run these in order, newest first:")
    for since, until in windows:
        print(undo.undo_command(since, until, None if log_arg is None else str(log_arg)))
    return 0


def _describe(head: str, plan: undo.MessagePlan, ids_by_name: dict[str, str]) -> str:
    if plan.held:
        return f"{head}\n      HELD, not touched: {plan.held}"
    if plan.already_reverted:
        return f"{head}\n      already reverted - nothing to do"
    lines = [head]
    if plan.remove_ids:
        lines.append(f"      remove    {', '.join(undo.label_names(plan.remove_ids, ids_by_name))}")
    if plan.add_ids:
        lines.append(f"      add back  {', '.join(undo.label_names(plan.add_ids, ids_by_name))}")
    if plan.stray:
        lines.append(f"      (stray, not added by the agent: {', '.join(undo.label_names(plan.stray, ids_by_name))})")
    return "\n".join(lines)


def _print_orphans(orphan_ids: list[str]) -> None:
    if not orphan_ids:
        print("\nOrphans: none.")
        return
    print(f"\nOrphans: {len(orphan_ids)} labelled messages with no log row. Not touched:")
    for message_id in orphan_ids:
        print(f"  {message_id}  https://mail.google.com/mail/u/0/#all/{message_id}")


def _report(path: Path, entry: undo.UndoReport) -> None:
    """Append one line, right after the change it records, so a crash
    mid-run leaves a true account of what was done."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(entry.model_dump_json() + "\n")


if __name__ == "__main__":
    sys.exit(main())
