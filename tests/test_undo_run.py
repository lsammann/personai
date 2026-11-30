"""The undo scripts' wiring: the order of calls, pacing, halts and the report.

`_run` is driven over the hand-written fakes, through the real `gmail_client`.
Every undo decision is tested in `test_undo.py`. Plan ids are Phase 4 step 6's.
"""

import argparse
import datetime as dt
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from app import config, decision, gmail_client, logbook, undo
from app.categories import INBOX, NEEDS_REVIEW, PROCESSED
from app.logbook import Action
from tests.fakes import (
    FakeLabels,
    FakeMailbox,
    FakeMessages,
    FakeService,
    FlakyRequest,
    http_error,
)
from tests.undo_rows import IDS, RECEIPTS, WINDOW, archived_receipt

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
LABELLED = archived_receipt().labels_after


@pytest.fixture
def load(isolate_data_dir, monkeypatch):
    """Load a script by name, after DATA_DIR is redirected: its paths are set at import."""

    def _load(name):
        spec = importlib.util.spec_from_file_location(f"{name}_under_test", SCRIPTS / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        # Before exec_module: rehearse_undo.py has a dataclass (R1).
        monkeypatch.setitem(sys.modules, spec.name, module)
        spec.loader.exec_module(module)
        return module

    return _load


@pytest.fixture
def slept(monkeypatch):
    waits = []
    monkeypatch.setattr(gmail_client.time, "sleep", waits.append)
    return waits


@pytest.fixture
def run(load, slept, monkeypatch):
    """Run undo over `messages` with two logged messages, m1 then m2."""

    def _run(messages, *, apply=False, verify=False, rows=None):
        for record in rows or [archived_receipt(message_id="m1"), archived_receipt(message_id="m2")]:
            logbook.append(record)
        monkeypatch.setattr(
            gmail_client, "service", lambda: FakeService(messages, FakeLabels(IDS))
        )
        args = argparse.Namespace(apply=apply, verify=verify)
        return load("undo_run")._run(args, WINDOW, config.LOG_PATH)

    return _run


def mailbox(**kwargs):
    return FakeMailbox({i: {"id": i, "labelIds": list(LABELLED)} for i in ("m1", "m2")}, **kwargs)


def reports():
    """Every report line, in order. One run writes at most one file."""
    return [
        json.loads(line)
        for path in sorted((config.DATA_DIR / "undo").glob("*.jsonl"))
        for line in path.read_text().splitlines()
    ]


# --- undo_run.py ------------------------------------------------------------------


def test_plan_only_reads_each_message_once_and_writes_nothing(run, slept):
    """Without this, a plan-only run could write labels or read unpaced."""
    box = mailbox()
    assert run(box) == 0
    assert [c["id"] for c in box.get_calls] == ["m1", "m2"]
    assert box.modify_calls == [] and reports() == []
    assert slept == [0.5] * 2


def test_each_message_is_finished_before_the_next_is_read(run, slept):
    """Q1: in separate passes, each write would use labels hours old. A clean
    verify needs each modify to come before its re-read (R2)."""
    box = mailbox()
    assert run(box, apply=True, verify=True) == 0

    assert [c["id"] for c in box.get_calls] == ["m1", "m1", "m2", "m2"]
    assert {c["format"] for c in box.get_calls} == {"minimal"}
    assert [c["id"] for c in box.modify_calls] == ["m1", "m2"]
    assert [(r["message_id"], r["outcome"]) for r in reports()] == [
        ("m1", "applied"), ("m1", "verified"), ("m2", "applied"), ("m2", "verified"),
    ]
    assert slept == [0.5] * (len(box.get_calls) + len(box.modify_calls))


def test_a_503_on_a_read_halts_before_the_next_message(run):
    """U3: an outage is not one message's fault, so undo must not go on."""
    box = mailbox(failing={"m1": FlakyRequest(http_error(503), failures=99)})
    with pytest.raises(gmail_client.GmailApiError) as raised:
        run(box, apply=True)
    assert raised.value.status == 503
    assert {c["id"] for c in box.get_calls} == {"m1"}
    assert box.modify_calls == []


@pytest.mark.parametrize("error, raises", [
    (http_error(400), gmail_client.GmailApiError),
    (gmail_client.NotAuthenticated("expired"), gmail_client.NotAuthenticated),
], ids=["400", "not authenticated"])
def test_a_failed_modify_is_reported_and_halts(run, error, raises):
    """U4, R7: every later modify would fail the same way, and the report line
    is the only record that this one may have been applied."""
    messages = FakeMessages(
        message={"id": "m", "labelIds": list(LABELLED)},
        modify_request=FlakyRequest(error, failures=99),
    )
    with pytest.raises(raises):
        run(messages, apply=True)

    assert [c["id"] for c in messages.modify_calls] == ["m1"]
    [line] = reports()
    assert (line["message_id"], line["outcome"]) == ("m1", "failed")
    assert set(line["removed"]) == {PROCESSED, RECEIPTS} and line["added"] == [INBOX]
    assert any("may be unknown" in text for text in line["detail"])


@pytest.mark.parametrize("status", [400, 404])
def test_a_message_fault_on_the_planning_read_goes_on_and_exits_1(run, status):
    """R6: one deleted message must not block undo, nor pass unnoticed."""
    box = mailbox(failing={"m1": FlakyRequest(http_error(status), failures=99)})
    assert run(box, apply=True) == 1
    assert [c["id"] for c in box.modify_calls] == ["m2"]
    assert [(r["message_id"], r["outcome"]) for r in reports()] == [
        ("m1", "failed"), ("m2", "applied"),
    ]


def test_a_mismatch_does_not_stop_the_next_message_and_exits_1(run):
    """R9: m1 had Needs Review before the agent, and the reader removed it, so
    it mismatches on every rerun. Stopping there would block undo for good."""
    box = mailbox()
    had_review = archived_receipt(message_id="m1", prior=(INBOX, "UNREAD", IDS[NEEDS_REVIEW]))
    assert run(box, apply=True, verify=True, rows=[had_review, archived_receipt(message_id="m2")]) == 1
    assert [(r["message_id"], r["outcome"]) for r in reports()] == [
        ("m1", "applied"), ("m1", "mismatch"), ("m2", "applied"), ("m2", "verified"),
    ]


def test_a_held_message_is_left_alone_and_exits_1(run):
    """Without this, undo could skip a message and still report a clean run."""
    box = mailbox()
    held = archived_receipt(message_id="m1", prior=(INBOX, IDS[RECEIPTS]))
    assert run(box, apply=True, rows=[held, archived_receipt(message_id="m2")]) == 1
    assert [c["id"] for c in box.modify_calls] == ["m2"]
    assert [(r["message_id"], r["outcome"]) for r in reports()] == [
        ("m1", "held"), ("m2", "applied"),
    ]


def test_an_orphan_is_printed_before_the_first_message_and_exits_1(run, capsys):
    """Without this, a labelled message with no log row could go unreported."""
    assert run(mailbox(hits=["m1", "m2", "m6"]), apply=True) == 1
    out = capsys.readouterr().out
    assert out.index("m6") < out.index("Applying.") < out.index("1/2")


def test_an_already_reverted_message_is_verified_without_a_modify(run):
    """Without this, a rerun after a halt could write again or skip its check."""
    box = FakeMailbox({i: {"id": i, "labelIds": [INBOX, "UNREAD"]} for i in ("m1", "m2")})
    assert run(box, apply=True, verify=True) == 0
    assert box.modify_calls == []
    assert [(r["message_id"], r["outcome"]) for r in reports()] == [
        ("m1", "already_reverted"), ("m1", "verified"),
        ("m2", "already_reverted"), ("m2", "verified"),
    ]


def test_apply_refuses_a_log_with_an_unreadable_row(run):
    """Without this, undo could miss the row it could not read."""
    config.LOG_PATH.write_text("not json\n")
    box = mailbox()
    assert run(box, apply=True) == 1
    assert box.get_calls == [] and box.modify_calls == []


def test_window_for_prints_every_piece_newest_first(load, tmp_path, capsys):
    """Without this, undoing a long run could leave out its older part."""
    log = tmp_path / "long.jsonl"
    for at in ("2026-11-01T10:00Z", "2026-11-02T20:00Z"):
        logbook.append(archived_receipt(at=at), log)

    assert load("undo_run")._print_window("r", log, log) == 0
    assert capsys.readouterr().out.splitlines() == [
        "Run these in order, newest first:",
        undo.undo_command("2026-11-02T10:00:00Z", "2026-11-02T20:00:01Z", str(log)),
        undo.undo_command("2026-11-01T10:00:00Z", "2026-11-02T10:00:00Z", str(log)),
    ]


# --- rehearse_undo.py -------------------------------------------------------------


def test_every_rehearsal_fixture_builds_its_log_row(load):
    """Finding 6: a row logbook refuses fails after its modify, leaving a
    labelled message with no row."""
    script = load("rehearse_undo")
    cfg = config.Config()
    fixtures = script._fixtures()
    assert [f.tag for f in fixtures] == [f"{script.TAG} M{n}" for n in (1, 2, 3, 4, 5, 7)]

    for fixture in fixtures:
        prior = (INBOX,) if fixture.in_inbox else ()
        chosen = script._decide(fixture, cfg)
        add, remove = decision.effective_change(chosen, prior)
        message = gmail_client.Message(
            id=fixture.tag, thread_id="t", sender="s", subject=fixture.tag,
            internal_date=dt.datetime(2026, 11, 3, tzinfo=dt.UTC),
            label_ids=prior, text_plain="", text_html="",
        )
        script._record(
            fixture, message, chosen, Action(add=add, remove=remove),
            labels_after=(), run_id="r", cfg=cfg,
        )
