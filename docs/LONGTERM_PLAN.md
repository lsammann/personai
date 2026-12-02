# Long-Term Plan — towards an Azure integration system

**Status: direction, not a phase plan. This document authorises nothing to be
built.** Each stage below gets its own plan, written and signed off the same
way `docs/PHASE3_PLAN.md` was, before any code exists. Decisions that are
already made are recorded as ADRs in `docs/adr/`. This document says where
the project is heading and why.

Drafted 2026-11-20, during the gap between Phase 3 (complete) and Phase 4
(not yet planned). Revised the same day to add the development environment,
the rest of Azure Integration Services, and the identity-only rule.

---

## 1. Why this exists

I want to move into technical / solution architecture, specifically
integration work. At my consulting practice that work is overwhelmingly
Azure: Functions, Service Bus, Logic Apps, Event Grid, Azure AI, Container
Apps, Static Web Apps, Entra ID, App Insights, Docker, and CI/CD that ties
them together. The goal is for this project to be something I can talk about
at work as **the same technologies and the same patterns, built the same
way**, not as an unrelated hobby.

That goal creates a risk worth naming up front: **résumé-driven
architecture.** A single person's inbox receiving ~18 messages a day doesn't
*need* a message broker. So every service in this plan is held to the same
rule `CLAUDE.md` applies to libraries: state what it replaces, what it
genuinely earns, and, where the honest answer is "nothing, it's here so I
learn it", say exactly that. "Why Service Bus for one inbox?" is the first
question anyone competent will ask, and §5 is the written answer. Services
that were considered and *not* used are recorded too (ADR-0009). Knowing
when not to use something is the more senior half of the skill.

What this plan is not:
- A rewrite. The classifier's tested core (`decision.py`, the logprob
  normalisation, the prompt, the measured thresholds) moves into a container
  unchanged.
- A licence to skip v1's discipline. The ordering principle in `PLAN.md`
  carries over: environmental risks first, and nothing gets write access
  until it has been measured and the undo path exists. The cloud deployment
  starts on `gmail.readonly`, the same as the laptop did.

---

## 2. Target architecture

```
  Gmail ──watch()──▶ Google Pub/Sub ──push (OIDC-signed)──▶ ┌─────────────────────┐
                                                             │ C# Function:        │
                                                             │ gmail-webhook (HTTP)│
                                                             └─────────┬───────────┘
   C# Function: watch-renewal (timer, < 7 days)                        │ enqueue (command)
     also checks token age ──▶ TokenExpiring event                      ▼
                                                         ┌───────────────────────────┐
                                                         │ Service Bus (Basic)       │
                                                         │  queue: classify          │
                                                         │   └─ $deadletterqueue ────┼──▶ C# Function: dlq-handler
                                                         └─────────────┬─────────────┘    applies Agent/Error,
                                                                       │ peek-lock        emits MessageDeadLettered
                                                                       ▼
                                          ┌──────────────────────────────────────────────┐
                                          │ Container Apps: classifier worker (Python)   │
                                          │  KEDA scaler on queue length, min 0 / max 1  │
                                          │  decision.py + classifier.py, unchanged      │
                                          └──┬──────────────────┬──────────────────┬─────┘
                                             │ logprobs         │ messages.modify  │ MessageClassified
                                             ▼                  ▼   (atomic)       ▼  (event)
                               AI Foundry deployment       Gmail API      ┌──────────────────────┐
                               OR Ollama container                        │ Event Grid topic     │
                               (decided by S0, ADR-0006)                  │  personai-events     │
                                                                          └──────────┬───────────┘
                                                                                     │ push subscription
                                                                                     ▼
                                                                  Logic App (Consumption): notify me
                                                                  on MessageDeadLettered / TokenExpiring
                                                                  (future subscribers plug in here)

  Table Storage: classification log, history cursor     Key Vault: Gmail OAuth client + refresh token
  OpenTelemetry → App Insights: one trace across webhook → queue → worker → Gmail → event

  Static Web App (React, Free plan) ──▶ C# Functions API ──▶ Table Storage / Gmail
   Entra ID sign-in, routes gated by a role only I am invited to
   Human-in-the-loop: Needs Review worklist, re-file, corrections, metrics, re-consent
```

