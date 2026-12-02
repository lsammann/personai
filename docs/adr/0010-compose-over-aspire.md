# 0010. Docker Compose for local orchestration; .NET Aspire deferred

**Status:** Accepted (2026-11-20)
**Context:** `docs/LONGTERM_PLAN.md` §3, stage S1

## Context
The local system will be several processes in two languages: the Python
worker, Ollama, the Service Bus emulator, Azurite, and later the C#
Functions. Something has to start them, wire them together and make them
observable.

.NET Aspire is Microsoft's current answer. It is an orchestrator written in
C# that runs mixed-language services and containers, ships an
OpenTelemetry dashboard, and deploys to Container Apps through `azd`. It is
squarely where Microsoft is steering Azure development.

## Decision
Use Docker Compose for S1 and S2. Revisit Aspire after S3, once the wiring
it automates has been built and understood by hand.

## Alternatives rejected
- **Aspire from S1.** Its value is hiding service discovery, connection
  wiring, the telemetry pipeline and deployment manifests. Those are exactly
  the things this project exists to understand, and it would hide them
  before I've seen them. It would also add a C# host project before any
  other C# exists, and its support for Python and Functions is younger than
  its .NET support.
- **No orchestrator, a script per process.** That doesn't scale past two
  processes, and it isn't what anyone does.

## Consequences
- The Compose file, the environment variables and the OTel exporter config
  are written by hand: more work, but every line is understood.
- Compose knowledge transfers to non-Microsoft stacks; Aspire knowledge
  mostly doesn't.
- The local telemetry view is whatever OTel backend Compose runs (or the
  standalone Aspire dashboard container, which can be used *without*
  adopting Aspire). That's a cheap way to see what the full tool offers.
- When revisited, Aspire is evaluated as "what does it remove from the
  Compose file and the Bicep, and do I want those removed?"
