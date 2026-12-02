"""Gmail access: the MIME walk, pagination, label lookup and creation.

What may reach the API, and from where, is tested in `test_write_guard.py`.

The walk is pure - it takes the payload dict - so the three real tree shapes
are tested directly. Only the API calls need a fake service, and it is a hand
written one rather than a Mock: the chain under test is
`svc.users().messages().list(...).execute()`, and a Mock would happily answer
any chain at all, including a wrong one.

The fakes live in `tests/fakes.py`, shared with `test_agent.py`.

Tree shapes are taken from real mail; see the module docstring of
`app/gmail_client.py` and `docs/BACKLOG.md` -> Body structure.
"""

from __future__ import annotations

import base64
import datetime as dt
import errno
import http.client
import os
import socket
import ssl

import httplib2
import pytest
from google.auth.exceptions import RefreshError, TransportError
from google.oauth2.credentials import Credentials
from googleapiclient.errors import HttpError

from app import gmail_client
from app.gmail_client import (
    Forbidden,
    GmailApiError,
    Message,
    MissingLabels,
    NotAuthenticated,
    all_labels,
    collect_text_parts,
    count,
    create_label,
    fetch,
    fetch_raw,
    header,
    label_ids,
    labels_of,
    modify_labels,
    parse_message,
    search_ids,
)
from tests.fakes import (
    FakeLabels,
    FakeMessages,
    FakeService,
    FlakyRequest,
    http_error,
)