**Three ideas carry the design:**

1. **Commands go on Service Bus; events go on Event Grid** (ADR-0012).
   "Classify this message" is a command: exactly one handler, must not be
   lost, retried and dead-lettered. "This message was classified" is an
   event: zero or more interested parties, published once and forgotten.
   Mixing them up is the most common integration mistake, so the design
   keeps them on different services on purpose.
2. **Functions decide; Logic Apps notify** (ADR-0013). Anything with logic,
   such as whether a token is close to expiry or which label to apply, lives
   in tested code. The Logic App only reacts to events and sends a message.
   That keeps the untestable, designer-authored part trivially small.
3. **Identity, never secrets, between Azure resources** (ADR-0008). Every
   hop authenticates with a managed identity and a scoped role assignment.
   Local auth (SAS keys, storage account keys, access keys) is disabled on
   every resource that allows it. The only secrets in the system are the
   external ones (the Gmail OAuth client and refresh token), and they live
   in Key Vault.

**The language split** (ADR-0001): C# for the integration layer (webhooks,
queue triggers, the API behind the UI) and Python for the classifier worker.
Functions run on the **Flex Consumption** plan with the **isolated worker
model on .NET 10** (ADR-0014). The in-process model left support on
2026-11-10, and most tutorials still show it.

---

## 3. Development environment and delivery

The aim is to build this the way an Azure practice builds client systems,
so that the *process* transfers to work, not only the architecture.

### Tooling

| Tool | Role |
|---|---|
| **VS Code + Azure Tools extension pack** | Signed in to the subscription. Covers Resources, Functions, Container Apps, Static Web Apps, Storage, Bicep, Azure Developer CLI, Azurite. Plus **C# Dev Kit** and **Docker**. |
| **Dev container** (`.devcontainer/`) | The toolchain is versioned in the repo: uv, Python, the .NET 10 SDK, Functions Core Tools v4, `az`, `azd`, Bicep. "Docker throughout development" taken literally. Ollama stays on the host (or as a Compose service), reached from the container by host name. |
| **Docker Compose** | Local system: worker, Ollama, Service Bus emulator, Azurite. Chosen over .NET Aspire for now (ADR-0010). |
| **Bicep** | Every Azure resource. Deployed as a **deployment stack** so that removed-from-the-file means removed-from-Azure (ADR-0011). |
| **`azd`** | Coordinates provisioning and deployment (`azd up` / `azd down`) and holds per-environment values (`azd env`). Coordinates only: the Bicep is written by hand, never generated from an azd template. |
| **GitHub Actions + OIDC** | Workload identity federation to Azure; no stored cloud credentials in CI. |
| **OpenTelemetry** | Azure Monitor OpenTelemetry Distro in both Python and .NET, exporting to App Insights. Vendor-neutral instrumentation, Microsoft's current recommended path. |

### The rules

- **Extensions inspect; Bicep creates.** The VS Code extensions and the portal
  are for looking: peeking a dead-letter queue, reading a table, streaming
  logs, debugging a Function locally. No resource is ever created or
  reconfigured by clicking. An environment that can't be rebuilt from code
  can't be torn down to save money, and the cost strategy depends on
  teardown. (Also in `CLAUDE.md`.)
  - **The one sanctioned exception:** a Logic App *workflow definition* may
    be authored in the designer in `dev`, then exported into the repo and
    deployed by Bicep (`loadJsonContent()`). The resource itself still comes
    from Bicep. See ADR-0013.
- **No connection strings, keys or SAS tokens anywhere** (ADR-0008). Code
  authenticates with `DefaultAzureCredential`: locally it picks up `az login`,
  in Azure the managed identity, with no code difference. The App Insights
  connection string is an identifier, not a credential; with local auth
  disabled, ingestion requires Entra too.
- **`what-if` before every deploy.** The infrastructure equivalent of the
  project's dry-run mode.

### Bicep layout

