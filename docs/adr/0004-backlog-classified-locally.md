# 0004. The backlog is classified locally, never in the cloud

**Status:** Superseded by [0015](0015-phase4-cut-backlog-deferred.md) (2026-12-02)
**Context:** `docs/LONGTERM_PLAN.md` §8; `docs/BACKLOG.md`

## Context
The existing mailbox holds 18,668 unprocessed messages. Steady state is ~18
a day. The measured configuration (`llama3.1:8b`, `body_chars=300`, T=0.8)
runs at 2.6s per call on the laptop, so the backlog is ~13.5 hours of local
inference. `PLAN.md` Phase 4 already includes a full dry-run then live
backfill as part of its gate.

Cloud estimates (LONGTERM_PLAN §8): a self-hosted container is roughly at
one month's free grant (a dollar or two), and Foundry is a few dollars. An
earlier estimate of ~$20 used a pre-Phase-2 latency figure of ~9.5s and was
wrong.

## Decision
The backlog is classified by v1 Phase 4, on the laptop, with the measured
configuration, before any Azure stage begins. The cloud system only ever
processes new mail.

## Alternatives rejected
- **Backfill via the cloud worker**, fanned out from Service Bus. Cheap
  enough, but it classifies the bulk of the mailbox with a configuration that
  is *not* the measured one (different hardware at minimum, different model
  if hosted). With ADR-0002's single consumer it gains no parallelism either.
- **Defer the backfill until the queue exists, to exercise fan-out.** Delays
  the actual purpose of the project (an archived inbox) for a demo of a
  pattern the steady-state system already demonstrates.

## Consequences
- The 18,668 classifications all come from one model and one prompt. The log
  records `model` and `prompt_version` per row, so the cloud's rows remain
  distinguishable later.
- Cost risk in the cloud is limited to steady state.
- A future whole-mailbox re-classification (after a model change, say) is
  where "the laptop as just another queue consumer" becomes worth building.
  It is noted in LONGTERM_PLAN §10 and is not planned.
