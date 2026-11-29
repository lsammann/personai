"""The agent: one message through fetch, route, decide, write and log.

Gmail is faked at the service level (`tests/fakes.py`), so the real
`gmail_client.fetch` parsing and the real `modify_labels` checks run - a test
where the agent passed label names instead of ids would fail on
`modify_labels`' own refusal (step 7 decision Q9). The classifier's Ollama
half is monkeypatched; model quality is the eval set's question, not this
file's.
"""

from __future__ import annotations

import base64
import datetime as dt

import pytest
from google.auth.exceptions import RefreshError

from app import agent, classifier, gmail_client, logbook
from app.agent import Unavailable, classify_and_label
from app.categories import (
    ERROR,
    INBOX,
    NEEDS_REVIEW,
    PROCESSED,
    REFILED_QUERY,
    REQUIRED_LABELS,
    Category,
    argmax,
    label_for,
)
from app.classifier import Interpretation, NoCategoryLetter, OllamaError
from app.config import Config
from app.gmail_client import Forbidden, NotAuthenticated
from app.logbook import Action, Record
from tests.fakes import FakeMailbox, FakeMessages, FakeService, FlakyRequest, http_error

# name -> id, the shape label_ids() returns. INBOX is its own id, as in Gmail.
IDS = {
    name: (name if name == INBOX else f"Label_{n}")
    for n, name in enumerate(sorted(REQUIRED_LABELS), start=2)
}
RECEIPTS = label_for(Category.RECEIPTS)
TO_ACTION = label_for(Category.TO_ACTION)
BOOKINGS = label_for(Category.BOOKINGS)
PERSONAL = label_for(Category.PERSONAL)
PROMOTIONS = label_for(Category.PROMOTIONS)

SHOP = "Shop <orders@shop.example>"
ALLOWLIST = frozenset({"deals.example"})


def ids(*names: str) -> list[str]:
    return sorted(IDS[name] for name in names)


def payload(subject="Your order", sender=SHOP, labels=(INBOX, "UNREAD")) -> dict:
    """A messages.get response, as Gmail shapes it."""
    body = base64.urlsafe_b64encode(b"Thanks for your order.").decode()
    return {
        "id": "m1",
        "threadId": "t1",
        "labelIds": list(labels),
        "internalDate": "1762000000000",
        "payload": {
            "mimeType": "text/plain",
            "headers": [{"name": "From", "value": sender}, {"name": "Subject", "value": subject}],
            "body": {"data": body},
        },
    }


def distribution(winner: Category, p: float, **others: float) -> dict[Category, float]:
    """`winner` at p, any named others as given, the rest sharing what is left."""
    named = {Category[k]: v for k, v in others.items()}
    rest = (1.0 - p - sum(named.values())) / (len(Category) - 1 - len(named))
    return {c: p if c is winner else named.get(c, rest) for c in Category}


def interpretation(dist, missing=()) -> Interpretation:
    category = argmax(dist)
    return Interpretation(
        distribution=dist, category=category, confidence=dist[category],
        missing_letters=tuple(missing), retained_mass=0.97,
    )


class FakeClassify:
    """Answers each call from a script: an Interpretation, or an exception."""

    def __init__(self, *outcomes):
        self._outcomes = list(outcomes)
        self.calls: list[dict] = []

    def __call__(self, *args, **kwargs):
        self.calls.append({"args": args, **kwargs})
        outcome = self._outcomes.pop(0) if len(self._outcomes) > 1 else self._outcomes[0]
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


@pytest.fixture
def slept(monkeypatch) -> list[float]:
    """Every sleep, recorded instead of waited for. `time` is one module, so
    this also catches gmail_client's backoff."""
    waits: list[float] = []
    monkeypatch.setattr(agent.time, "sleep", waits.append)
    return waits


def run(monkeypatch, *, message=None, classify=None, dry_run=False,
        get_request=None, modify_request=None, ids_by_name=IDS):
    """One classify_and_label call. Returns (row, messages fake, classify fake)."""
    fake = classify or FakeClassify(interpretation(distribution(Category.RECEIPTS, 0.95)))
    monkeypatch.setattr(classifier, "classify_user_message", fake)
    messages = FakeMessages(
        message=message or payload(), get_request=get_request, modify_request=modify_request,
    )
    row = classify_and_label(
        FakeService(messages), "m1", cfg=Config(), ids_by_name=ids_by_name,
        allowlist=ALLOWLIST, run_id="20261104T100000-abc123", run_kind="manual",
        dry_run=dry_run,
    )
    return row, messages, fake