```
infra/
  main.bicep                 # wires modules together, passes outputs between them
  main.dev.bicepparam
  main.prod.bicepparam
  modules/
    identity.bicep           # user-assigned managed identities
    messaging.bicep          # Service Bus namespace, queue, its role assignments
    events.bicep             # Event Grid topic, subscriptions
    worker.bicep             # Container Apps environment + worker app, KEDA rule
    functions.bicep          # Flex Consumption app + its storage
    storage.bicep            # Table Storage for the log and cursor
    keyvault.bicep
    monitoring.bicep         # Log Analytics (daily cap), App Insights, budget alert
    logicapp.bicep           # Consumption workflow, definition loaded from JSON
    web.bicep                # Static Web App
```

**Each module owns the role assignments on its own resources**, scoped as
narrowly as the resource allows (the worker gets *Data Receiver* on one
queue, not on the namespace). Least privilege sits next to the thing it
protects, so a reviewer can check it in one file.

Raw resource declarations, written from the resource reference docs.
**Azure Verified Modules** (Microsoft's official module library, which
consultancies increasingly standardise on) are a later exercise: swapping
one hand-written module for its AVM equivalent and seeing what the
abstraction hid.

### Environments and naming

- **`dev`** (`rg-personai-dev`) is ephemeral: created for a working
  session, destroyed after it. Every infrastructure change lands here first.
- **`prod`** (`rg-personai-prod`) is the running system. Deployed only after
  `dev` has taken the same change; a manual approval in CI.
- Same subscription; budget alert at the subscription level.
- **Cloud Adoption Framework naming** (`sb-personai-prod`,
  `ca-personai-worker-prod`, `func-personai-prod`, …) and **tags on
  everything** (`project`, `env`, `owner`, `cost-center`). Free, set in Bicep
  from day one, and it's what client environments look like.

### CI/CD

| Trigger | Infrastructure | Application |
|---|---|---|
| Pull request | `bicep build` + lint, `what-if` against `dev`, output posted to the PR | `pytest` and `dotnet test` inside the built images; contract tests on both sides of the message schema |
| Merge to main | deploy stack to `dev` | build images, push to GHCR, deploy to `dev` |
| Manual approval | deploy stack to `prod` | promote the same image tag to `prod` |

The PR stage mirrors how this project already works: read the diff (here,
the `what-if`), then commit.

---

## 4. How v1 concepts map onto Azure

Most of this is not new design. v1 already solved these problems by hand,
and the managed services do the same things under different names. This
table is a large part of the interview value: knowing what the managed thing
replaces is how you know when you don't need it.

| v1 (local) | Azure | What changes |
|---|---|---|
| Poll loop in `agent.py` | Gmail `watch()` → Pub/Sub push → HTTP Function | Polling becomes event-driven. The push carries a `historyId`, not message ids, so a cursor has to be persisted and `history.list` called. Already in Future Enhancements as "Pub/Sub push". |
| Failure count from the log → `Agent/Error` after N | `MaxDeliveryCount` → dead-letter queue → handler applies `Agent/Error` | The broker counts deliveries instead of the log. The invariant is unchanged: `Agent/Error` *alone*, `INBOX` kept. |
| Failure ≠ low confidence | Exception → abandon → redelivery; low confidence → complete normally with `Needs Review` | Maps exactly. A failure must never `Complete` the message. |
| `Agent/Processed` idempotency | Same label, now *required* | Service Bus delivers at least once. v1 was idempotent by good habit; under a broker that becomes load-bearing. |
| `IDLE / POLLING / BACKFILLING` lock | Peek-lock + `maxReplicas: 1` | ADR-0002: Basic tier has no duplicate detection, so a single consumer plus the label check carries the guarantee. |
| JSONL classification log | Table Storage | Multiple writers (worker, DLQ handler, API) can't safely append to one file. Revisits DESIGN.md → "No database in v1", which said a DB arrives when there is a concurrent writer. In this design there is one. |
| Nothing (v1 has no notifications) | Event Grid events + Logic App | The proactive token-expiry warning DESIGN.md planned for the UI becomes an event, and so does "something dead-lettered". |
| `data/token.json` | Key Vault, read by managed identity | No secret on disk or in config. |
| `scripts/undo_run.py` over the log | Same tool, reads Table Storage | The time window stays required with no default. The partition-key design must make a time-window query cheap. |
| FastAPI + simple frontend (v1 Phase 5) | React on Static Web Apps + C# Functions API | Supersedes Phase 5 (ADR-0005). |
| `systemd --user` service (v1 Phase 6) | Container Apps, deployed from Bicep | Supersedes Phase 6 (ADR-0005). |
| Terminal output | OpenTelemetry → App Insights, trace context propagated through Service Bus and Event Grid | One trace per email across every hop and both runtimes. |
| `pytest` on the laptop | Same tests inside the images in CI; emulator + Azurite in Compose locally | The test environment is the image. |

