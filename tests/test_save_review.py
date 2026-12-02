"""The raw-review saver in .claude/scripts/save_review.py (WORKFLOW_PLAN build step 3, S1)."""

import importlib.util
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

_spec = importlib.util.spec_from_file_location(
    "save_review_under_test", REPO / ".claude" / "scripts" / "save_review.py"
)
save_review = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(save_review)

REVIEW = "### R1 — a claim\nWhere: app/x.py:3\n  indented — kept\n"
REPLY = "Held: the evidence misreads line 3.\n"


def turn(kind, *parts):
    return json.dumps({"type": kind, "message": {"content": list(parts)}})


def handback(text):
    return {"type": "tool_use", "name": "SubagentHandback", "input": {"message": text}}


def transcript(*lines):
    return "\n".join(lines) + "\n"


TWO_REPORTS = transcript(
    turn("user", {"type": "text", "text": "Phase 4, step 4"}),
    turn("assistant", {"type": "thinking", "thinking": "..."},
         {"type": "tool_use", "name": "Bash", "input": {"message": "not a report"}}),
    turn("assistant", {"type": "text", "text": "draft, not handed back"}, handback(REVIEW)),
    turn("user", {"type": "text", "text": "R1 checked WRONG: ..."}),
    "",
    turn("assistant", handback(REPLY)),
)


def test_reports_are_the_handbacks_in_order_and_unchanged():
    """Without it, a rebuttal could be lost, reordered, or a tool call saved as the review."""
    assert save_review.reports(TWO_REPORTS) == [REVIEW, REPLY]


def test_main_writes_every_report(tmp_path):
    """Without it, the saved file could drop the reply or the missing directory could crash."""
    source = tmp_path / "agent.jsonl"
    source.write_text(TWO_REPORTS, encoding="utf-8")
    out = tmp_path / "reviews" / "p4-s4-plan.md"
    assert save_review.main([str(source), str(out)]) == 0
    assert out.read_text(encoding="utf-8") == REVIEW + save_review.SEPARATOR + REPLY + "\n"


def test_main_never_overwrites(tmp_path):
    """Without it, a rerun silently replaces the earlier raw review."""
    source = tmp_path / "agent.jsonl"
    source.write_text(TWO_REPORTS, encoding="utf-8")
    out = tmp_path / "p4-s4-plan.md"
    out.write_text("earlier review", encoding="utf-8")
    assert save_review.main([str(source), str(out)]) == 1
    assert out.read_text(encoding="utf-8") == "earlier review"


def test_main_refuses_a_transcript_with_no_report(tmp_path):
    """Without it, a changed transcript format saves an empty file as the raw review."""
    source = tmp_path / "agent.jsonl"
    source.write_text(transcript(turn("assistant", {"type": "text", "text": "x"})), encoding="utf-8")
    out = tmp_path / "p4-s4-plan.md"
    assert save_review.main([str(source), str(out)]) == 1
    assert not out.exists()