def logged() -> list[logbook.Record]:
    records, skipped = logbook.read_all()
    assert skipped == 0
    return records


# --- one test per row of the decision table, live and dry -------------------

RECEIPTS_95 = distribution(Category.RECEIPTS, 0.95)

DECISION_ROWS = {
    # name: (subject, sender, distribution, source, add, remove)
    "confident archive": ("Your order", SHOP, RECEIPTS_95, "model", (PROCESSED, RECEIPTS), (INBOX,)),
    "confident To Action": ("Bill due", SHOP, distribution(Category.TO_ACTION, 0.95),
                            "model", (PROCESSED, TO_ACTION), ()),
    "confident Bookings": ("Your stay", SHOP, distribution(Category.BOOKINGS, 0.95),
                           "model", (BOOKINGS, PROCESSED), ()),
    "needs review": ("Hmm", SHOP, distribution(Category.UPDATES, 0.55),
                     "model", (NEEDS_REVIEW, PROCESSED), ()),
    # Filed as Receipts, kept visible by p(To Action) at the floor.
    "To Action override": ("Order", SHOP, distribution(Category.RECEIPTS, 0.80, TO_ACTION=0.15),
                           "model", (PROCESSED, RECEIPTS), ()),
    "prefilter hit": ("50% off", "Deals <news@mail.deals.example>", RECEIPTS_95,
                      "prefilter", (PROCESSED, PROMOTIONS), (INBOX,)),
    "reply hit": ("Re: dinner", "Sam <sam@friend.example>", RECEIPTS_95,
                  "reply", (PERSONAL, PROCESSED), ()),
}


@pytest.mark.parametrize("dry_run", [False, True], ids=["live", "dry"])
@pytest.mark.parametrize("case", DECISION_ROWS, ids=list(DECISION_ROWS))
def test_each_decision_row_reaches_the_right_change(monkeypatch, case, dry_run):
    subject, sender, dist, source, add, remove = DECISION_ROWS[case]
    row, messages, _ = run(
        monkeypatch, message=payload(subject=subject, sender=sender),
        classify=FakeClassify(interpretation(dist)), dry_run=dry_run,
    )

    assert row.source == source
    assert sorted(row.action.add) == sorted(add)
    assert sorted(row.action.remove) == sorted(remove)
    assert row.error is None
    assert row.prior_labels == (INBOX, "UNREAD")
    if dry_run:
        assert messages.modify_calls == []
        assert row.labels_after is None and row.dry_run
    else:
        # One call, both sides, as ids.
        assert messages.modify_calls == [{
            "userId": "me", "id": "m1",
            "body": {"addLabelIds": ids(*add), "removeLabelIds": ids(*remove)},
        }]
        assert row.labels_after == ("Label_2", "Label_6")  # the fake's response
    assert logged() == [row]


def test_a_dry_run_row_equals_the_live_row_but_for_the_write(monkeypatch):
    live, _, _ = run(monkeypatch)
    dry, _, _ = run(monkeypatch, dry_run=True)
    differs = {"timestamp", "dry_run", "labels_after"}
    assert live.model_dump(exclude=differs) == dry.model_dump(exclude=differs)


def test_the_override_is_what_keeps_inbox(monkeypatch):
    """Without the floor the same argmax archives; with it, INBOX stays."""
    row, _, _ = run(monkeypatch, classify=FakeClassify(
        interpretation(distribution(Category.RECEIPTS, 0.80, TO_ACTION=0.15))))
    assert row.category is Category.RECEIPTS
    assert INBOX not in row.action.remove


# --- routing ------------------------------------------------------------------


def test_reply_beats_the_allowlist(monkeypatch):
    """A `Re:` from an allowlisted promotional domain stays visible."""
    row, _, classify = run(
        monkeypatch, message=payload(subject="Re: your question", sender="Help <help@deals.example>"),
    )
    assert row.source == "reply"
    assert INBOX not in row.action.remove
    assert classify.calls == []