**Invariants that carry over untouched**, and that every stage plan must
re-state and re-test:
- Every label change is one atomic `messages.modify`.
- Three mutually exclusive states: `Processed`, `Error`, or neither.
- Every queue query is built from `STOP_LABELS`.
- Confidence comes from the renormalised first-token distribution, never
  from the model's self-report.
- No write path ships before undo exists and has been rehearsed against
  real mail.
- Scope widens in deliberate steps: the cloud starts read-only.

---

## 5. Service-by-service justification

| Service | Replaces | Genuinely earns | Honestly for learning | Tier |
|---|---|---|---|---|
| **Service Bus** | the poll loop's work list, the hand-rolled dead-letter count | Retries and dead-lettering I no longer write; a buffer while the worker is scaled to zero; the KEDA signal | At 18/day the buffer is barely exercised | **Basic** (ADR-0002) |
| **Event Grid** | nothing in v1 | Fan-out without Service Bus Standard; new subscribers plug in without touching the worker | Today there is one subscriber. The value is the seam for future ones (RAG indexer, metrics) | Basic, per-operation (ADR-0012) |
| **Logic Apps** | nothing in v1 | Notifications without writing an email client; push-triggered, so no polling cost | Mostly. The real lesson is *Functions vs Logic Apps*, which comes up constantly in integration work | Consumption (ADR-0013) |
| **Functions (C#)** | nothing in v1 | A public HTTPS endpoint for Pub/Sub that doesn't need the worker running; timers; the UI's API | The C# itself (ADR-0001) | **Flex Consumption**, isolated .NET 10 (ADR-0014) |
| **Container Apps + KEDA** | the laptop being on | Scale to zero; runs with the lid closed | KEDA at max 1 replica is a toggle, not autoscaling. Be honest about that | Consumption |
| **ACR** | nothing | Nothing GHCR doesn't also give, *except* managed-identity pulls (see ADR-0008) | Mostly | Basic, created and destroyed with Bicep (§8) |
| **AI Foundry** | local Ollama | Not depending on the laptop | Model deployment and evaluation on a managed platform | Pay per token, *if* S0 passes |
| **Table Storage** | the JSONL log | Concurrent writers; queryable from the API | Partition-key design | Standard storage, shared-key access disabled |
| **Key Vault + managed identity** | `data/token.json` | Required. There is nowhere else to keep the token | — | Standard, RBAC mode |
| **App Insights + OpenTelemetry** | reading logs in a terminal | Distributed tracing across the queue and the events | Most of the dashboards | Free allowance, daily cap set |
| **Static Web Apps** | the v1 Phase 5 frontend | Hosting and auth with no server | React, if new to me | **Free** (ADR-0003) |
| **Entra ID** | nothing (v1 had no login) | Required as soon as the UI is on the internet | App registrations, roles | Free |
| **Bicep + deployment stacks** | nothing | Reproducibility; teardown as cost control | — | free (ADR-0011) |
| **azd** | hand-written deploy scripts | `up` / `down`, per-environment values | Its conventions | free |
| **GitHub Actions + OIDC** | running tests by hand | No stored cloud credentials | Workload identity federation | free tier |
| ~~**API Management**~~ | — | **Nothing here.** Static Web Apps already fronts the only API, for its only user | — | **Not used** (ADR-0009) |

---

## 6. Decisions already taken

Each is an ADR; the summaries are here so this document reads standalone.

| ADR | Decision |
|---|---|
| [0001](adr/0001-polyglot-split.md) | C# integration layer, Python classifier worker, typed message contract between them |
| [0002](adr/0002-service-bus-basic-tier.md) | Service Bus Basic: queues only, no duplicate detection, so one consumer + `Agent/Processed` |
| [0003](adr/0003-swa-free-plan-role-gated-auth.md) | Static Web Apps Free; access gated by an invited role, not a tenant-restricted provider |
| [0004](adr/0004-backlog-classified-locally.md) | *Superseded by 0015.* The backlog is classified locally on the measured config; the cloud only ever handles new mail |
| [0005](adr/0005-v1-phases-superseded.md) | *Superseded by 0015.* Phase 4 built locally with queue-shaped seams; Phases 5 and 6 superseded by the Azure stages |
| 0006 | *Pending S0:* hosted (Foundry) vs self-hosted model |
| 0007 | *Pending, before S3:* which runtime owns Gmail I/O |
| [0008](adr/0008-identity-only-no-keys.md) | Managed identity and scoped RBAC between all Azure resources; local auth disabled everywhere |
| [0009](adr/0009-no-api-management.md) | API Management considered and not used |
| [0010](adr/0010-compose-over-aspire.md) | Docker Compose for local orchestration; .NET Aspire deferred |
| [0011](adr/0011-bicep-deployment-stacks.md) | Bicep for all infrastructure, deployed as deployment stacks |
| [0012](adr/0012-event-grid-for-events.md) | Commands on Service Bus, domain events on Event Grid |
| [0013](adr/0013-logic-apps-for-notifications.md) | A Consumption Logic App for notifications only; Functions hold the logic |
| [0014](adr/0014-functions-flex-isolated-net10.md) | Functions on Flex Consumption, isolated worker model, .NET 10 |
| [0015](adr/0015-phase4-cut-backlog-deferred.md) | Phase 4 ends at one live batch; the backlog is deferred and stays local; S3 is the planned finish line |

**Budget ceiling: a few dollars a month in steady state.** That rules out
every SKU with a fixed monthly fee unless it is created for a session and
destroyed afterwards. §8 has the arithmetic.

---

## 7. Open questions — the spikes come first

Ordered by how much they could change the design. The first stage (S0)
exists to answer the first three.

1. **Does any Foundry deployment return first-token logprobs with enough
   alternatives?** The confidence rule needs the top-20 distribution over a
   single-letter answer. Not every hosted model exposes logprobs, and some
   cap `top_logprobs` well below 20. If none qualifies at an acceptable price,
   the hosted option is dead, and that is decided by the hard rule, not by
   cost. *Decides ADR-0006.*
2. **How fast is `llama3.1:8b` on a Container Apps consumption container?**
   The laptop measures 2.6s per call at `body_chars=300`. Container vCPUs may
   be slower. The consumption profile tops out around 4 vCPU / 8 GiB (verify
   in S0), and the 8B quantised model needs most of that memory.
3. **Cold start.** At 18 messages a day spread across the day, a
   scale-to-zero worker cold-starts on almost every message. With a
   self-hosted model that means loading a ~5 GB model each time. Is that
   tolerable (it is email, so a minute's latency is fine) and does it stay
   inside the free grant? Options if not: batch the queue (wake every N
   minutes), or bake the model into the image versus a mounted volume.
4. **Any new model has to be re-evaluated.** A Foundry model is a new model.
   The Phase 2 dev split is the instrument, the holdout is not touched, and
   the guards are pre-registered before measuring. The threshold
   T=0.8 does not transfer.
5. **Which side owns Gmail I/O?** Two shapes:
   - *Python worker owns all Gmail calls.* It keeps `gmail_client.py`'s write
     guard (an allowlist of API calls) as the only door, and C# only
     enqueues. But the DLQ handler and the UI's re-file action then need a
     path back into Python.
   - *C# owns all Gmail I/O; Python becomes a stateless
     `classify(message) → distribution` service.* That is cleaner, and closer
     to how a practice would build it, but it means porting the write guard,
     `classify_and_label()` and undo to C#.

   This is the most important boundary in the system and gets ADR-0007
   before S3. Current lean: the first shape, for as long as the second would
   be a port with nothing learned.
6. **The 7-day refresh token.** DESIGN.md → "OAuth: staying in Testing"
   already covers the cost on a laptop. In the cloud, a dead token stops the
   system silently. The `TokenExpiring` event (ADR-0013) warns me. The
   re-consent flow itself needs a redirect endpoint and a Key Vault write, so
   the UI has to own it.
7. **Pub/Sub push authentication.** The webhook is a public endpoint. It
   must validate the OIDC token Google signs the push with, or anyone can
   enqueue work.
8. **Table Storage key design for undo.** `undo_run.py` queries by time
   window. A partition per day (or per run) makes that a bounded scan; the
   wrong choice makes it a full-table scan.
9. **Container image pulls without a credential.** GHCR is free but has no
   Azure managed identity. A *public* image needs no credential, which is
   fine as long as nothing secret is baked into it. A private one would be
   the single stored credential in the system. The alternative is ACR with
   an `AcrPull` role, at ~$5/month. Decide in S2; recorded as the known
   exception in ADR-0008.
10. **Tooling around deployment stacks** (ADR-0011). Confirm in S0:
    - Does `what-if` work for a stack deployment? If not, CI runs `what-if`
      as an ordinary group deployment of the same template.
    - Does `azd` provision through stacks? If not, CI runs `az stack group`
      directly and `azd` only deploys the apps.
11. **Notification channel for the Logic App.** A personal Outlook.com
    connector, a push service, or email via a connector that needs its own
    OAuth connection. Whichever it is, the connector's auth is a Logic Apps
    API connection, a credential managed outside Bicep. Decide in S3.
12. **Region.** Flex Consumption, Static Web Apps and the chosen Foundry
    model are not available in every region. Pick one region where all of
    them are, before S2.
13. **Gmail access through MCP.** Reported by the human on 2026-11-29 and
    not yet verified: Google requires mail connections to go through MCP
    by early 2027. If it is true, everything behind `app/gmail_client.py`
    is refactored, and question 5 is reopened. Research it before S0 is
    planned: the source, the date, what it covers (is the REST API
    retired, or only new clients?), and whether v1 has to move first.

---

## 8. Cost

Volume, from `docs/BACKLOG.md`: **~18 messages a day, ~540 a month.** At
that rate almost everything serverless stays inside its free allowance.

**Steady state:**

| Service | Choice | Monthly |
|---|---|---|
| Functions | Flex Consumption (free grant: 250k executions, 100k GB-s) | ~$0, plus pennies for its storage account |
| Service Bus | Basic, per-operation | pennies |
| Event Grid | Basic, per-operation, a few thousand events | ~$0 (verify the free allowance) |
| Logic Apps | Consumption, push-triggered, a handful of runs | pennies |
| Container Apps + KEDA | Consumption, scale to zero | ~$0 (180k vCPU-s and 360k GiB-s free per month) |
| Foundry (if chosen) | pay per token, ~0.5M tokens | likely cents; confirm against the model chosen in S0 |
| Table Storage, Key Vault | per operation | pennies |
| App Insights / Log Analytics | free ingestion allowance | ~$0 with a daily cap |
| Static Web Apps | Free | $0 |
| Entra ID | free tier | $0 |
| GHCR, GitHub Actions | free tier | $0 |

**The traps.** Each of these would break the budget alone:
- **ACR has no free tier**, about $0.167/day (~$5/month) for Basic. Create it
  with Bicep for the sessions that teach it and destroy it afterwards; a
  weekend costs about 35¢.
- **Service Bus Standard** has a monthly base fee. It is only needed for
  topics, sessions or duplicate detection. ADR-0012 gets fan-out from Event
  Grid instead.
- **Static Web Apps Standard** is only needed to restrict sign-in to one
  tenant. ADR-0003 avoids it.
- **Private networking.** Private endpoints and VNet integration are the
  usual way a few dollars becomes thirty. Design them on paper, deploy them
  briefly in `dev` if at all.
- **Polling triggers.** A Logic App on a polling trigger bills every poll,
  including the ones that find nothing. ADR-0013 uses push (Event Grid)
  triggers only.
- **A forgotten `dev`.** Ephemeral only works if it's destroyed. `azd down`
  at the end of every session; the budget alert is the backstop.

**Guards:** an Azure budget alert at $5 from the first deployment.
**Alerts warn; they don't stop spending.** Also check whether my employer's
Visual Studio subscription includes monthly Azure credit. Partner
consultancies often provide one, and if so the budget question mostly
disappears.

**The backlog** (ADR-0004). 18,668 messages × 2.6s ≈ **13.5 hours** of
inference on the laptop, which costs nothing and uses the exact model and
hardware the eval measured. In the cloud, if a container matched the laptop's
speed, it would be ~194k vCPU-s and ~390k GiB-s: just over one month's free
grant, so a dollar or two, or free if split across two calendar months. On
Foundry it is ~19M tokens, a few dollars on a small model. None of these is
expensive. The local run wins because it is the configuration that was
measured. *Deferred 2026-12-02 (ADR-0015):* v1 does not run it. It stays
local whenever it runs.

---

## 9. Stages

Named S0–S6 so they can't be confused with v1's Phases 0–6. Each gets a plan
document and a gate before it starts, following the same template as the v1
phase plans. Sizes are relative, not promises.

**Precondition: v1 Phase 4 is complete**, as cut by its A13 (ADR-0015): one
reviewed live batch of 50. The backlog is deferred, and it is never processed
in the cloud.

**S3 is the planned finish line** (ADR-0015). Whether to start S4-S6 is
decided at S3's gate.

### S0 — Spikes, and first Bicep
Answer §7 questions 1–3, 10 and 12. Throwaway resources, **each one declared
in Bicep**, even here: a 30-line template for one Container App is the
cheapest place to learn it. Destroyed the same day.
**Gate:** ADR-0006 records hosted vs self-hosted, with the measured latency,
cold start, logprob availability and cost behind it. The stack tooling
questions are answered.

### S1 — Containerise, locally
The dev container. A Dockerfile for the worker. Docker Compose with Ollama,
the Service Bus emulator and Azurite (check the emulator's current support
status first). A queue consumer is added, calling
`agent.classify_and_label`, the seam Phase 4 settled on (its A4). v1 built no
poll loop. OpenTelemetry instrumentation added, so
traces exist before there's anywhere to send them. CI builds the image and
runs `pytest` inside it.
**Gate:** a fresh clone opened in the dev container runs the full local
system in Compose, with no Azure account involved, and the test suite
passes in the image in CI.

### S2 — Infrastructure as code, cloud, read-only
The full `infra/` layout; `azd` environments `dev` and `prod`; the CI/CD
table in §3 working end to end, OIDC included. Every resource has local auth
disabled (ADR-0008). Key Vault holds a **`gmail.readonly`** token, so the
cloud is structurally incapable of modifying mail, exactly as Phases 0–2
were. The worker runs in dry-run, and the log lands in Table Storage.
**Gate:**
- `dev` destroyed and rebuilt from Bicep alone; deleting a resource from the
  template deletes it from Azure.
- A dry run over a fixed message window produces the same classifications
  as the local dry run (self-hosted), or an evaluated difference (hosted).
- `undo_run.py` can read the Table Storage log.
- A grep of the repo, the app settings and the CI secrets finds no
  connection string or key (§7.9's exception excepted, if taken).

### S3 — The C# integration layer
ADR-0007 is written *before* this stage's plan. Then:
- The webhook Function with Pub/Sub OIDC validation, the `history.list`
  cursor, `watch()` renewal on a timer, and the DLQ handler. All on Flex
  Consumption, isolated .NET 10.
- The message contract between C# and Python gets a schema and contract
  tests on both sides.
- The Event Grid topic, the `MessageClassified`, `MessageDeadLettered` and
  `TokenExpiring` events, and the Logic App that turns the last two into a
  notification.

**Gate:**
- A worker forced to fail moves the message to the DLQ after N deliveries.
  The handler applies `Agent/Error` alone (dry-run: logs that it would), and
  I'm notified.
- A duplicated notification produces one classification.
- One trace in App Insights follows one email across every hop, events
  included.

### S4 — Writes in the cloud
Re-consent to `gmail.modify`, the deliberate step, as in Phase 3. Undo
rehearsed against real mail from the cloud log before the first live run.
**Open:** the Phase 4 file lock (`app/runlock.py`, A5) cannot see the cloud
worker, and peek-lock locks one message, not the mailbox, so this stage must
decide how a laptop `undo_run.py --apply` stops the worker re-classifying what
it reverts (e.g. pause the consumer first).
**Rehearsal (ADR-0015):** `agent.dead_letter` and
`agent.reconcile_needs_review` have never run on real mail. Whichever this
stage, or S5, first calls live is rehearsed on real mail first.
**Gate:** mirrors the Phase 3 gate. A live run, a review, and an undo of
that run that restores the mailbox exactly.

### S5 — Human in the loop
React on Static Web Apps, Entra role-gated, with the C# API. Needs Review
worklist sorted by confidence, re-file in one click writing a correction
record, metrics, status, and the re-consent flow from §7.6.
**Gate:** the v1 Phase 5 gate, translated:
- Every operation I've been doing by CLI is doable from the browser.
- An unauthenticated or un-roled request is rejected by the API itself, not
  just hidden by the UI.
- The Metrics view tells me something I didn't know.

### S6 — Running it
A week unattended. `Agent/Error` empty, Needs Review non-empty but not
overwhelming, spend under the ceiling, the token renewed through the UI at
least once after a `TokenExpiring` notification.

**After S6**, Future Enhancements become reachable in their Azure form: RAG
few-shot over corrections (an Event Grid subscriber indexing corrections into
Azure AI Search or a vector store), the triage agent with tools, and the
self-improving loop. Each one stays in Future Enhancements until it has a
plan of its own.

---

## 10. What would change this plan

- **S0 finds no hosted model with usable logprobs** → self-hosted only.
  Nothing else in the architecture moves, which is a property worth having.
- **Self-hosted inference is too slow or too cold in Container Apps** →
  hosted only, or a hybrid where the worker on the laptop is just another
  consumer of the same queue. That hybrid is a legitimate integration
  pattern, not a fallback, and it is also the natural way to run any future
  re-classification campaign over the whole mailbox.
- **Employer Azure credit exists** → the ACR and Service Bus Standard trade-
  offs relax, but the ADRs stand: they were chosen because nothing needed
  more, not only because of price. ACR with `AcrPull` would close §7.9.
- **Aspire's Python and Functions support matures by S3** → revisit
  ADR-0010.

---

## Sources (checked 2026-11-20)

- Functions in-process end of support, 2026-11-10:
  [migration guide](https://learn.microsoft.com/azure/azure-functions/migrate-dotnet-to-isolated-model),
  [AZ572838](https://mc.merill.net/message/AZ572838)
- Linux Consumption retirement 2028-09-30:
  [AZ499451](https://mc.merill.net/message/AZ499451);
  Flex Consumption grant: [Functions pricing](https://azure.microsoft.com/pricing/details/functions/),
  [Flex Consumption plan](https://learn.microsoft.com/azure/azure-functions/flex-consumption-plan)
- Container Apps free grant: [billing](https://learn.microsoft.com/azure/container-apps/billing);
  managed identity on KEDA scale rules:
  [Tech Community](https://techcommunity.microsoft.com/blog/appsonazureblog/scaling-options-in-azure-container-apps/3878282)
- ACR Basic daily rate: [service tiers](https://learn.microsoft.com/azure/container-registry/container-registry-skus)
- Service Bus tiers: [comparison](https://c-sharpcorner.com/blogs/azure-service-bus-basic-vs-standard-vs-premium-pricing-tiers)
  (secondary source; confirm against the official pricing page)
- Static Web Apps auth on the Free plan:
  [authentication](https://learn.microsoft.com/azure/static-web-apps/authentication-authorization),
  [custom authentication](https://learn.microsoft.com/azure/static-web-apps/authentication-custom)
