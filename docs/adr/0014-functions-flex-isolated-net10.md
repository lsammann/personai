# 0014. Functions on Flex Consumption, isolated worker model, .NET 10

**Status:** Accepted (2026-11-20)
**Context:** `docs/LONGTERM_PLAN.md` §2, §5; sources listed in its Sources section

## Context
Two platform changes landed recently, and most tutorials, samples and Stack
Overflow answers predate both:

- **The in-process model for .NET Functions reached end of support on
  2026-11-10**, together with .NET 8 and 9 on Functions. In-process cannot
  run .NET 10. The isolated worker model is the only supported option.
- **The Linux Consumption plan retires on 2028-09-30.** Microsoft recommends
  **Flex Consumption** as the serverless plan. Its free grant (250k
  executions, 100k GB-s per month) is smaller than Linux Consumption's, but
  far above this system's use.

## Decision
All C# Functions use the **isolated worker model on .NET 10** (supported to
2028-11-14), hosted on the **Flex Consumption** plan, with identity-based
connections for the host storage and every trigger (ADR-0008).

## Alternatives rejected
- **In-process model.** Out of support before the first line is written.
- **Linux Consumption.** Has a retirement date, and it's what clients are
  migrating *away* from.
- **Functions on Container Apps.** Possible, and would co-locate everything
  in one Container Apps environment, but it's a less common shape for the
  integration work this project is meant to mirror.
- **Premium / Dedicated plans.** Monthly floors; nothing here needs
  always-warm instances.

## Consequences
- Any sample code using `[FunctionName]` or `Microsoft.NET.Sdk.Functions` is
  in-process and must not be copied. Isolated uses `[Function]` and
  `Microsoft.Azure.Functions.Worker`. This is the trap to watch for when
  reading tutorials.
- Flex Consumption is not available in every region: an input to the region
  choice (LONGTERM_PLAN §7.12).
- .NET 10 itself reaches end of support in November 2028. That's a known
  upgrade date to plan for, not a surprise.