@pytest.mark.parametrize("subject, sender", [
    ("Re: dinner", "Sam <sam@friend.example>"),
    ("50% off", "Deals <news@deals.example>"),
])
def test_rule_rows_record_only_what_was_used(monkeypatch, subject, sender):
    """Q10: no model was called and no threshold applied, so neither is
    recorded - a reply row carrying 0.8 would read as if one had been."""
    row, _, classify = run(monkeypatch, message=payload(subject=subject, sender=sender))
    assert classify.calls == []
    assert row.confidence is None and row.category is not None
    assert row.model is None and row.prompt_id is None and row.body_chars is None
    assert row.confidence_threshold is None and row.to_action_floor is None
    assert row.distribution == {} and row.retained_mass is None


def test_a_model_row_records_its_parameters(monkeypatch):
    row, _, classify = run(monkeypatch)
    cfg = Config()
    assert row.model == cfg.ollama_model
    assert row.prompt_id == classifier.DEFAULT_PROMPT_ID
    assert row.body_chars == cfg.body_chars
    assert row.confidence_threshold == cfg.confidence_threshold
    assert row.to_action_floor == cfg.to_action_floor
    assert row.distribution == RECEIPTS_95 and row.retained_mass == 0.97
    assert row.category is Category.RECEIPTS and row.confidence == 0.95
    call = classify.calls[0]
    assert call["model"] == cfg.ollama_model
    assert call["prompt_id"] == classifier.DEFAULT_PROMPT_ID
    assert call["timeout"] == agent.CLASSIFY_TIMEOUT


def test_missing_letters_are_noted(monkeypatch):
    row, _, _ = run(monkeypatch, classify=FakeClassify(interpretation(RECEIPTS_95, missing=("C", "F"))))
    assert row.note == "missing letters: C, F"


# --- the effective change -------------------------------------------------------


def test_an_already_archived_message_gets_no_inbox_remove(monkeypatch):
    """The A3 case: undo must never be told INBOX was removed when it was
    not, or it would put archived mail back in the inbox."""
    row, messages, _ = run(monkeypatch, message=payload(labels=("UNREAD",)))
    assert row.action.remove == ()
    assert messages.modify_calls[0]["body"]["removeLabelIds"] == []


def test_labels_the_agent_does_not_own_are_ignored(monkeypatch):
    row, messages, _ = run(monkeypatch, message=payload(labels=(INBOX, "STARRED", "Label_99")))
    assert sorted(row.action.add) == [PROCESSED, RECEIPTS]
    body = messages.modify_calls[0]["body"]
    assert "STARRED" not in body["removeLabelIds"] + body["addLabelIds"]


# --- terminal state (Q4) ----------------------------------------------------------


@pytest.mark.parametrize("label", [PROCESSED, ERROR])
def test_a_message_in_a_terminal_state_is_left_alone(monkeypatch, label):
    """No classification, no write, no row: labelling it would add a second
    category, or put Processed beside Error."""
    row, messages, classify = run(monkeypatch, message=payload(labels=(INBOX, IDS[label])))
    assert row is None
    assert classify.calls == [] and messages.modify_calls == []
    assert logged() == []


# --- failures: no labels, a row with an error and its fault (§2) ---------------


def _fetch(status):
    return {"get_request": FlakyRequest(http_error(status, "x"), failures=99)}


def _fetch_dropped():
    return {"get_request": FlakyRequest(TimeoutError("timed out"), failures=99)}


def _modify(status):
    return {"modify_request": FlakyRequest(http_error(status, "x"), failures=99)}


def _no_id():
    message = payload()
    del message["id"]
    return {"message": message}


def _build_raises(monkeypatch):
    def broken(*args, **kwargs):
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad byte")
    monkeypatch.setattr(classifier, "build_user_message", broken)
    return {}


FAULT_TABLE = {
    # name: (run() arguments, stage, fault, source, prior_labels set)
    "fetch 404": (lambda mp: _fetch(404), "fetch", "message", None, False),
    "fetch 400": (lambda mp: _fetch(400), "fetch", "message", None, False),
    "fetch 500": (lambda mp: _fetch(500), "fetch", "infrastructure", None, False),
    "fetch 429": (lambda mp: _fetch(429), "fetch", "infrastructure", None, False),
    "fetch 409": (lambda mp: _fetch(409), "fetch", "infrastructure", None, False),
    "fetch dropped": (lambda mp: _fetch_dropped(), "fetch", "infrastructure", None, False),
    "no id": (lambda mp: _no_id(), "extract", "message", None, True),
    "build raises": (_build_raises, "extract", "message", "model", True),
    "no letter": (lambda mp: {"classify": FakeClassify(NoCategoryLetter("prose"))},
                  "classify", "message", "model", True),
    "ollama down": (lambda mp: {"classify": FakeClassify(OllamaError("refused"))},
                    "classify", "infrastructure", "model", True),
    "modify 500": (lambda mp: _modify(500), "modify", "infrastructure", "model", True),
    "modify 400": (lambda mp: _modify(400), "modify", "infrastructure", "model", True),
}


