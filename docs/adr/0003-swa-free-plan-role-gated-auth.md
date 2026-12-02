# 0003. Static Web Apps Free plan, role-gated access

**Status:** Accepted (2026-11-20)
**Context:** `docs/LONGTERM_PLAN.md` §8

## Context
The human-in-the-loop UI will be public on the internet and can re-file and
relabel my mail. It must admit exactly one person. On the Free plan, Static
Web Apps' pre-configured Entra ID provider accepts *any* Microsoft account.
Restricting sign-in to a single tenant needs a custom provider, which is
Standard-plan only and carries a monthly fee that breaks the budget.

## Decision
Free plan. Authentication accepts any Microsoft account; **authorisation**
requires a custom role (e.g. `owner`) that is assigned by invitation to me
alone. Every route, both the static app and the API, requires that role in
`staticwebapp.config.json`. The C# API independently checks the role claim
on every request rather than trusting the route config alone.

## Alternatives rejected
- **Standard plan with a tenant-restricted provider.** Stronger front door,
  at a recurring cost. Separating authentication from authorisation is also
  the more transferable lesson.
- **No auth, obscure URL.** No.

## Consequences
- Any Microsoft account can *reach* sign-in; it gets nothing without the
  role. The S5 gate tests that directly: a signed-in, un-roled request to the
  API must be refused by the API.
- Role invitations expire and are managed in the portal or CLI, so this is
  one more manual step to document in the README.
- Revisit if employer credit makes Standard free (LONGTERM_PLAN §10). Even
  then, keep the API-side role check.
