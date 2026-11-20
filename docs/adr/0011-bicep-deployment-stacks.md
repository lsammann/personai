# 0011. Bicep for all infrastructure, deployed as deployment stacks

**Status:** Accepted (2026-11-20). The stack tooling details are confirmed in S0 (LONGTERM_PLAN §7.10)
**Context:** `docs/LONGTERM_PLAN.md` §3

## Context
Every Azure resource has to come from code. That's the rule that makes
teardown possible, which is the cost strategy, and makes `dev` and `prod`
provably the same shape.

Bicep is Azure's declarative infrastructure language. It compiles to ARM
JSON, the format every Azure deployment ends up as, and needs no state file:
Azure is the record of what exists.

Plain Bicep deployments run in **incremental mode** by default: they create
and update, but **never delete**. A resource removed from the template keeps
running and keeps billing. On a budget of a few dollars a month, that is
the most likely way to overspend.

## Decision
- All infrastructure is Bicep, written by hand from the resource reference
  docs, one module per concern, each module owning its resources' role
  assignments.
- It is deployed as a **deployment stack** per environment, with unmanaged
  resources set to be **deleted**. A stack tracks the resources it owns, so
  removing one from the template removes it from Azure.
- `what-if` runs before every deployment, and in CI on every pull request.

## Alternatives rejected
- **Terraform.** Widely used, including at some practices, and worth knowing
  exists. But it brings a state file to store, lock and protect, and its
  multi-cloud strength buys nothing on an Azure-only project. New Azure
  features also reach Bicep on day one.
- **Raw ARM JSON.** It's what Bicep compiles to, at roughly three times the
  length and much harder to review.
- **`az` CLI scripts.** Imperative, not safe to re-run, and the script
  describes steps rather than the resulting state.
- **Plain incremental deployments + `azd down` for cleanup.** `azd down`
  deletes the whole resource group, which is fine for ephemeral `dev` but
  not for removing one resource from `prod`.
- **Complete deployment mode.** Deletes anything in the resource group not
  in the template, including things it never created. Stacks scope deletion
  to what the stack itself owns.
- **Azure Verified Modules from the start.** A good library, increasingly
  standard, but it abstracts away the properties being learned. Adopt later,
  one module at a time, as an exercise.

## Consequences
- An infrastructure diff is an architecture diff, read before committing
  like any other.
- Deleting a line from a template deletes a running resource. `what-if`
  output on the PR is how that gets noticed *before* merge.
- Open until S0: whether `what-if` supports stack deployments directly, and
  whether `azd` provisions through stacks. The fallbacks are in
  LONGTERM_PLAN §7.10, and neither changes this decision.