@pytest.mark.parametrize("case", FAULT_TABLE, ids=list(FAULT_TABLE))
def test_each_failure_has_its_stage_and_fault(monkeypatch, slept, case):
    """A status or stage on the wrong side dead-letters on an outage or retries poison forever."""
    arguments, stage, fault, source, has_prior = FAULT_TABLE[case]
    kwargs = arguments(monkeypatch)
    if fault == "infrastructure":
        with pytest.raises(Unavailable) as raised:
            run(monkeypatch, **kwargs)
        row = raised.value.record
        assert str(raised.value) == row.error
    else:
        row, _, _ = run(monkeypatch, **kwargs)

    assert row.error.startswith(f"{stage}: ")
    assert row.fault == fault and row.source == source
    assert (row.prior_labels is not None) == has_prior
    assert row.action == Action() and row.labels_after is None
    assert row.category is None and row.distribution == {}
    assert logged() == [row]


def test_an_extract_failure_records_the_traceback(monkeypatch):
    row, _, _ = run(monkeypatch, **_no_id())
    assert row.error == "extract: KeyError: 'id'"
    assert "Traceback" in row.note and "parse_message" in row.note


def test_no_category_letter_is_not_retried(monkeypatch, slept):
    _, _, classify = run(monkeypatch, classify=FakeClassify(NoCategoryLetter("prose")))
    assert len(classify.calls) == 1 and slept == []


def test_ollama_error_is_tried_five_times_with_the_agreed_delays(monkeypatch, slept):
    classify = FakeClassify(OllamaError("refused"))
    with pytest.raises(Unavailable) as raised:
        run(monkeypatch, classify=classify)
    assert len(classify.calls) == 5
    assert slept == [2.0, 4.0, 8.0, 16.0]
    assert raised.value.record.note == "ollama retries: 4"


def test_ollama_recovering_mid_retry_labels_the_message(monkeypatch, slept):
    classify = FakeClassify(OllamaError("a"), OllamaError("b"), interpretation(RECEIPTS_95))
    row, messages, _ = run(monkeypatch, classify=classify)
    assert len(classify.calls) == 3 and slept == [2.0, 4.0]
    assert row.error is None and len(messages.modify_calls) == 1
    assert row.note == "ollama retries: 2"


def test_a_fetch_failure_neither_classifies_nor_modifies(monkeypatch):
    """A fetch failure that reached routing would classify an empty message."""
    row, messages, classify = run(monkeypatch, **_fetch(404))
    assert row.error.startswith("fetch: GmailApiError")
    assert row.sender == "" and row.subject == ""
    assert classify.calls == [] and messages.modify_calls == []


def test_a_modify_failure_notes_the_intended_change(monkeypatch, slept):
    """Q6: probably nothing was applied. If it was, the sweep finds an
    orphan, and the note says what it most likely received."""
    request = FlakyRequest(http_error(500, "backendError"), failures=99)
    with pytest.raises(Unavailable) as raised:
        run(monkeypatch, modify_request=request)
    assert request.attempts > 1  # _execute retried before giving up
    assert raised.value.record.note == f"intended: Receipts; +{PROCESSED} +{RECEIPTS} -INBOX"


@pytest.mark.parametrize("label", [PROCESSED, ERROR])
def test_a_terminal_message_that_cannot_be_parsed_is_left_alone(monkeypatch, label):
    """Q1: a redelivered poison message would be re-rowed and counted again."""
    message = payload(labels=(INBOX, IDS[label]))
    del message["id"]
    row, _, _ = run(monkeypatch, message=message)
    assert row is None and logged() == []


def test_the_model_reads_exactly_the_built_message(monkeypatch):
    """T2: the agent builds the model's input only through `build_user_message`."""
    _, _, classify = run(monkeypatch)
    cfg = Config()
    assert classify.calls[0]["args"] == (classifier.build_user_message(
        SHOP, "Your order", "Thanks for your order.", "", cfg.body_chars),)


def test_a_row_records_when_the_message_arrived_and_its_thread(monkeypatch):
    row, _, _ = run(monkeypatch)
    assert row.received == dt.datetime.fromtimestamp(1762000000, dt.UTC)
    assert row.thread_id == "t1"


