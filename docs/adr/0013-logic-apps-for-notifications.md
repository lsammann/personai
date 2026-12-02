# 0013. A Consumption Logic App for notifications only; Functions hold the logic

**Status:** Accepted (2026-11-20). Notification channel open (LONGTERM_PLAN §7.11)
**Context:** `docs/LONGTERM_PLAN.md` §2

## Context
Two situations need to reach me without my looking at a dashboard: something
dead-lettered (`Agent/Error` should always be empty), and the Gmail refresh
token is about to expire. DESIGN.md planned a proactive token warning for the
UI. In the cloud, a UI warning is only seen when I open the UI.

Logic Apps are Azure's low-code workflow service, with hundreds of managed
connectors to email, chat and SaaS systems. In integration practices,
"Functions or Logic Apps?" is one of the most frequent design questions. The
honest motivation here is partly to learn that boundary from experience, and
LONGTERM_PLAN §5 says so.

## Decision
- A **Consumption-tier** Logic App, **push-triggered by Event Grid** on
  `MessageDeadLettered` and `TokenExpiring`, sends me a notification.
- It holds **no decisions**. Whether the token is near expiry is computed in
  the C# watch-renewal Function (tested code), which publishes the event.
  The Logic App's only job is "event in, message out".
- The resource is declared in Bicep. The workflow definition may be authored
  in the designer in `dev`, then exported to the repo as JSON and loaded by
  Bicep (`loadJsonContent()`). This is the one sanctioned exception to "no
  clicking" (LONGTERM_PLAN §3), and it covers the *definition*, never the
  resource.

## Alternatives rejected
- **A Function that sends the email.** It works and keeps everything in
  code, but it means writing and testing an email client for a two-line
  workflow, and learning nothing about the other half of the integration
  toolbox.
- **Logic App with the logic inside it** (a Recurrence trigger that reads
  the token's age from storage and branches). Moves a decision into a
  designer-authored JSON blob with no unit tests. Rejected on the same
  grounds as letting logic into `app/main.py`.
- **Logic App on a polling trigger** (e.g. watching the dead-letter queue
  directly). Every poll is billed, including the empty ones. Push triggers
  cost nothing when nothing happens.
- **Logic Apps Standard.** A dedicated plan with a monthly floor, for
  workloads far bigger than this.

## Consequences
- "Functions decide, Logic Apps notify" becomes a stated principle that can
  be defended: Logic Apps where the work is connecting systems, code where
  the work is deciding.
- The notification connector needs its own OAuth connection, held as a
  Logic Apps API connection outside Bicep. It is a named exception in
  ADR-0008.
- Workflow definitions exported from the designer are verbose JSON. Review
  them like any other diff, and keep them small enough that reviewing is
  possible.
