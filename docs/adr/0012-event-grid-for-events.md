# 0012. Commands on Service Bus, domain events on Event Grid

**Status:** Accepted (2026-11-20)
**Context:** `docs/LONGTERM_PLAN.md` §2; supersedes the "revisit Standard for fan-out" note in ADR-0002's consequences

## Context
Two kinds of message flow through the system, and they want opposite
guarantees:

- **Commands**, e.g. "classify message X". Exactly one handler; must not be
  lost; retried on failure; dead-lettered after N attempts.
- **Events**, e.g. "message X was classified as Receipts", "message X was
  dead-lettered", "the Gmail token expires in 2 days". The sender doesn't
  know or care who listens; there may be zero, one or several listeners;
  each listener's failure is its own problem.

ADR-0002 put commands on Service Bus Basic, which has queues only. Fan-out
on Service Bus means topics, which means Standard tier and a monthly fee.

## Decision
- Commands stay on Service Bus (ADR-0002).
- Domain events are published to an **Event Grid custom topic**
  (`personai-events`), with local auth disabled (ADR-0008) and push
  subscriptions per consumer. Initial events: `MessageClassified`,
  `MessageDeadLettered`, `TokenExpiring`.
- Events carry ids and outcomes, never email content. A subscriber that
  needs the body fetches it with its own authority.

## Alternatives rejected
- **Service Bus Standard topics for everything.** One broker is simpler to
  operate, but it costs a monthly fee and blurs commands with events, so
  every new listener inherits command-style retry semantics it doesn't need.
- **Have the worker call each consumer directly.** The worker would have to
  know every downstream, which is the coupling an event exists to remove.
- **Event Hubs.** Built for high-volume streaming and replay. Wrong tool at
  ~18 events a day.

## Consequences
- New consumers (a RAG indexer over corrections, a metrics projection, the
  Logic App) subscribe without the worker changing. That is the seam Future
  Enhancements need.
- Today there is one subscriber, and LONGTERM_PLAN §5 says so. The event
  exists for the seam, not for current load.
- A second delivery mechanism to understand: Event Grid retries with its own
  schedule and has its own dead-lettering (to a storage container), distinct
  from Service Bus's. Worth configuring explicitly in Bicep rather than
  leaving at the defaults.
- Trace context must be propagated in the event envelope, or the trace stops
  at the publish.
- Event schema: CloudEvents 1.0, the vendor-neutral standard Event Grid
  supports natively.