def test_a_payload_without_a_date_or_thread_records_none(monkeypatch):
    """Without the mapping, every undated message would read as received in 1970."""
    message = payload()
    del message["internalDate"], message["threadId"]
    row, _, _ = run(monkeypatch, message=message)
    assert row.received is None and row.thread_id is None


def test_the_same_message_processed_twice_is_classified_once(monkeypatch):
    """ADR-0002: a second delivery by a broker would classify and write again."""
    classify = FakeClassify(interpretation(RECEIPTS_95))
    monkeypatch.setattr(classifier, "classify_user_message", classify)
    mailbox = FakeMailbox({"m1": payload()})
    kwargs = {"cfg": Config(), "ids_by_name": IDS, "allowlist": ALLOWLIST,
              "run_id": "r", "run_kind": "poll", "dry_run": False}

    first = classify_and_label(FakeService(mailbox), "m1", **kwargs)
    second = classify_and_label(FakeService(mailbox), "m1", **kwargs)

    assert first.error is None and second is None
    assert len(classify.calls) == 1 and len(mailbox.modify_calls) == 1
    assert logged() == [first]


# --- halts: propagated, no row ----------------------------------------------------


@pytest.mark.parametrize("error, where, expected", [
    (NotAuthenticated("reconnect"), "get", NotAuthenticated),
    # A rejected refresh mid-run surfaces as NotAuthenticated since Phase 4
    # step 2 (Q1); it still halts, with no row.
    (RefreshError("invalid_grant"), "get", NotAuthenticated),
    (RefreshError("invalid_grant"), "modify", NotAuthenticated),
    (http_error(403, "insufficientPermissions"), "get", Forbidden),
    (http_error(403, "insufficientPermissions"), "modify", Forbidden),
])
def test_mailbox_wide_errors_halt_the_run(monkeypatch, error, where, expected):
    request = FlakyRequest(error, failures=99)
    with pytest.raises(expected):
        run(monkeypatch, **{f"{where}_request": request})
    assert logged() == []


def test_a_bug_is_not_turned_into_a_failure_row(monkeypatch):
    """The test `except Exception` would fail (Q2)."""
    with pytest.raises(KeyError):
        run(monkeypatch, classify=FakeClassify(KeyError("bug")))
    assert logged() == []


# --- order and preconditions ------------------------------------------------------


class AssertsLogEmpty:
    """A modify that checks nothing has been logged yet when it runs."""

    def execute(self):
        assert logged() == [], "the row was written before the modify"
        return {"labelIds": ["Label_2"]}


def test_the_row_is_written_after_the_modify(monkeypatch):
    row, _, _ = run(monkeypatch, modify_request=AssertsLogEmpty())
    assert logged() == [row]


def test_a_map_missing_a_label_is_refused_before_any_call():
    short = {name: i for name, i in IDS.items() if name != NEEDS_REVIEW}
    messages = FakeMessages(message=payload())
    with pytest.raises(ValueError, match="Needs Review"):
        classify_and_label(
            FakeService(messages), "m1", cfg=Config(), ids_by_name=short,
            allowlist=ALLOWLIST, run_id="r", run_kind="manual", dry_run=False,
        )
    assert messages.get_calls == [] and logged() == []


# --- the run-level helpers (step 8) -------------------------------------------

def test_the_queue_is_received_mail_not_yet_terminal():
    from app.categories import RECEIVED_ONLY, UNPROCESSED_TERMS

    assert agent.queue_query() == f"{RECEIVED_ONLY} {UNPROCESSED_TERMS}"


def test_extra_terms_are_parenthesised_so_an_or_cannot_escape():
    """The grouping is explicit rather than left to Gmail's precedence
    between OR and the implicit AND, so whatever `--query` says is ANDed
    with the base terms as one unit."""
    query = agent.queue_query("newer_than:1d OR from:x@y.example")
    assert query.endswith(" (newer_than:1d OR from:x@y.example)")
    assert query.startswith(agent.queue_query())


@pytest.mark.parametrize("extra", [None, "", "   "])
def test_no_extra_terms_means_no_parentheses(extra):
    assert "(" not in agent.queue_query(extra)


@pytest.mark.parametrize("limit, live", [(1, True), (25, True), (300, False)])
def test_limits_within_the_rule_are_accepted(limit, live):
    agent.check_limit(limit, live=live)


