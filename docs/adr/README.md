# Architecture Decision Records

One file per decision that shapes the system and would be expensive to
reverse or easy to forget the reason for. Started 2026-11-20 with the move
towards Azure (`docs/LONGTERM_PLAN.md`). The v1 decisions remain where they
were made, in `DESIGN.md` and the phase plans' decisions tables and amendment
logs. They are not back-filled here.

## Format

`NNNN-short-title.md`, numbered in order, never renumbered.

```markdown
# NNNN. Title

**Status:** Proposed | Accepted (date) | Superseded by NNNN | Rejected
**Context:** where this came from (linked doc / conversation date)

## Context
The forces at play: what's true, what's constrained, what was measured.

## Decision
What we will do, stated in one or two sentences first.

## Alternatives rejected
Each one with the specific reason it lost.

## Consequences
What becomes easier, what becomes harder, and what must now be true
elsewhere (invariants, tests, other docs).
```

**Rules:**
- An accepted ADR is never edited to change its decision. Write a new one
  that supersedes it, and update the old one's status line only.
- A decision that depends on a measurement is `Proposed` until the
  measurement exists, and the ADR links it.
- Keep each one short enough to read in two minutes. The reasoning lives in
  the plans; the ADR is the record that a decision was made and why it won.

## Index

| # | Title | Status |
|---|---|---|
| [0001](0001-polyglot-split.md) | C# integration layer, Python classifier worker | Accepted 2026-11-20 |
| [0002](0002-service-bus-basic-tier.md) | Service Bus Basic tier with a single consumer | Accepted 2026-11-20 (fan-out note superseded by 0012) |
| [0003](0003-swa-free-plan-role-gated-auth.md) | Static Web Apps Free plan, role-gated access | Accepted 2026-11-20 |
| [0004](0004-backlog-classified-locally.md) | The backlog is classified locally, never in the cloud | Superseded by 0015 |
| [0005](0005-v1-phases-superseded.md) | Phase 4 local with queue-shaped seams; Phases 5–6 superseded | Superseded by 0015 |
| 0006 | Hosted (Foundry) vs self-hosted model | *Pending S0 spikes* |
| 0007 | Which runtime owns Gmail I/O | *Pending, before S3* |
| [0008](0008-identity-only-no-keys.md) | Identity only: no connection strings, keys or SAS tokens | Accepted 2026-11-20 |
| [0009](0009-no-api-management.md) | API Management considered and not used | Accepted 2026-11-20 |
| [0010](0010-compose-over-aspire.md) | Docker Compose for local orchestration; Aspire deferred | Accepted 2026-11-20 |
| [0011](0011-bicep-deployment-stacks.md) | Bicep for all infrastructure, as deployment stacks | Accepted 2026-11-20 |
| [0012](0012-event-grid-for-events.md) | Commands on Service Bus, domain events on Event Grid | Accepted 2026-11-20 |
| [0013](0013-logic-apps-for-notifications.md) | Consumption Logic App for notifications only | Accepted 2026-11-20 |
| [0014](0014-functions-flex-isolated-net10.md) | Functions on Flex Consumption, isolated worker, .NET 10 | Accepted 2026-11-20 |
| [0015](0015-phase4-cut-backlog-deferred.md) | Phase 4 ends at one live batch; the backlog is deferred | Accepted 2026-12-02 |
