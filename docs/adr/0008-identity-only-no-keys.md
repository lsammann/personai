# 0008. Identity only: no connection strings, keys or SAS tokens

**Status:** Accepted (2026-11-20)
**Context:** `docs/LONGTERM_PLAN.md` §2, §3

## Context
Nearly every Azure service offers two ways in: a shared secret (connection
string, account key, SAS token, access key) or an Entra identity with a role
assignment. Most tutorials use the secret because it's one copy-paste.
Secrets leak, have to be rotated, and grant everything the key grants. A
role assignment is scoped, auditable, and has nothing to leak.

v1 already has one hard-won secret, the Gmail refresh token, and it is the
part of the system that needs the most care. The cloud version shouldn't add
more.

## Decision
- Every Azure-to-Azure hop authenticates with a **managed identity** and a
  **role assignment scoped as narrowly as the resource allows**. For
  example, the worker has *Service Bus Data Receiver* on the `classify`
  queue, not on the namespace.
- **Local auth is disabled on every resource that allows it**:
  `disableLocalAuth` on Service Bus, Event Grid, App Insights and the AI
  resource; `allowSharedKeyAccess: false` on storage; Key Vault in RBAC mode.
  That makes the rule enforced by the platform, not by discipline.
- Code uses `DefaultAzureCredential` in both runtimes: `az login` locally,
  the managed identity in Azure.
- **External secrets** (the Gmail OAuth client and refresh token) live only
  in Key Vault, read by managed identity. They are never in Bicep, app
  settings, CI variables or the repo.

## Alternatives rejected
- **Connection strings in app settings / Key Vault references.** Works and
  is common, but still a shared secret with namespace-wide power. Putting it
  in Key Vault moves the secret; it doesn't remove it.
- **Allow local auth but don't use it.** Then the rule is only a habit.
  Disabling it turns a mistake into a deployment failure.

## Consequences
- Role assignments become part of every Bicep module, and getting one wrong
  fails loudly at runtime (403), which is the intended direction of failure.
- Local development needs my own identity granted the same data-plane roles
  on `dev`, and the local emulators don't model RBAC. So "works in Compose"
  doesn't prove the permissions; S2's gate does.
- **Known exceptions, each to be decided explicitly rather than drifted
  into:**
  - *Container image pulls* (LONGTERM_PLAN §7.9): a public GHCR image needs
    no credential; a private one would. ACR with `AcrPull` avoids it, at a
    monthly cost.
  - *Logic Apps API connections* (§7.11): a managed connector to an email
    service holds its own OAuth connection outside Bicep.
  - *Pub/Sub push* is authenticated by Google's OIDC token, validated in the
    webhook. That's an external identity, not a stored secret.