@pytest.mark.parametrize("limit, live, message", [
    (0, False, "at least 1"),
    (-5, True, "at least 1"),
    (26, True, "at most 25"),
])
def test_limits_outside_the_rule_are_refused_saying_why(limit, live, message):
    with pytest.raises(ValueError, match=message):
        agent.check_limit(limit, live=live)


def test_the_live_cap_is_25():
    """§8. Changing it is Phase 4's deliberate diff, not a side effect."""
    assert agent.LIVE_LIMIT_CAP == 25


def test_preflight_classifies_the_fixed_email_with_the_run_timeout(monkeypatch):
    fake = FakeClassify(interpretation(RECEIPTS_95))
    monkeypatch.setattr(classifier, "classify", fake)
    seconds = agent.preflight(Config())
    assert seconds >= 0
    [call] = fake.calls
    assert call["args"] == agent.PREFLIGHT_EMAIL
    assert call["timeout"] == agent.CLASSIFY_TIMEOUT
    assert call["prompt_id"] == classifier.DEFAULT_PROMPT_ID


@pytest.mark.parametrize("error", [OllamaError("down"), NoCategoryLetter("no letter")])
def test_a_preflight_failure_propagates_untried_and_logs_nothing(monkeypatch, slept, error):
    """A run with the model down stops here: one try, no sleep, no row."""
    fake = FakeClassify(error)
    monkeypatch.setattr(classifier, "classify", fake)
    with pytest.raises(type(error)):
        agent.preflight(Config())
    assert len(fake.calls) == 1
    assert slept == []
    assert logged() == []


def test_the_tally_counts_each_kind_of_outcome(monkeypatch):
    tally = agent.RunTally()
    model_row, _, _ = run(monkeypatch)
    review_row, _, _ = run(monkeypatch, classify=FakeClassify(
        interpretation(distribution(Category.UPDATES, 0.55))))
    reply_row, _, _ = run(monkeypatch, message=payload(subject="Re: dinner"))
    failed_row, _, _ = run(monkeypatch, classify=FakeClassify(NoCategoryLetter("x")))

    for row, seconds in [(model_row, 2.0), (review_row, 3.0), (reply_row, 0.5),
                         (failed_row, 2.5), (None, 2.0)]:
        tally.add(row, seconds)

    assert (tally.messages, tally.classified, tally.skipped, tally.failures) == (5, 3, 1, 1)
    assert tally.by_source == {"model": 2, "reply": 1}
    assert tally.by_category == {Category.RECEIPTS: 1, Category.UPDATES: 1, Category.PERSONAL: 1}
    assert tally.needs_review == 1
    assert tally.per_minute == pytest.approx(60 * 5 / 10.0)


def test_an_empty_tally_has_no_rate():
    assert agent.RunTally().per_minute == 0.0


# --- dead_letter (§3) -----------------------------------------------------------


def dead_letter(svc, dry_run=False):
    return agent.dead_letter(svc, "m1", "3 message-fault failures", ids_by_name=IDS,
                             run_id="r", run_kind="backfill", dry_run=dry_run)


def test_a_live_dead_letter_adds_error_alone_and_keeps_inbox():
    """CLAUDE.md: Agent/Error alone, never beside Processed, and INBOX kept."""
    mailbox = FakeMailbox({"m1": payload()})
    row = dead_letter(FakeService(mailbox))

    assert [c["format"] for c in mailbox.get_calls] == ["minimal"]
    assert [c["body"] for c in mailbox.modify_calls] == [
        {"addLabelIds": [IDS[ERROR]], "removeLabelIds": []}]
    assert row.source == "dead_letter" and row.note == "3 message-fault failures"
    assert row.action == Action(add=(ERROR,))
    assert row.prior_labels == (INBOX, "UNREAD")
    assert row.labels_after == tuple(sorted((INBOX, "UNREAD", IDS[ERROR])))
    assert row.run_kind == "backfill" and logged() == [row]


def test_a_dry_dead_letter_logs_the_change_and_makes_none():
    mailbox = FakeMailbox({"m1": payload()})
    row = dead_letter(FakeService(mailbox), dry_run=True)
    assert mailbox.modify_calls == []
    assert row.action == Action(add=(ERROR,)) and row.labels_after is None
    assert logged() == [row]


