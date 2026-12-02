# 0005. Phase 4 built locally with queue-shaped seams; Phases 5–6 superseded

**Status:** Superseded by [0015](0015-phase4-cut-backlog-deferred.md) (2026-12-02)
**Context:** `docs/LONGTERM_PLAN.md` §4, §9; `docs/PLAN.md` Phases 4–6

## Context
`PLAN.md` Phase 5 builds a FastAPI app with a simple frontend. Phase 6 runs
it as a `systemd --user` service. The Azure direction replaces both with
React on Static Web Apps and Container Apps. Phase 4 (poll loop,
reconciliation, backfill, dead-lettering) overlaps heavily with what Service
Bus provides.

## Decision
- **Phase 4 is built locally, as planned**, and classifies the backlog
  (ADR-0004). Its one design constraint from this direction: separate
  *finding work* (the poll query, the backfill pager) from *processing one
  message* (`process_one(message_id)` or similar, taking an id and doing
  everything to completion). The in-process loop now, and a queue consumer
  later, then call the same function.
- **Phases 5 and 6 are not built as written.** They are superseded by
  stages S5 and S2 respectively. `PLAN.md` keeps them, marked superseded, as
  the record of the original intent.

## Alternatives rejected
- **Skip Phase 4 and go straight to Azure.** Loses the local baseline that
  makes "here's what changed when it moved onto a broker, and why" a
  defensible story, and leaves the backlog unprocessed until the cloud
  system works.
- **Build Phase 4 against Service Bus directly.** Pulls cloud infrastructure
  into a phase whose gate is about running unattended, and tangles two
  sources of risk in one gate.
- **Build Phase 5 locally anyway.** Two UIs for one system, the first one
  thrown away.

## Consequences
- The Phase 4 plan must state the `process_one` seam explicitly and test it
  in isolation. This is the only way the long-term direction is allowed to
  shape v1 code.
- Phase 4's hand-rolled dead-letter count will later be replaced by
  `MaxDeliveryCount`. That is intended, and it is the comparison worth being
  able to explain.
- Between Phase 4 and S5 there is no UI. Needs Review is worked through
  Gmail itself and `scripts/review_run.py`.
