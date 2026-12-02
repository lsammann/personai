# 0015. Phase 4 ends at one live batch; the backlog is deferred

**Status:** Accepted (2026-12-02). Supersedes 0004 and 0005.
**Context:** `docs/PHASE4_PLAN.md` → A13; the human's decision of 2026-12-02

## Context
Phase 4 had built the seam, faults, the lock and undo at scale (steps 1-6),
but no live run had kept its labels. Two more steps (the backfill and the
poller) and several nights of gate remained before any Azure stage could
start, under 0004 and 0005. The goal is now a working system migrated to
Azure. `run_pass.py` already takes live batches of up to 25, with undo, and
`review_run.py` reviews any such run.

## Decision
Phase 4 ends with two live runs of 25 messages, reviewed by the human. The
backfill and the poller are not built. The backlog stays unprocessed, and if
it is processed later, that happens locally, never in the cloud. Kept from
0005: Phase 4's seam between finding work and processing one message
(`agent.classify_and_label`), and Phases 5-6 superseded by S5 and S2.

## Alternatives rejected
- **0004 and 0005 as written:** the backlog and Phase 4 in full before S0.
  That means weeks more local code that S1-S3 replace, before the stated goal.
- **A smaller backfill step, then several nights:** the human chose not to
  run the nights yet.
- **The backlog in the cloud:** 0004's reason still holds. The cloud would
  classify with a configuration that was not measured.

## Consequences
- The inbox stays unsorted until a local backfill or S4. New mail can be
  labelled by hand with `run_pass.py --live --limit 25`.
- No v1 component runs unattended. Unattended running is first tested in S6.
- `agent.dead_letter` and `agent.reconcile_needs_review` have no production
  caller and have never run on real mail. The stage that first calls either
  must rehearse it on real mail first.
- S1 adds a queue consumer calling `classify_and_label`. There is no v1 poll
  loop to replace.
- S3 is the planned finish line. Whether to start S4-S6 is decided at S3's
  gate.