@pytest.mark.parametrize("label", [PROCESSED, ERROR])
def test_a_terminal_message_is_not_dead_lettered(label):
    mailbox = FakeMailbox({"m1": payload(labels=(INBOX, IDS[label]))})
    assert dead_letter(FakeService(mailbox)) is None
    assert mailbox.modify_calls == [] and logged() == []


@pytest.mark.parametrize("status", [404, 400])
def test_a_message_fault_reading_labels_propagates_without_a_row(status):
    """R3: a 400 mapped to Unavailable would end every cycle at the limit."""
    mailbox = FakeMailbox({"m1": payload()},
                          failing={"m1": FlakyRequest(http_error(status), failures=99)})
    with pytest.raises(gmail_client.GmailApiError) as raised:
        dead_letter(FakeService(mailbox))
    assert not isinstance(raised.value, Forbidden) and raised.value.status == status
    assert mailbox.modify_calls == [] and logged() == []


def test_infrastructure_reading_labels_is_unavailable_without_a_row(slept):
    mailbox = FakeMailbox({"m1": payload()},
                          failing={"m1": FlakyRequest(http_error(500), failures=99)})
    with pytest.raises(Unavailable) as raised:
        dead_letter(FakeService(mailbox))
    assert raised.value.record is None
    assert mailbox.modify_calls == [] and logged() == []


def test_a_failed_dead_letter_modify_is_unavailable_without_a_row(slept):
    """Q2: a failure row here would reset E9's count with Agent/Error never applied."""
    messages = FakeMessages(message=payload(),
                            modify_request=FlakyRequest(http_error(500), failures=99))
    with pytest.raises(Unavailable) as raised:
        dead_letter(FakeService(messages))
    assert raised.value.record is None and logged() == []


@pytest.mark.parametrize("where", ["get", "modify"])
def test_a_forbidden_dead_letter_propagates(where):
    request = FlakyRequest(http_error(403, "insufficientPermissions"), failures=99)
    messages = FakeMessages(message=payload(), **{f"{where}_request": request})
    with pytest.raises(Forbidden):
        dead_letter(FakeService(messages))
    assert logged() == []


# --- reconcile_needs_review (§3, A6) ----------------------------------------------


def refiled(message_id, *labels):
    message = payload(labels=(IDS[NEEDS_REVIEW], IDS[PROCESSED], *labels))
    return message | {"id": message_id}


def nr_row(message_id="m1", *, run_id="nr-run", confidence=0.55, dry_run=False,
           add=(NEEDS_REVIEW, PROCESSED), error=None, at="2026-11-20T10:00Z"):
    """A model row for `message_id`, by default the one that sent it to review."""
    failed = error is not None
    return Record(
        timestamp=dt.datetime.fromisoformat(at), run_id=run_id, run_kind="backfill",
        message_id=message_id, source="model", dry_run=dry_run,
        sender=SHOP, subject="Hmm", received=dt.datetime(2024, 3, 5, tzinfo=dt.UTC),
        thread_id="t9",
        category=None if failed else Category.UPDATES,
        confidence=None if failed else confidence,
        action=Action() if failed else Action(add=add),
        prior_labels=(INBOX,), error=error, fault="message" if failed else None,
    )


def reconcile(mailbox, dry_run=False):
    return agent.reconcile_needs_review(FakeService(mailbox), ids_by_name=IDS,
                                        run_id="poll-run", dry_run=dry_run)


def test_no_re_files_reads_nothing_else(monkeypatch):
    """The normal case, every minute: one search, and the log is never read."""
    def unread():
        raise AssertionError("the log was read")
    monkeypatch.setattr(logbook, "read_all", unread)
    mailbox = FakeMailbox({})
    assert reconcile(mailbox) == ([], [])
    assert [c["q"] for c in mailbox.list_calls] == [REFILED_QUERY]
    assert mailbox.get_calls == []