def encode(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode()


def leaf(mime: str, text: str) -> dict:
    return {"mimeType": mime, "body": {"size": len(text), "data": encode(text)}}


def attachment(mime: str, filename: str, size: int) -> dict:
    """An attachment part: a size and an attachmentId, but no data."""
    return {
        "mimeType": mime,
        "filename": filename,
        "body": {"size": size, "attachmentId": "ANGjdJ_xyz"},
    }


def container(mime: str, *parts: dict) -> dict:
    return {"mimeType": mime, "body": {"size": 0}, "parts": list(parts)}


# --- the MIME walk, over the three real shapes ----------------------------


def test_a_bare_text_html_root_is_a_leaf_not_a_container():
    """23% of this mailbox. `payload` IS the text part - there are no `parts`,
    so anything assuming a container finds nothing."""
    found = collect_text_parts(leaf("text/html", "<p>Hello</p>"))
    assert found == {"text/html": "<p>Hello</p>"}


def test_multipart_alternative_yields_both_representations():
    payload = container(
        "multipart/alternative",
        leaf("text/plain", "plain version"),
        leaf("text/html", "<p>html version</p>"),
    )
    assert collect_text_parts(payload) == {
        "text/plain": "plain version",
        "text/html": "<p>html version</p>",
    }


def test_text_is_found_two_levels_down_beside_attachments():
    """The invoice shape: mixed[ alternative[ plain, html ], pdf, png ].

    The text sits in a sibling branch to the attachments, so a walk that stops
    at the first level, or that assumes parts[0] holds text, finds nothing.
    """
    payload = container(
        "multipart/mixed",
        container(
            "multipart/alternative",
            leaf("text/plain", "Invoice INV125960 attached"),
            leaf("text/html", "<p>Invoice INV125960 attached</p>"),
        ),
        attachment("application/pdf", "INV125960.pdf", 80_629),
        attachment("image/png", "logo.png", 56_795),
    )
    found = collect_text_parts(payload)
    assert found["text/plain"] == "Invoice INV125960 attached"
    assert "application/pdf" not in found
    assert "image/png" not in found


def test_attachments_are_never_decoded_so_nothing_binary_enters_the_app():
    """Gmail returns an attachmentId rather than data; retrieving it needs a
    second call this module never makes. A known blind spot on PDF-only bills,
    recorded in DESIGN.md rather than worked around."""
    payload = container(
        "multipart/mixed", attachment("application/pdf", "bill.pdf", 612_973)
    )
    assert collect_text_parts(payload) == {}


def test_the_longest_text_part_wins_among_this_message_s_own_parts():
    """Tie-break when one message emits several text parts of the same type.

    An earlier version of this test claimed the shape below was forwarded mail
    and that taking the nested part was therefore right. That was wrong twice
    over: a forward "as attachment" nests under `message/rfc822`, which is now
    not descended into at all, and the claim had never been measured. It
    occurs in 0 of 250 sampled messages. What remains here is the plain
    tie-break, which is all this rule was ever really doing.
    """
    payload = container(
        "multipart/mixed",
        leaf("text/plain", "See below."),
        container(
            "multipart/alternative",
            leaf("text/plain", "A considerably longer part of the same message."),
        ),
    )
    found = collect_text_parts(payload)
    assert found["text/plain"] == "A considerably longer part of the same message."


def test_an_attached_message_is_appended_after_the_covering_note():
    """A forward "as attachment" reads note first, forwarded content after.

    Order is the whole point: truncation cuts from the start, so the human's
    note survives any body_chars setting and the forwarded content fills what
    is left. A friend forwarding a promotion stays Personal; a friend
    forwarding an invoice still has "invoice" and "due" within reach.
    """
    payload = container(
        "multipart/mixed",
        leaf("text/plain", "FYI you might want to pay this"),
        container(
            "message/rfc822",
            container(
                "multipart/alternative",
                leaf("text/plain", "Invoice 4471. Amount due 87.42 by 15 October."),
                leaf("text/html", "<p>Invoice 4471</p>"),
            ),
        ),
    )
    found = collect_text_parts(payload)

    assert found["text/plain"].startswith("FYI you might want to pay this")
    assert "Amount due 87.42" in found["text/plain"]
    assert gmail_client.FORWARD_SEPARATOR in found["text/plain"]
    # The nested HTML has no outer counterpart, so it stands alone rather than
    # being prefixed by an empty note and a stray divider.
    assert found["text/html"] == "<p>Invoice 4471</p>"


def test_the_covering_note_leads_even_when_the_attachment_comes_first():
    """Two passes rather than one: part order must not decide what truncation
    keeps."""
    payload = container(
        "multipart/mixed",
        container(
            "message/rfc822",
            leaf("text/plain", "The forwarded original."),
        ),
        leaf("text/plain", "FYI"),
    )
    assert collect_text_parts(payload)["text/plain"].startswith("FYI")


def test_a_message_nested_two_deep_is_not_unwrapped_further():
    """A forward inside a forward is cargo within cargo; one level mirrors what
    inline forwarding produces."""
    payload = container(
        "multipart/mixed",
        leaf("text/plain", "note"),
        container(
            "message/rfc822",
            container(
                "multipart/mixed",
                leaf("text/plain", "first forward"),
                container("message/rfc822", leaf("text/plain", "second forward")),
            ),
        ),
    )
    text = collect_text_parts(payload)["text/plain"]
    assert "first forward" in text
    assert "second forward" not in text


def test_a_text_part_carrying_no_data_is_skipped():
    payload = container("multipart/alternative", {"mimeType": "text/plain", "body": {}})
    assert collect_text_parts(payload) == {}


def test_malformed_charset_costs_one_character_not_a_classification():
    payload = {
        "mimeType": "text/plain",
        "body": {"data": base64.urlsafe_b64encode(b"caf\xff").decode()},
    }
    assert collect_text_parts(payload)["text/plain"].startswith("caf")


# --- headers and dates ----------------------------------------------------


def test_header_lookup_is_case_insensitive():
    payload = {"headers": [{"name": "FROM", "value": "a@b.com"}]}
    assert header(payload, "From") == "a@b.com"


def test_a_missing_header_is_empty_not_an_error():
    assert header({"headers": []}, "Subject") == ""
    assert header({}, "Subject") == ""


def test_internal_date_converts_epoch_milliseconds_to_utc():
    """internalDate, not the Date: header - the header is the sender's clock
    and is occasionally years wrong, and the eval frame is date-scoped."""
    when = gmail_client._internal_date({"internalDate": "1757462400000"})
    assert when.tzinfo is dt.UTC
    assert when == dt.datetime.fromtimestamp(1757462400, dt.UTC)


def test_a_missing_internal_date_does_not_raise():
    assert gmail_client._internal_date({}) == dt.datetime.fromtimestamp(0, dt.UTC)


# --- the API calls, against a hand-written fake ---------------------------


def test_search_ids_paginates_to_the_end():
    messages = FakeMessages(
        pages=[
            {"messages": [{"id": "a"}, {"id": "b"}], "nextPageToken": "t1"},
            {"messages": [{"id": "c"}]},
        ]
    )
    assert search_ids(FakeService(messages), "in:inbox") == ["a", "b", "c"]
    assert messages.list_calls[1]["pageToken"] == "t1"


def test_search_ids_stops_at_the_limit_without_fetching_another_page():
    messages = FakeMessages(
        pages=[{"messages": [{"id": "a"}, {"id": "b"}], "nextPageToken": "t1"}]
    )
    assert search_ids(FakeService(messages), "q", limit=2) == ["a", "b"]
    assert len(messages.list_calls) == 1


def test_search_ids_never_requests_more_than_the_limit():
    messages = FakeMessages(pages=[{"messages": [{"id": "a"}]}])
    search_ids(FakeService(messages), "q", limit=3)
    assert messages.list_calls[0]["maxResults"] == 3


def test_count_is_exact_pagination_not_an_estimate():
    """resultSizeEstimate drifts by hundreds at this scale, and the stratum
    weights are N_h/n_h - an estimated numerator would put a systematic error
    straight into the headline accuracy figure."""
    messages = FakeMessages(
        pages=[
            {"messages": [{"id": "a"}, {"id": "b"}], "nextPageToken": "t1",
             "resultSizeEstimate": 900},
            {"messages": [{"id": "c"}], "resultSizeEstimate": 900},
        ]
    )
    assert count(FakeService(messages), "q") == 3


def test_fetch_assembles_a_message_with_both_text_parts_and_no_preference():
    payload = container(
        "multipart/alternative",
        leaf("text/plain", "plain body"),
        leaf("text/html", "<p>html body</p>"),
    )
    payload["headers"] = [
        {"name": "From", "value": "billing@octopus.energy"},
        {"name": "Subject", "value": "Your bill"},
    ]
    messages = FakeMessages(
        message={
            "id": "m1",
            "threadId": "t1",
            "labelIds": ["INBOX", "UNREAD"],
            "internalDate": "1757462400000",
            "payload": payload,
        }
    )
    message = fetch(FakeService(messages), "m1")

    assert isinstance(message, Message)
    assert message.sender == "billing@octopus.energy"
    assert message.subject == "Your bill"
    assert message.text_plain == "plain body"
    assert message.text_html == "<p>html body</p>"
    assert message.label_ids == ("INBOX", "UNREAD")
    assert messages.get_calls[0]["format"] == "full"


def full_response() -> dict:
    payload = container(
        "multipart/alternative",
        leaf("text/plain", "plain body"),
        leaf("text/html", "<p>html body</p>"),
    )
    payload["headers"] = [
        {"name": "From", "value": "billing@octopus.energy"},
        {"name": "Subject", "value": "Your bill"},
    ]
    return {
        "id": "m1",
        "threadId": "t1",
        "labelIds": ["INBOX", "UNREAD"],
        "internalDate": "1757462400000",
        "payload": payload,
    }


def test_parse_message_needs_no_service_at_all():
    """Pure, so the agent can count an exception raised here as the
    message's own failure and never as a network one (Phase 4, A10 and E6)."""
    message = parse_message(full_response())

    assert message == Message(
        id="m1",
        thread_id="t1",
        sender="billing@octopus.energy",
        subject="Your bill",
        internal_date=dt.datetime(2025, 9, 10, tzinfo=dt.UTC),
        text_plain="plain body",
        text_html="<p>html body</p>",
        label_ids=("INBOX", "UNREAD"),
    )


def test_parse_message_refuses_a_response_without_an_id():
    """Step 2 Q2: a made-up id is the one a modify would then be sent to."""
    response = full_response()
    del response["id"]
    with pytest.raises(KeyError):
        parse_message(response)


def test_fetch_is_parse_message_over_fetch_raw():
    service = FakeService(FakeMessages(message=full_response()))
    assert fetch(service, "m1") == parse_message(fetch_raw(service, "m1"))


def test_labels_of_asks_for_no_body_and_returns_the_ids():
    messages = FakeMessages(message={"id": "m1", "labelIds": ["INBOX", "Label_2"]})

    assert labels_of(FakeService(messages), "m1") == ("INBOX", "Label_2")
    assert messages.get_calls == [{"userId": "me", "id": "m1", "format": "minimal"}]


def test_labels_of_a_message_with_no_labels_is_empty():
    assert labels_of(FakeService(FakeMessages(message={"id": "m1"})), "m1") == ()


def test_service_without_credentials_raises_rather_than_returning_none(monkeypatch):
    """Distinct from a transient error: an expired refresh token fails
    identically on every retry and needs a human to re-consent."""
    monkeypatch.setattr(gmail_client.auth, "load_credentials", lambda: None)
    with pytest.raises(NotAuthenticated):
        gmail_client.service()


# --- transient failures ---------------------------------------------------


@pytest.fixture(autouse=True)
def no_real_sleeping(monkeypatch):
    """Backoff sleeps are real seconds; the tests should not spend them."""
    monkeypatch.setattr(gmail_client.time, "sleep", lambda _: None)


def test_a_rate_limited_request_is_retried_until_it_succeeds():
    """Measured, not hypothetical: a 400-message sweep died at 150 with this.

    `messages.get` costs 5 quota units, so a 200-message labelling session
    trips the per-minute limit during normal operation.
    """
    request = FlakyRequest(http_error(403, "rateLimitExceeded"), failures=3)
    assert gmail_client._execute(request) == {"messages": []}
    assert request.attempts == 4


@pytest.mark.parametrize("status", [429, 500, 503])
def test_transient_statuses_are_retried(status):
    request = FlakyRequest(http_error(status, "backendError"), failures=1)
    gmail_client._execute(request)
    assert request.attempts == 2


def test_a_permission_403_is_never_retried():
    """The one that matters for this project.

    Gmail returns 403 both for "too fast" and for "your token lacks that
    permission" - and the second is exactly what the gmail.readonly scope
    produces if a write ever slips in. Retrying it would burn a minute and then
    report a rate-limit problem that was really a scope violation.
    """
    request = FlakyRequest(http_error(403, "insufficientPermissions"), failures=1)
    with pytest.raises(Forbidden):
        gmail_client._execute(request)
    assert request.attempts == 1


def test_a_404_is_never_retried():
    request = FlakyRequest(http_error(404, "notFound"), failures=1)
    with pytest.raises(GmailApiError):
        gmail_client._execute(request)
    assert request.attempts == 1


def test_a_final_http_error_is_raised_as_gmail_api_error_with_its_status():
    """Phase 3 step 7 (Q2): callers outside this module may not import
    googleapiclient, so they could not otherwise tell a Gmail failure from a
    bug of their own. The original stays reachable as the cause."""
    request = FlakyRequest(http_error(404, "notFound"), failures=1)
    with pytest.raises(GmailApiError) as raised:
        gmail_client._execute(request)
    assert raised.value.status == 404
    assert not isinstance(raised.value, Forbidden)
    assert isinstance(raised.value.__cause__, HttpError)


def test_a_rate_limit_403_that_outlasts_the_backoff_is_forbidden():
    """Every 403 is about the account, not one message, so a rate limit
    still in force after every attempt halts a run the same way a missing
    permission does."""
    request = FlakyRequest(http_error(403, "rateLimitExceeded"), failures=99)
    with pytest.raises(Forbidden) as raised:
        gmail_client._execute(request)
    assert raised.value.status == 403
    assert request.attempts == gmail_client.MAX_ATTEMPTS


def test_throttle_paces_a_sweep_and_is_opt_in(monkeypatch):
    """Backoff reacts after the quota is spent; only pacing avoids spending it.

    Opt-in because the labelling CLI fetches one message per human decision,
    roughly every thirty seconds - making that sleep would be pure loss.
    """
    slept: list[float] = []
    monkeypatch.setattr(gmail_client.time, "sleep", slept.append)

    wait = gmail_client.throttle(0.4)
    wait()
    wait()
    gmail_client.throttle(0)()  # zero means no call at all, not sleep(0)

    assert slept == [0.4, 0.4]


def test_retries_are_bounded_and_the_error_survives():
    request = FlakyRequest(http_error(429, "rateLimitExceeded"), failures=99)
    with pytest.raises(GmailApiError) as raised:
        gmail_client._execute(request)
    assert request.attempts == gmail_client.MAX_ATTEMPTS
    assert raised.value.status == 429


def test_backoff_doubles_and_is_capped(monkeypatch):
    slept: list[float] = []
    monkeypatch.setattr(gmail_client.time, "sleep", slept.append)
    monkeypatch.setattr(gmail_client.random, "uniform", lambda _, high: high)

    request = FlakyRequest(http_error(429, "rateLimitExceeded"), failures=99)
    with pytest.raises(GmailApiError):
        gmail_client._execute(request)

    assert slept == [1.0, 2.0, 4.0, 8.0, 16.0, 32.0]
    assert max(slept) <= gmail_client.BACKOFF_CAP


def test_jitter_is_equal_not_full_so_retries_span_the_window(monkeypatch):
    """The distinction that made backoff useless the first time.

    Full jitter draws from [0, delay), halving the expected wait - six such
    attempts averaged ~31s and a real sweep exhausted them without the quota
    window reopening. Equal jitter keeps half the delay as a floor, so the
    worst case is never near zero, while the random half still stops
    concurrent callers retrying in lockstep.
    """
    slept: list[float] = []
    monkeypatch.setattr(gmail_client.time, "sleep", slept.append)
    monkeypatch.setattr(gmail_client.random, "uniform", lambda low, _: low)

    request = FlakyRequest(http_error(429, "rateLimitExceeded"), failures=99)
    with pytest.raises(GmailApiError):
        gmail_client._execute(request)

    # Even with the jitter drawing its minimum, every wait is half the delay.
    assert slept == [0.5, 1.0, 2.0, 4.0, 8.0, 16.0]
    assert sum(slept) > 30


# --- transport and auth failures (Phase 4 step 2) -------------------------


def oserror(code: int) -> OSError:
    """An OSError as the socket layer raises it: errno first, so Python picks
    the subclass (ConnectionResetError for ECONNRESET) or, for the
    unreachable errnos, none at all."""
    return OSError(code, os.strerror(code))


# (error, transient?). Both directions in one table, so widening a rule
# fails a negative row instead of passing silently (step 2 review, finding 10).
TRANSPORT_CASES = [
    # Transient: retried, then GmailApiError(status=None).
    (TimeoutError("timed out"), True),
    (oserror(errno.ECONNRESET), True),
    (oserror(errno.ECONNREFUSED), True),
    (oserror(errno.ENETUNREACH), True),  # the wifi drop: a PLAIN OSError
    (oserror(errno.EHOSTUNREACH), True),
    (oserror(errno.ENETDOWN), True),
    (ssl.SSLEOFError("EOF occurred in violation of protocol"), True),
    (socket.gaierror(socket.EAI_NONAME, "Name or service not known"), True),
    (httplib2.ServerNotFoundError("Unable to find the server"), True),
    (http.client.IncompleteRead(b"partial"), True),
    (http.client.BadStatusLine("garbage"), True),
    (http.client.RemoteDisconnected("closed without response"), True),
    (http.client.CannotSendRequest(), True),  # an ImproperConnectionState
    # A refresh's network failure, wrapped by google_auth_httplib2.
    (TransportError(httplib2.ServerNotFoundError("token host")), True),
    (TransportError(http.client.RemoteDisconnected("closed")), True),
    # Not transient: a bug or a misconfiguration, raised untouched.
    (FileNotFoundError(errno.ENOENT, "no CA bundle"), False),
    (PermissionError(errno.EACCES, "denied"), False),
    (oserror(errno.EINVAL), False),
    (ssl.SSLCertVerificationError("certificate verify failed"), False),
    (httplib2.RedirectLimit("too many redirects", None, None), False),
    (httplib2.RelativeURIError("Only absolute URIs are allowed"), False),
    (http.client.InvalidURL("bad url"), False),
    (http.client.LineTooLong("header line"), False),
    # The same, wrapped during a refresh (finding 1).
    (TransportError(httplib2.RelativeURIError("bad token_uri")), False),
    (TransportError(http.client.InvalidURL("bad token_uri")), False),
    (TransportError("a message, not an exception"), False),
    (TransportError(), False),
]
TRANSIENT = [error for error, transient in TRANSPORT_CASES if transient]
NOT_TRANSIENT = [error for error, transient in TRANSPORT_CASES if not transient]


def case_id(error: BaseException) -> str:
    cause = error.args[0] if isinstance(error, TransportError) and error.args else None
    name = type(error).__name__
    if isinstance(cause, BaseException):
        return f"{name}({type(cause).__name__})"
    if isinstance(error, OSError) and error.errno and type(error) is OSError:
        return f"OSError({errno.errorcode[error.errno]})"
    return name


@pytest.mark.parametrize("error, transient", TRANSPORT_CASES,
                         ids=[case_id(e) for e, _ in TRANSPORT_CASES])
def test_transient_judges_each_case(error, transient):
    assert gmail_client._transient(error) is transient


def test_every_transient_rule_has_a_positive_case_and_every_family_a_negative():
    """A type or errno added without a case fails here. With the negative
    rows above, so does widening a rule to a whole family."""
    for kind in gmail_client.TRANSIENT_TYPES:
        assert any(isinstance(error, kind) for error in TRANSIENT), kind
    for code in gmail_client.UNREACHABLE_ERRNOS:
        assert any(type(e) is OSError and e.errno == code for e in TRANSIENT), code
    for family in gmail_client.TRANSPORT_FAMILIES:
        assert any(isinstance(error, family) for error in NOT_TRANSIENT), family


@pytest.mark.parametrize("error", TRANSIENT, ids=case_id)
def test_a_transient_failure_is_retried_until_it_succeeds(error):
    request = FlakyRequest(error, failures=2)
    assert gmail_client._execute(request) == {"messages": []}
    assert request.attempts == 3


@pytest.mark.parametrize("error", [TimeoutError("timed out"), oserror(errno.ENETUNREACH)],
                         ids=case_id)
def test_a_transient_failure_that_outlasts_the_backoff_has_no_status(error):
    """status=None is what the agent will read as infrastructure (step 4):
    the run or cycle ends and the message is not blamed."""
    request = FlakyRequest(error, failures=99)
    with pytest.raises(GmailApiError) as raised:
        gmail_client._execute(request)

    assert request.attempts == gmail_client.MAX_ATTEMPTS
    assert raised.value.status is None
    assert not isinstance(raised.value, Forbidden)
    assert raised.value.__cause__ is error
    assert str(raised.value).startswith(type(error).__name__)


@pytest.mark.parametrize("error", NOT_TRANSIENT, ids=case_id)
def test_a_failure_that_is_not_transient_propagates_untouched_at_once(error):
    """Findings 8 and 9: retrying these and calling them infrastructure
    would hide a bug or a misconfiguration behind an outage."""
    request = FlakyRequest(error, failures=1)
    with pytest.raises(type(error)) as raised:
        gmail_client._execute(request)

    assert raised.value is error
    assert request.attempts == 1


def test_a_rejected_refresh_is_not_authenticated_at_once():
    """An expired or revoked refresh token (`invalid_grant`, seen live on
    2026-11-24) fails the same way every time. Retrying it would spend a
    minute and then report an outage that needs a re-consent."""
    error = RefreshError("invalid_grant: Token has been expired or revoked.")
    request = FlakyRequest(error, failures=99)
    with pytest.raises(NotAuthenticated) as raised:
        gmail_client._execute(request)

    assert request.attempts == 1
    assert raised.value.__cause__ is error


def test_a_retryable_refresh_failure_is_an_outage_at_once():
    """google-auth has already retried it; a second round of retries here
    would multiply the token requests (finding 7). Infrastructure, not
    re-consent: from step 4 the cycle ends and the next one tries again."""
    error = RefreshError("server_error: try again later", retryable=True)
    request = FlakyRequest(error, failures=99)
    with pytest.raises(GmailApiError) as raised:
        gmail_client._execute(request)

    assert request.attempts == 1
    assert raised.value.status is None
    assert raised.value.__cause__ is error


def test_not_authenticated_is_not_a_gmail_api_error():
    """The agent catches GmailApiError into a failure row per message. An
    expired token must get past that and stop the process."""
    assert not issubclass(NotAuthenticated, GmailApiError)


def test_transport_retries_are_counted_and_use_the_same_backoff(monkeypatch):
    slept: list[float] = []
    monkeypatch.setattr(gmail_client.time, "sleep", slept.append)
    monkeypatch.setattr(gmail_client.random, "uniform", lambda _, high: high)
    monkeypatch.setattr(gmail_client, "retry_count", 0)

    request = FlakyRequest(TimeoutError("timed out"), failures=99)
    with pytest.raises(GmailApiError):
        gmail_client._execute(request)

    assert slept == [1.0, 2.0, 4.0, 8.0, 16.0, 32.0]
    assert gmail_client.retry_count == gmail_client.MAX_ATTEMPTS - 1


def test_the_service_transport_has_a_timeout_so_a_stall_becomes_an_error():
    """Finding 4 of the step 2 section: a hung connection must end as
    TimeoutError (retried) rather than block an unattended poller forever.

    Checks the Http object `service()` actually builds, not a fresh
    `build_http()` (review finding 9). That means reading googleapiclient's
    private attributes, accepted in a test whose only job is to pin a library
    property. Builds offline: the discovery document ships with the library.
    """
    svc = gmail_client.service(Credentials(token="not-used"))
    timeout = svc._http.http.timeout
    assert timeout is not None and timeout > 0


# --- labels ----------------------------------------------------------------


def test_fetch_raw_returns_the_whole_response_through_execute(monkeypatch):
    """measure_bodies needs more than Message carries, and used to call the
    API directly - without backoff. It goes through here now."""
    executed = []
    real_execute = gmail_client._execute
    monkeypatch.setattr(
        gmail_client, "_execute", lambda r: executed.append(r) or real_execute(r)
    )
    response = {"id": "m1", "payload": {"headers": []}, "sizeEstimate": 1234}
    messages = FakeMessages(message=response)

    assert fetch_raw(FakeService(messages), "m1") == response
    assert len(executed) == 1
    assert messages.get_calls == [{"userId": "me", "id": "m1", "format": "full"}]


LABELS = {"INBOX": "INBOX", "Agent/To Action": "Label_1", "Agent/Processed": "Label_2"}


def test_all_labels_returns_every_label_including_system_ones():
    labels = FakeLabels(LABELS)
    assert all_labels(FakeService(labels=labels)) == LABELS
    assert labels.list_calls == [{"userId": "me"}]


def test_label_ids_maps_every_requested_name_and_nothing_else():
    labels = FakeLabels(LABELS)
    ids = label_ids(FakeService(labels=labels), ["Agent/To Action", "Agent/Processed"])
    assert ids == {"Agent/To Action": "Label_1", "Agent/Processed": "Label_2"}
    assert len(labels.list_calls) == 1


def test_label_ids_names_every_missing_label_not_just_the_first():
    """One rerun of setup should fix all of them."""
    with pytest.raises(MissingLabels) as raised:
        label_ids(
            FakeService(labels=FakeLabels(LABELS)),
            ["Agent/Processed", "Agent/Receipts", "Agent/Error"],
        )
    assert raised.value.missing == ["Agent/Error", "Agent/Receipts"]


def test_label_ids_does_not_match_a_case_variant():
    """A case variant is a different label here; setup_labels reports the
    clash rather than this quietly accepting it."""
    labels = FakeLabels({"agent/to action": "Label_9"})
    with pytest.raises(MissingLabels):
        label_ids(FakeService(labels=labels), ["Agent/To Action"])


def test_create_label_sends_only_the_name_and_returns_the_id():
    labels = FakeLabels()
    assert create_label(FakeService(labels=labels), "Agent/Receipts") == "Label_new"
    assert labels.create_calls == [{"userId": "me", "body": {"name": "Agent/Receipts"}}]


# --- modify_labels: the one write to a message ------------------------------


def test_modify_is_one_call_carrying_both_sides_sorted_and_deduplicated():
    messages = FakeMessages()
    modify_labels(
        FakeService(messages),
        "m1",
        add_ids=["Label_6", "Label_2", "Label_6"],
        remove_ids=["INBOX"],
    )
    assert messages.modify_calls == [{
        "userId": "me",
        "id": "m1",
        "body": {"addLabelIds": ["Label_2", "Label_6"], "removeLabelIds": ["INBOX"]},
    }]


def test_modify_returns_the_labels_gmail_reports_after_the_change():
    labels = modify_labels(
        FakeService(FakeMessages()), "m1", add_ids=["Label_2"], remove_ids=["INBOX"]
    )
    assert labels == ("Label_2", "Label_6")


@pytest.mark.parametrize(
    "add, remove, error",
    [
        # an empty change is a caller bug, not a silent no-op
        ([], [], ValueError),
        # a bare string would be read as its characters
        ("Label_2", [], TypeError),
        ([], "INBOX", TypeError),
        # no correct caller asks to add and remove the same label
        (["Label_2"], ["Label_2"], ValueError),
        # system labels other than INBOX: modify_labels cannot trash, spam,
        # un-spam or mark-read, whatever it is passed
        (["TRASH"], [], ValueError),
        ([], ["SPAM"], ValueError),
        ([], ["UNREAD"], ValueError),
        (["CATEGORY_PROMOTIONS"], [], ValueError),
        # a label NAME passed instead of its id
        (["Agent/Receipts"], ["INBOX"], ValueError),
    ],
)
def test_modify_refuses_a_bad_change_before_any_call(add, remove, error):
    messages = FakeMessages()
    with pytest.raises(error):
        modify_labels(FakeService(messages), "m1", add_ids=add, remove_ids=remove)
    assert messages.modify_calls == []


def test_modify_accepts_inbox_and_user_labels_on_either_side():
    messages = FakeMessages()
    modify_labels(FakeService(messages), "m1", add_ids=["INBOX"], remove_ids=["Label_7"])
    assert len(messages.modify_calls) == 1


def test_a_permission_403_from_modify_is_raised_after_one_attempt():
    """Now the error that matters most: a write the token does not cover."""
    request = FlakyRequest(http_error(403, "insufficientPermissions"), failures=1)
    with pytest.raises(Forbidden):
        modify_labels(
            FakeService(FakeMessages(modify_request=request)),
            "m1", add_ids=["Label_2"], remove_ids=["INBOX"],
        )
    assert request.attempts == 1


def test_a_rate_limited_modify_is_retried():
    """Safe because modify sets labels rather than toggling them: a retry of
    a call that had already succeeded changes nothing."""
    request = FlakyRequest(
        http_error(429, "rateLimitExceeded"), failures=2, result={"labelIds": ["Label_2"]}
    )
    labels = modify_labels(
        FakeService(FakeMessages(modify_request=request)),
        "m1", add_ids=["Label_2"], remove_ids=["INBOX"],
    )
    assert request.attempts == 3
    assert labels == ("Label_2",)
