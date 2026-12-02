# 0001. C# integration layer, Python classifier worker

**Status:** Accepted (2026-11-20)
**Context:** `docs/LONGTERM_PLAN.md` §2

## Context
The project is being steered towards the Azure integration work done at my
consulting practice, which is predominantly .NET. The existing system is
Python. Its most valuable parts are the classifier (`classifier.py`'s
logprob normalisation, `decision.py`, the measured prompt and thresholds)
and its tests, and all of them are Python.

## Decision
Integration-facing components are C# Azure Functions: the Gmail push webhook,
the `watch()` renewal timer, the dead-letter handler, and the API behind the
UI. The classifier runs as a Python worker in Container Apps. The two
communicate only through Service Bus messages with a versioned, schema-defined
contract, tested from both sides.

## Alternatives rejected
- **All Python** (Python Functions). Works, and is less effort, but builds
  nothing in the stack the practice uses. Fails the reason the project is
  going to Azure at all.
- **Full rewrite in C#.** Discards the most-tested code in the project to
  re-learn nothing. The classifier's logic is the part that's already
  understood. The C# value is in the integration edges.

## Consequences
- A message contract becomes a first-class artifact: schema, version field,
  contract tests in both languages. That is realistic integration work, and
  also a new way for things to break.
- Two toolchains in CI, two test suites, two container/deployment shapes.
- Which side owns Gmail API calls is *not* decided here; see ADR-0007
  (pending). The Python write guard (`gmail_client.py`'s allowlist) is a
  safety asset that whichever answer wins must preserve.