def test_a_re_file_removes_only_needs_review_and_records_the_correction():
    logbook.append(nr_row())
    mailbox = FakeMailbox({"m1": refiled("m1", IDS[RECEIPTS])}, hits=["m1"])
    rows, ambiguous = reconcile(mailbox)

    assert ambiguous == []
    assert [c["body"] for c in mailbox.modify_calls] == [
        {"addLabelIds": [], "removeLabelIds": [IDS[NEEDS_REVIEW]]}]
    [row] = rows
    assert (row.source, row.run_kind, row.run_id) == ("correction", "poll", "poll-run")
    assert row.category is Category.RECEIPTS
    assert (row.original_category, row.original_confidence, row.original_run_id) == (
        Category.UPDATES, 0.55, "nr-run")
    assert (row.sender, row.subject, row.thread_id) == (SHOP, "Hmm", "t9")
    assert row.received == dt.datetime(2024, 3, 5, tzinfo=dt.UTC)
    assert row.action == Action(remove=(NEEDS_REVIEW,))
    assert row.prior_labels == (IDS[NEEDS_REVIEW], IDS[PROCESSED], IDS[RECEIPTS])
    assert row.labels_after == tuple(sorted((IDS[PROCESSED], IDS[RECEIPTS])))
    assert row.note is None
    assert logged()[-1] == row


def test_the_original_is_the_newest_live_row_that_sent_it_to_review():
    """T6: a dry or confident row is not what the human overrode."""
    for record in [
        nr_row(run_id="older", at="2026-11-01T10:00Z"),
        nr_row(run_id="newest", confidence=0.61, at="2026-11-10T10:00Z"),
        nr_row(run_id="dry", dry_run=True, at="2026-11-11T10:00Z"),
        nr_row(run_id="confident", confidence=0.95, add=(PROCESSED, RECEIPTS),
               at="2026-11-13T10:00Z"),
        nr_row("other", run_id="other-message", at="2026-11-14T10:00Z"),
    ]:
        logbook.append(record)
    mailbox = FakeMailbox({"m1": refiled("m1", IDS[RECEIPTS])}, hits=["m1"])
    [row], _ = reconcile(mailbox)
    assert row.original_run_id == "newest" and row.original_confidence == 0.61


def test_a_re_file_with_no_original_is_still_recorded():
    mailbox = FakeMailbox({"m1": refiled("m1", IDS[RECEIPTS])}, hits=["m1"])
    [row], _ = reconcile(mailbox)
    assert row.note == "no model row found"
    assert row.original_category is None and row.original_run_id is None
    assert row.category is Category.RECEIPTS


def test_two_category_labels_are_ambiguous_and_left_alone():
    mailbox = FakeMailbox({"m1": refiled("m1", IDS[RECEIPTS], IDS[TO_ACTION])}, hits=["m1"])
    assert reconcile(mailbox) == ([], ["m1"])
    assert mailbox.modify_calls == [] and logged() == []


@pytest.mark.parametrize("message", [
    payload(labels=(IDS[PROCESSED], IDS[RECEIPTS])),          # Needs Review already gone
    payload(labels=(IDS[NEEDS_REVIEW], IDS[PROCESSED])),      # category removed again
], ids=["needs-review-gone", "category-gone"])
def test_a_message_changed_since_the_search_is_skipped(message):
    mailbox = FakeMailbox({"m1": message}, hits=["m1"])
    assert reconcile(mailbox) == ([], [])
    assert mailbox.modify_calls == [] and logged() == []


@pytest.mark.parametrize("status", [404, 400])
def test_a_message_gone_or_refused_is_skipped_and_the_rest_reconciled(status):
    """C1: one re-file that 400s would otherwise end every poll cycle."""
    mailbox = FakeMailbox({"m2": refiled("m2", IDS[RECEIPTS])}, hits=["m1", "m2"],
                          failing={"m1": FlakyRequest(http_error(status), failures=99)})
    rows, ambiguous = reconcile(mailbox)
    assert [r.message_id for r in rows] == ["m2"] and ambiguous == []


def test_a_failure_partway_is_unavailable_and_keeps_earlier_rows(slept):
    mailbox = FakeMailbox(
        {"m1": refiled("m1", IDS[RECEIPTS]), "m2": refiled("m2", IDS[RECEIPTS])},
        hits=["m1", "m2"], failing={"m2": FlakyRequest(http_error(500), failures=99)},
    )
    with pytest.raises(Unavailable) as raised:
        reconcile(mailbox)
    assert raised.value.record is None
    assert [r.message_id for r in logged()] == ["m1"]


def test_a_dry_reconciliation_logs_the_correction_and_makes_no_change():
    """T8, like every writer: the row says what a live cycle would do."""
    mailbox = FakeMailbox({"m1": refiled("m1", IDS[RECEIPTS])}, hits=["m1"])
    [row], _ = reconcile(mailbox, dry_run=True)
    assert mailbox.modify_calls == []
    assert row.dry_run and row.labels_after is None
    assert row.action == Action(remove=(NEEDS_REVIEW,))
