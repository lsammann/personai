# 0009. API Management considered and not used

**Status:** Accepted (2026-11-20)
**Context:** `docs/LONGTERM_PLAN.md` §5

## Context
API Management (APIM) is one of the four pillars of Azure Integration
Services, alongside Service Bus, Logic Apps and Event Grid, and appears in
most integration engagements. Its Consumption tier is cheap enough to fit the
budget, so cost is not the argument against it.

What APIM is for: putting a managed gateway in front of APIs that have
*several consumers* or *several backends*. It handles policies (rate limits,
transformation, caching), versioning, a developer portal, subscription keys,
and a single front door across many services.

## Decision
Not used. This system has one API (the C# Functions behind the UI), one
consumer (the React app), one user (me), and it is already fronted by Static
Web Apps, which provides routing and authentication. Nothing APIM does is
needed.

## Alternatives rejected
- **APIM Consumption in front of the Functions API.** It would add a hop, a
  second place to configure auth, and a policy language, all to front an API
  that has exactly one caller. That would be résumé-driven architecture, the
  risk LONGTERM_PLAN §1 names.

## Consequences
- The integration story has a deliberate gap, and that's the point: "I
  considered APIM and here's why one consumer behind SWA didn't need it" is a
  more senior answer than having used it.
- **What would change this:** a second consumer of the API (a mobile client,
  a third-party integration, the "chat with your inbox" enhancement exposed
  as an API), or a second backend to unify behind one front door. At that
  point, write a new ADR superseding this one.
