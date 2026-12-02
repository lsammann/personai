# 0002. Service Bus Basic tier with a single consumer

**Status:** Accepted (2026-11-20). The fan-out note under Consequences is superseded by ADR-0012
**Context:** `docs/LONGTERM_PLAN.md` §4, §8

## Context
The design needs a queue with peek-lock, a configurable max delivery count,
and a dead-letter queue. That replaces v1's hand-rolled failure counting and
its `IDLE / POLLING / BACKFILLING` lock. The budget is a few dollars a
month. Standard tier carries a monthly base fee. Basic is per-operation, so
pennies at ~540 messages a month, but offers queues only: no topics, no
sessions, no transactions, **no duplicate detection**.

Duplicates are a real possibility here, not a theoretical one: Gmail push
notifications can repeat, and a reconciliation sweep can enqueue a message
a notification already did.

## Decision
Use Basic. Tolerate duplicates rather than prevent them:
- KEDA `maxReplicas: 1` and one message in flight per replica, so no two
  copies of one Gmail message are ever processed concurrently.
- The worker re-reads the message's labels before classifying and skips
  anything already carrying a `STOP_LABELS` label (`Processed` / `Error`).

The second copy is processed after the first completes, sees `Processed`,
and completes as a no-op.

## Alternatives rejected
- **Standard for duplicate detection.** Pays a monthly fee for a guarantee
  the label check already gives. Its detection window is time-bounded anyway,
  so the label check would still be needed for late duplicates.
- **Multiple replicas with an external lock** (blob lease per message id).
  Solves a throughput problem this volume doesn't have.

## Consequences
- Idempotency via `Agent/Processed`, which in v1 was good hygiene, becomes
  load-bearing. It needs a test that delivers the same message twice.
- Throughput is capped at one message at a time. At 18/day that is not a
  constraint; it would be for a backfill, which is one reason ADR-0004 keeps
  the backfill local.
- "KEDA" here is mostly scale-to-zero, not autoscaling. Say so when
  describing it.
- Revisit if fan-out is ever needed (one event, several subscribers, e.g. a
  RAG indexer alongside the classifier): that needs topics, which needs
  Standard.
