# Email Agent — Design Doc (v1)

## Overview

A personal system that watches my Gmail inbox and automatically sorts mail
into a small set of labeled buckets, using a locally-run LLM (Ollama) for
classification. Controlled through a small local webapp (start/stop, config,
dry-run, one-off backfill, metrics). Built as a portfolio project — the goal
is to understand every architectural decision well enough to defend it in an
interview, not just to have it working.

**Framing note — this is a pipeline, not an agent.** The control flow is
fixed at design time: fetch → pre-filter → one LLM call → map result to
labels. The model returns a value; my code decides what happens next. That is
the correct choice for a single-decision task with a fixed action space —
a tool-calling loop would add latency, non-determinism, and evaluation
difficulty while buying no accuracy. Two genuinely agentic designs for this
problem are specified in Future Enhancements, along with the conditions under
which they'd start to pay for themselves. Knowing why the pipeline is right
here is the point; claiming the system is "agentic" when it isn't would
invite a question I couldn't win.

**Secondary goals for interview value:**
- Demonstrate a triggered, autonomous system with real write access and real
  blast radius — and the operational discipline that requires (idempotency,
  dry-run, failure semantics, an undo path)
- Demonstrate a measured classifier: a hand-labeled eval set, an accuracy
  number, and a calibration check — not "it feels about right"
- Demonstrate deliberate scoping decisions (why polling before push, why a
  log instead of a DB, why no fallback model yet, why per-message over
  per-thread)
- Leave a clear, natural extension path toward RAG (retrieval-augmented
  few-shot classification), event-driven infra (Pub/Sub), and a genuinely
  agentic triage loop as v2 work

**Terminology note:** in Gmail, "archiving" *is* removing the `INBOX` label.
Nothing is moved or deleted — the message simply stops appearing in the inbox
view and remains accessible via its `Agent/` label, All Mail, and search.
This doc uses **"remove `INBOX`"** throughout for precision.

---

## V1 Requirements

### Category taxonomy

Eight Gmail labels, all nested under an `Agent/` parent for visibility and
easy querying:

| Label | Definition | Keeps `INBOX`? | Model can output? |
|---|---|---|---|
| `Agent/To Action` | Requires a decision, payment, reply, or click from me — especially anything with a deadline | Yes | Yes |
| `Agent/Receipts` | A transaction already completed; record-keeping only, no action needed | No | Yes |
| `Agent/Bookings` | A reservation you hold for a future date — a flight, hotel, restaurant or event ticket | **Yes** *(Phase 2)* | Yes |
| `Agent/Updates` | Low-priority informational content, no action ever needed (newsletters, LinkedIn digests) | No | Yes |
| `Agent/Promotions` | Marketing/sales content trying to get me to buy something | No | Yes |
| `Agent/Personal` | Written by a real person directly to me, not automated or bulk mail — **plus, operationally, anything in a thread I'm part of** (see the reply rule) | Yes | Yes |
| `Agent/Needs Review` | Classifier confidence below threshold; holding label until I manually re-file it | Yes | No — applied by the app |
| `Agent/Processed` | Marker applied alongside every category label; means "successfully classified, never look again" | N/A (never affects inbox state) | No — applied by the app |
| `Agent/Error` | The system gave up on this message after repeated failures. Should always be empty | Yes | No — applied by the app |

**Two deterministic routing rules, both checked before any model call.** They
point in opposite directions and live together in `app/prefilter.py`, because
they answer the same question — can this be decided without an LLM?

| rule | matches | routes to | `INBOX` |
|---|---|---|---|
| sender allowlist | domain in `prefilter_domains.json` | `Agent/Promotions` | removed |
| **reply rule** | subject matches `^(Re\|Fw\|Fwd):` | `Agent/Personal` | **retained** |

**The reply rule exists because the model reads `Personal` poorly** — 4 of 14
on the Phase 2 dev split, mean `p(Personal)` 0.302, and one human-written reply
archived as `Promotions` at 0.925 on the holdout. The labelling rule ground
truth was built with is *"a human wrote it → `Personal`"*, chosen precisely
because it is decidable from the text. The rule moves that decision into code,
where it is decidable exactly.

**Its discriminator is "am I in this thread", not "did a human type this."**
Those come apart on automated replies — a ticketing auto-response, a support
survey answering a query I sent — and those are still wanted in the inbox,
because they exist only because I started something. That is why the label's
operational meaning is wider than its description above, and why the eval
reports the gap (`label_exact` against `rule_action_correct`) rather than
hiding it. The model's own description is untouched, and stays accurate for
what the model sees: rule-routed mail never reaches it.

**`labels_remove` is empty, and that is the whole safety argument.** The rule
can only ever move a message *into* the keeps-`INBOX` set, so it cannot create
the one error that costs anything. Its worst case is clutter. Re-scored across
all 14 Phase 2 runs on both splits — 28 scorings — it removed a costly error in
four and **increased clutter in none**, because the messages it newly keeps
were already being kept by the model.

**Measured on 200 messages, which is a weak estimate and is treated as one.**
15 subjects match; all 15 are mail that should stay visible, 13 of them
human-written. `Re:` is cheap for automated mail to produce, and auto-responders
are likely over-represented in an 18,668-message backfill relative to genuine
replies, so the rule ships with `source: "reply"` in the logbook and a live
measurement plan. The stricter version — `Re:` **and** no `List-Unsubscribe`
header — needs a header the message cache does not store. See `docs/BACKLOG.md`.

**Three mutually exclusive mailbox states.** `Agent/Processed` and
`Agent/Error` are the two labels that take a message out of the work queue,
and a message carries at most one of them: `Processed` (classified),
`Error` (gave up), or neither (unprocessed, will be retried). They are kept
separate rather than layering `Error` on top of `Processed` for three
reasons: requeuing a message after the underlying bug is fixed means removing
one label instead of two — and under the layered scheme, stripping only
`Agent/Error` would leave it silently invisible forever; the exclusivity is an
invariant a test can assert, where an implication is not; and `Processed`
keeps meaning exactly one thing, so dead-lettered mail does not inflate the
processed count in the Metrics view. The cost is that every queue query must
exclude both, which is why they live in a single `STOP_LABELS` constant in
`app/categories.py` rather than being retyped at each call site.

`Agent/Needs Review` is not a "real" category — it should be empty most of
the time. Every manual re-file out of it is a labeled example, captured by
the classification log (below) for future retrieval-augmented
classification.

**Label naming: spaces, and every query is quoted.** Labels are read in the
Gmail sidebar every day, so they are named the way they should read —
`Agent/To Action`, not `Agent/To-Action`. Two of the nine are multi-word; the
rest are single words and the question does not arise.

The obvious objection is that an unquoted space would split a search term. In
practice it does not: Gmail's `label:` operator resolves a multi-word label
name by longest match, verified against this mailbox — `label:Europe Planning`
returns exactly the label's 52 messages, `-label:Europe Planning` returns
exactly the complement, and reversing the words to `label:Planning Europe`
returns nothing, which is what proves the trailing word is being matched as
part of the name rather than as free text. Hyphens also work as substitutes for
spaces, so `label:Agent/To-Action` finds `Agent/To Action` anyway.

Regardless, **every query the app builds is quoted**, via `label_term()` in
`app/categories.py`. That is what keeps the naming a purely cosmetic decision:
a quoted term is unambiguous whatever the name contains, so no query in the
project has to know how a label is spelled. Nothing formats a label into a
query string at the call site.

**The action space is nearly binary, and that matters.** Three of the six
real categories (`Receipts`, `Updates`, `Promotions`) produce identical
behaviour: label it, remove `INBOX`. `To Action`, `Personal` and — since
Phase 2 — `Bookings` all keep it. So a To Action↔Personal confusion costs
nothing, while a `To Action` false negative means a missed bill. The
categories exist for retrieval and tidiness; the only decision with
consequences is *does this need to stay visible*. This asymmetry drives the
evaluation strategy and the asymmetric threshold rule below.

**`Bookings` moved into the keeps-`INBOX` set in Phase 2, on measurement.**
Every costly error in every run was a message the model had called `Bookings`,
and three rounds of prompt work took the over-prediction from 21 of 200 down to
10 while moving none of those messages at all. The taxonomy change removes the
failure mode by construction rather than by persuasion: three lost messages
became zero, for five extra messages in the inbox per 140. It is defensible on
its own terms too — an upcoming flight or appointment is something the reader
wants in front of them.

**The cost is that Receipts↔Bookings is no longer free**, and it is now the
system's residual exposure: the one costly error on dev is a United e-ticket,
`Bookings` truth, called `Receipts` at 0.970 because the subject says "Receipt"
and the sender is `Receipts@united.com`. Two prompt rounds were aimed at it
(`v4-format`, `v10-itinerary`) and neither fixed it — `v10` raised
`p(Bookings)` on that message ninefold, 0.027 → 0.238, and still lost to the
literal token. A reader should know the remaining exposure is "a booking that
looks like a receipt", not "a missed invoice".

**Why `Personal` exists.** The other five categories all describe
machine-generated mail — receipts, confirmations, newsletters, marketing,
bills. Human correspondence fits none of them, and forcing a choice among
five wrong options produces an arbitrary answer with arbitrary confidence.
The original plan was to let the confidence floor catch personal mail and
route it to `Needs Review`, but Phase 0 measured that failing: on a two-line
note from a friend, `qwen2.5:3b` returned `Updates` at **0.953** confidence.
It would have been silently archived. `Personal` keeps `INBOX`, so a
misfiling between it and `To Action` is operationally harmless — no attempt
is made to split personal mail into actionable and not.

### Scope of processing

- Process **all** inbox mail, not just Gmail's `category:primary` tab.
  Gmail's own Social/Promotions/Updates tabs are currently ignored by me
  entirely, so real actionable mail can hide there unseen — the agent should
  catch it.
- Query for unprocessed mail:
  `in:inbox -label:"Agent/Processed" -label:"Agent/Error" -in:sent -in:drafts -in:chats`
  — the two exclusion labels come from `STOP_LABELS`, never retyped.
- The sent/drafts/chats exclusions matter more for backfill than for the live
  poller, but they're applied in both for consistency — see Backfill.
- **Per-message, not per-thread.** Each message is classified independently.
  Gmail displays threads but stores messages, so a long conversation can end
  up with more than one `Agent/` label across its messages, and the thread
  will appear under both. Accepted deliberately for v1: the overwhelming
  majority of this inbox is single-message mail (receipts, promos,
  newsletters, confirmations) where threading never comes up. Thread-aware
  handling is a future enhancement.

### Labeling actions

For every successfully classified message, the agent applies, **in a single
`messages.modify` call**:
- `addLabelIds`: the chosen category label (or `Agent/Needs Review`), plus
  `Agent/Processed`
- `removeLabelIds`: `INBOX` — except for `Agent/To Action`, `Agent/Personal`,
  `Agent/Bookings` and `Agent/Needs Review`, which retain it. The set is
  `categories.KEEPS_INBOX`, never retyped at a call site

**One atomic call, not three sequential ones.** Gmail's `messages.modify`
accepts adds and removes together. Splitting this into separate calls means a
crash or API error between them can leave a message categorized but not
`Agent/Processed` — which makes it eligible for reclassification on the next
run and can leave it carrying two different category labels.

Removing `INBOX` is the agent's most consequential write action and the
mechanism behind the end-state goal: **the inbox only ever contains
`KEEPS_INBOX` mail — `Agent/To Action`, `Agent/Personal`, `Agent/Bookings` —
and `Agent/Needs Review` items.**

### Dry-run mode

A config flag (`dry_run: true`) that runs the full pipeline — fetch,
pre-filter, classify, decide labels, **write to the classification log** —
but applies no label changes and removes no `INBOX` labels. Intended actions
are reported to the webapp and to stdout.

This is not optional polish: the first backfill run touches 18,668 emails
(measured in `docs/BACKLOG.md`; the original estimate was ~3000), and the
model's accuracy has only been validated on a 200-message sample. Dry-run first,
inspect the log, then enable writes.

Because dry runs write to the log, the Metrics view works normally during a
dry run. This is the whole point — a dry run whose output vanishes to stdout
is much less useful than one you can query afterwards.

**Undo path — driven by the log, not by a label query.** *(Amended in
Phase 3, step 6; see `docs/PHASE3_PLAN.md` → A3.)* The first design swept
`{label:"Agent/Processed" label:"Agent/Error"}`, stripped every `Agent/`
label and restored `INBOX`. That fails in the backfill, which touches mail
the reader had already archived: a blind "restore `INBOX`" would un-archive
it. So every log row records the message's labels before the write
(`prior_labels`, as ids), the change actually made (`action`, the effective
change, so no `INBOX` remove appears for mail that was already archived), and
the labels Gmail reported afterwards (`labels_after`). `undo_run.py` reads the
rows in a window and puts each message back as it was before the agent first
touched it: every `Agent/` label gained since is removed, and `INBOX` is
restored only where the agent archived it, and never on mail now in Trash or
Spam. Each message is read, changed and verified before the next one starts,
with every call paced (Phase 4 step 6): at backfill scale, separate passes
would act on labels hours old. One atomic `modify_labels` per message,
planned against the labels it has *now*, so the reader's own changes in
between (a star, a hand archive) survive. Correction rows are skipped: undo
reverses the agent, not a re-file. `--verify` re-reads each message's labels
after its change. The label sweep is kept as a cross-check: a
labelled message with no log row is an **orphan**, reported and never
touched. The script was written, and rehearsed on throwaway mail, before
the first live run.

**Both labels, not just `Processed`.** This is the one real cost of the
three-state design above: an orphan sweep over only `label:"Agent/Processed"`
is incomplete. The consequence is mild — an `Agent/Error` message was never
archived and carries no category, so a missed one leaves a stray label on
mail still sitting in the inbox — but `undo_run.py` is the safety net for the
entire write path, so it is called out here and in the Phase 3 checklist.

**`undo_run.py` must be time-scoped.** An unscoped undo run, executed after
several good weeks, would dump thousands of correctly-archived emails back
into the inbox, so the time window is a **required argument with no
default**, capped at `undo.MAX_WINDOW` (24h). A longer run is undone in
pieces, newest first. The window is
matched on the log row's timestamp, when the agent changed the label.
*Amended in Phase 3:* it was first going to be Gmail's `after:` epoch, but
that filters on when a message was *received*. A 2023 message labelled by
today's backfill would fall outside `after:today`.

### Pre-filter (before calling the model)

Two deterministic rules, both in `app/prefilter.py`, checked in this order:

- **The reply rule, first.** A subject opening `Re:`, `Fw:` or `Fwd:` routes
  to `Agent/Personal` + `Agent/Processed` with `INBOX` **retained**, no LLM
  call made (`decision.decide_reply_hit()`). It can only move mail *into* the
  keeps-`INBOX` set, so its worst case is clutter, never a costly error. Added
  at the end of Phase 2 because the model reads `Personal` poorly and the
  holdout's one costly error was a human-written reply archived as
  `Promotions`. It runs before the allowlist so a `Re:` from an allowlisted
  domain stays visible. Logged with `source: reply`.
- **The sender-domain allowlist** (JSON list of known promotional domains). A
  match routes straight to `Agent/Promotions` + `Agent/Processed`, `INBOX`
  removed, no LLM call made.
- Anything matched by neither goes to the classifier with the six categories
  as options.
- The allowlist starts short and manually seeded, growing as I notice repeat
  senders that keep landing in Needs Review or get misclassified.
- Pre-filter hits are written to the classification log the same as model
  results, tagged with their source, so metrics account for them.

### Classification logic

The design below is what Phase 0 measured rather than what it assumed — the
spikes and their findings are recorded in `docs/PLAN.md`.

- **One forward pass, one token.** The six category definitions are mapped to
  letters `A`–`F` in the system prompt and the model is asked to reply with
  exactly one character. Called with `num_predict: 1`, `logprobs: true`,
  `top_logprobs: 20`.
- **Confidence is the renormalised token distribution, not a self-reported
  number.** Take the returned top-20 token distribution, keep the entries
  that are valid category letters, exponentiate the logprobs and normalise so
  they sum to 1. That yields a probability distribution over the six
  categories; the prediction is the argmax and the confidence is its
  probability. Any letter falling outside the top 20 gets probability 0 and
  the classification log records that it happened.
- **Single-token letter labels, not category names.** Category words tokenize
  into several tokens and their first tokens collide (`Receipts` and
  `Reminders` both begin `Re`), which makes the first-token distribution
  unreadable. Letters are reliably one token each.
- **No chain-of-thought.** Reasoning is not requested. Emitting reasoning
  first conditions the category on that reasoning, so the token distribution
  would measure agreement-with-its-own-argument rather than confidence in the
  answer. Phase 0 measured the accuracy cost of dropping it at roughly zero
  (identical scores on two of three models, one point worse on the third).
  The full six-way distribution goes into the classification log, which is
  more useful for debugging than prose would have been.
- **Category precedence rule, stated explicitly in the prompt.** Several
  emails legitimately belong to two categories — a flight receipt is both a
  Receipt and a Booking; a sale email from a shop I use is both Promotions
  and Updates. Without a tiebreak the model dithers and floods Needs Review
  with items where *either answer was fine*. The prompt states a fixed
  precedence: anything written by a real human is `Personal`; otherwise
  `To Action` beats everything; then `Bookings` over `Receipts`; then
  `Promotions` over `Updates`.
- **Confidence threshold is 0.8 — measured, Phase 2.** Below this →
  `Agent/Needs Review` instead of the argmax category. The starting value
  turned out to be right, but for a reason worth recording: T=0.6 maximises
  action accuracy (0.921) and archives **three** messages the reader wanted
  against 0.8's **one**. 0.8 is chosen deliberately at a small cost in
  accuracy, because missed mail is the intolerable error. Going higher buys
  nothing — the last remaining error sits at 0.970 confidence, so T would have
  to exceed 0.97, putting a third of all mail into review.
- **Asymmetric rule for `To Action` — built, and DORMANT on this model.**
  Independently of the argmax, if `p(To Action)` exceeds a second, much lower
  threshold (0.15), `INBOX` is retained.

  **Phase 2 measured it firing on zero messages.** At F=0.15 it fires on none;
  at 0.05 on two, neither of which needed saving; and the holdout sweep returns
  identical results at 0.05, 0.10 and 0.15. The cause is saturation: median
  confidence 0.982 and `retained_mass` 0.99997 mean the first-token
  distribution is nearly one-hot, so a message whose argmax is `Receipts`
  essentially never carries 15% residual mass on `To Action`. There is nothing
  for a floor to catch.

  **A reader must not assume this safeguard is operating.** The protection that
  actually exists comes from two other places: `Needs Review` on low
  confidence, and `KEEPS_INBOX`. The rule is kept because it costs nothing and
  a less saturated model would make it live again — but it is dormant, not
  active, and it replicated as dormant on data no tuning touched.

  Note also that the Receipts/Bookings coin-flip argument below no longer
  holds: `Bookings` now keeps `INBOX`.
- **The two thresholds are coupled: `confidence_threshold + to_action_floor`
  must be below 1.** The rule needs one category above the threshold and
  `To Action` above the floor *in the same distribution*, and a distribution
  sums to 1 — so if the two thresholds sum to 1 or more, no message can satisfy
  both and the rule is unreachable. At 0.8 and 0.15 the firing window is
  `p(argmax) ∈ [0.80, 0.85]` and `p(To Action) ∈ [0.15, 0.20]`, with the other
  four categories holding 0.05 between them: a near two-horse race, which is
  the bill-versus-receipt shape the rule is aimed at. Raising the threshold to
  0.9 without lowering the floor deletes the rule, and would do so silently —
  mail keeps flowing and `Needs Review` keeps working. `Config` rejects such a
  pair outright rather than letting it start.
- **Fixed letter mapping, not randomised.** See the label-bias note below.
- **Temperature does not affect reported logprobs** on this stack — measured
  identical to three decimal places at 0.5, 1.0 and 2.0. Pinned at `1.0`
  anyway to document the intent, but nothing depends on it. Note that
  repeated identical calls vary in the fourth decimal place, so confidence is
  reproducible to about three decimals, not exactly — do not assert exact
  equality in tests.
- **No second-model fallback in v1.** Low confidence goes straight to
  Needs Review rather than escalating to a stronger model. A deliberate cut.
- **Input consistency is a hard requirement.** The poller and the backfill
  must build the model's input from the same fields, fetched the same way —
  see Backfill for why.
- **Prompt input fields** (sender, subject, body truncation length) are tuned
  during build against the eval set rather than guessed here. The one
  constraint set in advance: the body budget is spent on `To Action` signal.
  A bill's due date is routinely below the snippet cutoff, and that is the
  one category where being wrong actually costs something. Phase 0 measured
  the cost of body text at roughly +74% latency on the 8B going from 300 to
  2000 characters — but those figures are optimistic: real bodies have a
  median of 7,445 characters, so 2000 covers only the 28th percentile. See
  `docs/BACKLOG.md`.

**Body extraction: prefer plain text, fall back to stripped HTML.** Measured
in Phase 2 (`scripts/measure_bodies.py`, and `docs/BACKLOG.md` → Body
structure): **23% of mail carries no `text/plain` part at all**, and the
original extractor's fallback returned raw HTML source for those — so nearly a
quarter of messages spent their entire truncation budget on `<td style="...">`
and reached the model carrying no readable words. The rule is now:

- Walk the MIME tree, keeping the **longest** `text/plain` and `text/html`
  leaves — longest rather than first, as a tie-break when one message emits
  several parts of the same type.
- **An attached message (`message/rfc822`, a forward "as attachment") is
  appended after the covering note**, with a forwarded-message divider,
  never merged into it and never allowed to lead. Gmail's default Forward
  inlines the original into the same part, note first — 100% of the forwards
  in this mailbox — so reading only the note would make one user action
  classify differently depending on which button was pressed. Order carries
  the meaning: truncation cuts from the start, so a friend forwarding a
  promotion stays `Personal`, while a friend forwarding an invoice keeps
  "invoice" and "due" in reach. Measured at 0 of 250 sampled messages, so this
  is consistency rather than a fix to an observed failure.
- Prefer `text/plain` — **unless it is really an HTML document.** Some senders
  ship the same markup under both MIME types; preferring plain then spends the
  whole budget on `<meta>` tags. A plain part opening with a doctype is
  stripped like HTML and recorded as its own `body_source`, `plain_markup`.
  1 of 64 sampled messages.
- **Stub fallback:** a `text/plain` part that is either under 200 *informative*
  characters, or declares itself ("this email is only available in HTML"),
  sitting beside more than twice its informative length in stripped HTML, is a
  placeholder rather than a body — use the HTML. It fails silently otherwise,
  since the result is indistinguishable from a short email.

  **Informative** means URLs and zero-width padding discounted. Measuring raw
  length measured neither side honestly: one real message carried 707 plain
  characters of which 361 were two tracking URLs, against 1,061 stripped HTML
  characters of which 104 were invisible preheader spacers — failing both the
  length test and the ratio test at once, so no threshold could have recovered
  it. The threshold itself remains at 200 and unmeasured; whether it should
  move is a question for the eval cache.
- **URLs are rewritten to their host** in the selected body. They are a median
  28% of a body and can exceed 90% of the visible budget, they tokenize close
  to worst-case, and on CPU-only inference prompt length *is* latency. The host
  survives because `account.proton.me` says something a `?qs=ABB7...` tracking
  token never can.
- HTML-only mail uses the stripped HTML.
- Stripping is a stdlib `HTMLParser` subclass — tags removed,
  `script`/`style`/`head` *content* dropped, entities decoded, whitespace
  collapsed. No dependency: `html2text` and BeautifulSoup buy table layout and
  link reference lists, all of which the truncation discards anyway.

This is model-input policy, not transport, so it lives in
`app/message_body.py` as a pure function rather than in `gmail_client`, and
`extraction_version` is recorded alongside `model`, `prompt_id` and
`body_chars` — a change to the stub threshold silently changes every
prediction, which makes runs either side of it incomparable.

**Known limit — attachments are invisible.** Gmail returns an `attachmentId`
rather than data for non-text parts, and the walk skips them, so nothing
binary enters the app. The cost is that a bill existing only as an attached
PDF is structurally undetectable: the classifier sees only the covering note.
In practice the covering note usually says "Invoice", which is enough — but
where it doesn't, that is a `To Action` false negative no prompt or model
change can fix. PDF text extraction is in Future Enhancements.

**Rejected in Phase 0: self-reported confidence.** The original design asked
the model to emit `{reasoning, category, confidence}` as schema-constrained
JSON, with `reasoning` first to ground the number. The schema mechanism works
exactly as claimed — 30/30 valid outputs, property order held every time — but
the confidence it produces is worthless. Measured as mean confidence when
right minus when wrong: `qwen2.5:3b` **−0.050** (inversely calibrated),
`llama3.2:3b` **0.000** (it emitted `0.900` for all nine emails, right and
wrong alike), `llama3.1:8b` **+0.017**. A 0.8 threshold would have caught
none of the errors. The renormalised token distribution on the same emails
gave gaps of 0.000 / 0.332 / 0.209 — a real signal on two of three models.

**Rejected in Phase 0: self-consistency sampling.** Running N samples and
measuring agreement is a legitimate calibration technique, but it costs N×
latency for a coarser, quantised signal that logprobs provide continuously in
a single pass. Kept only as a fallback if a future runtime cannot expose
logprobs.

**Known risk — label-position bias.** Models can favour a letter slot
independently of what sits in it, which would make "confidence" partly an
artifact of the alphabet. Phase 0 measured this by classifying identical
emails under three different letter→category mappings and checking whether
the predicted category stayed stable: `qwen2.5:3b` 5/11, `llama3.2:3b` 5/11,
`llama3.1:8b` **9/11**. The 3B models change their answer on half the emails
based on nothing but which letter a category sits at, which makes their
distributions untrustworthy regardless of how well-spread they look. The 8B's
two instabilities were both on genuinely ambiguous pairs (Updates/Promotions,
Bookings/Receipts), which is defensible behaviour rather than bias.

The mitigation, if a future model needs it, is **permutation averaging** —
classify under two or three mappings and average the distributions. It is not
used in v1 because it costs a multiple of the latency, and because three
passes on a 3B (12.6s) is slower than one pass on the 8B (9.9s) while
starting from a worse distribution. Permutation stability must be re-measured
whenever the model changes.

### Model selection

**Lead candidate: `llama3.1:8b`.** It is the only model tested that survives
all three Phase 0 screens — acceptable latency, a confidence signal that
separates right from wrong, and stability under letter permutation.

| Model | Latency (2000-char body) | Calibration gap | Permutation stability |
|---|---|---|---|
| `qwen2.5:3b` | 4.3s | 0.000 (saturated at 1.00) | 5/11 |
| `llama3.2:3b` | 4.2s | 0.332 | 5/11 |
| `llama3.1:8b` | 9.9s | 0.209 | **9/11** |

`qwen2.5:3b` is rejected outright: besides the saturated distribution, it
classified an energy bill reading "payment due 15 October" as `Receipts` with
`p(To Action) = 0.000` — a false negative on the one category that matters,
with no probability mass left for the asymmetric rule to catch it.

~~This is a **lead candidate, not a settled decision.**~~ **Settled in Phase 2
against 200 hand-labelled real messages**, and the Phase 0 screen turned out to
be directionally right to within three points — it predicted 0.818 stability
for the 8B and 0.455 for the 3B; the real figures are 0.850 and 0.443.

| measured on 200 real messages | `llama3.1:8b` | `llama3.2:3b` |
|---|---|---|
| accuracy | **0.743** | 0.393 |
| `To Action` recall | 14/24 | **0/24** |
| mean `p(To Action)` on real bills | 0.549 | 0.050 |
| permutation stability | **0.850** | 0.443 |

The 3B is disqualified: it never predicted `To Action` once in 200 messages and
collapsed onto two categories, predicting `Personal` for 113 against a truth of
16.

### What the shipped configuration measures at

`llama3.1:8b` + `v9b-bookings` + `body_chars=300`, at T=0.8 / F=0.15:

| | dev (n=140) | holdout (n=60), opened once |
|---|---|---|
| accuracy | 0.771 [0.70, 0.83] | **0.800** [0.68, 0.88] |
| **action accuracy** (keeps-`INBOX` vs archived) | **0.900** | **0.917** |
| costly errors — mail archived that should have been kept | 1 | **0** |
| `To Action` retention | 20/20 | 9/9 |
| calibration gap | +0.162 | +0.199 |

Those figures **include the reply rule**, which is what ships. Without it the
holdout reads 0.900 and one costly error — the human-written reply archived as
`Promotions` — and the calibration gaps are +0.157 / +0.166, computed over rule
routed messages the live system never sends to the model.

**Across all 200 labelled messages:** six-way 0.780; of the 55 messages that
should stay visible, **one is archived** (98.2% retention); **`To Action`
retention is 29/29**; 18 messages (9%) stay visible that could have been
archived; 32 (16%) go to `Agent/Needs Review` for manual filing. So roughly a
quarter of mail still needs the reader's attention — this removes about
three-quarters of the noise, it does not empty an inbox.

**Permutation stability on this exact configuration: 0.853 unchanged argmax,
mean TV 0.155** (`20260916T124103-b2ea63`, 600 calls over three letter
mappings). Measured on the shipped prompt rather than inherited from the
model-selection screen above, which ran on `v1` at 800 characters — the prompt
*is* the category descriptions, so a prompt change is exactly the kind of thing
that could reintroduce letter-position sensitivity. It did not.

**Read those against the ceiling, not against 1.0.** A blind second pass over
30 of the 200 messages reproduced the labeller's own judgement **28/30**
[0.79, 0.98] six-way and **30/30** [0.89, 1.00] on the keeps-`INBOX` collapse.
Ground truth is not perfect, and the six-way number cannot exceed roughly 0.93
however good the classifier is. The operational ceiling, however, is clean.

**The holdout showed no detectable inflation** — the point estimate rose rather
than fell, and the action matrix is identical — but at n=60 the interval
overlaps dev almost entirely, so the honest claim is "not detectable at this
sample size", not "none". Six prompt variants, a five-point body sweep and a
threshold sweep were all selected on dev; `docs/PHASE2_PLAN.md` records that
exposure in full.

### Error handling

Critical distinction: **a failure is not a low-confidence result.**

- **Low confidence** = a successful classification the model is unsure about
  → `Agent/Needs Review` + `Agent/Processed`, keeps `INBOX`. Resolved by me.
- **Failure** = Ollama unreachable, malformed JSON, invalid category name,
  or a Gmail API error → **apply no labels at all**, including *not*
  `Agent/Processed`. The message stays invisible to the system and is
  naturally re-attempted on the next run.

Conflating these would let transient infrastructure problems permanently
pollute the review queue with mail that was never actually classified.

Additional rules:
- Retry a failing message a few times (small delay between attempts) before
  giving up and moving on to the next one.
- A single message's failure must never halt a poll cycle or a backfill run.
- **Auth failure is the exception to that rule.** An expired refresh token
  (`invalid_grant`) is not a per-message problem and retrying it accomplishes
  nothing — every subsequent message will fail identically. It halts the run,
  sets `needs_auth`, and surfaces in the webapp. See Authentication & re-auth.
- Log failures to stdout and to the classification log.

**Dead-lettering a message that never succeeds.** This is the poison-message
problem from queue systems, in Gmail labels: because a failure applies no
labels at all, "never mark a failure as Processed" means a message
that *reliably* breaks the classifier — pathological encoding, an oversized
body, a prompt the model always fails on — is retried on every poll cycle
forever, and guarantees a backfill can never reach 3000/3000. After a
configurable number of cumulative failures (tracked in the classification
log, keyed by message id), the message is **dead-lettered**: it gets a
dedicated `Agent/Error` label — and *only* that label — and is skipped from
then on. `Agent/Error` is the dead-letter queue, and because Gmail labels
are the state, it is one you can actually go and read: `label:"Agent/Error"`. `Agent/Error` is the
stop signal in its own right, per the three mailbox states above; it retains
`INBOX`, because the system never established what the message is and so
nothing has earned the right to archive it. It deliberately does
*not* go to Needs Review: Needs Review means "the model was unsure",
`Agent/Error` means "the system could not process this", and keeping those
separate is the whole point of the distinction above. `Agent/Error` is
surfaced in the webapp and should be empty; anything landing there is a bug
to investigate, not mail to re-file.

### Needs Review reconciliation

When I manually re-file a message out of Needs Review, nothing tells the
system. The message already carries `Agent/Processed`, so the agent never
looks at it again, and `Agent/Needs Review` stays on it forever — meaning the
review queue only grows and "unresolved" stops meaning anything.

Each poll cycle therefore runs a cheap reconcile step before classification:

- Query `label:Agent/Needs Review` and find messages that *also* carry a real
  category label
- Remove `Agent/Needs Review` from them
- Write a **correction record** to the classification log: message id, what
  the model originally predicted (and at what confidence), what I chose
  instead

Those correction records are the highest-value data the system produces.
They're the prompt-tuning worklist in the Metrics view, and later they're the
seed corpus for retrieval-augmented few-shot classification. Without this
step, the correction event is unobservable and the model's original
prediction is lost the moment I re-file — the v2 RAG path would have nothing
to retrieve.

### Classification log (JSONL)

Every classification attempt appends one JSON object to a local `.jsonl`
file.

**Guiding principle: record the decision's inputs *and* its parameters.** A
row should carry enough to (a) recompute why a message was labelled the way
it was, and (b) segment any metric by anything that was tuned. Anything
tunable that isn't logged becomes a variable you cannot control for later —
if the model changes mid-backfill and the rows don't say which produced them,
the Metrics view silently averages across two models.

| Field | Why |
|---|---|
| `timestamp` | ordering, rotation |
| `message_id` | join back to Gmail; dedup |
| `sender`, `subject` | human-readable identification when reviewing |
| `source` | `model` / `prefilter` / `reply` / `correction` — prefilter and reply-rule hits never reach the model, corrections come from reconciliation. `reply` is added to `logbook.Source` in Phase 3 with the call site |
| `category` | the argmax |
| `confidence` | the winning probability |
| `distribution` | **all six probabilities.** The runner-up drives the asymmetric `To Action` rule, and a saturated distribution is only visible here |
| `retained_mass` | share of the returned top-20 that sat on category letters at all, before renormalising — the only thing separating a confident answer from a barely-engaged one |
| `model` | which Ollama model produced the row |
| `prompt_id` | which prompt template produced the row (`"v1"`), from `classifier.PROMPTS`. A **string**, not the integer version this started as: Phase 2 sweeps named variants, and `3` cannot be read back against a table of hypotheses. A category-definition edit is a prompt change and needs a new id; `classifier.prompt_hash()` is the backstop |
| `body_chars` | truncation length actually used |
| `confidence_threshold`, `to_action_floor` | the thresholds in force, so a past decision can be recomputed |
| `action` | labels added and removed — **always populated**, including on a dry run |
| `dry_run` | whether those labels were actually applied |
| `run_id` | stamped on every row of one invocation, so runs are separable |
| `run_kind` | `poll` / `backfill` / `eval` / `manual` — which invocation produced the row |
| `error` | failure reason, `null` on success |
| `note` | e.g. a category letter falling outside the returned top-20 |

**`retained_mass` is the counterweight to renormalising.** Confidence is
computed over the category letters only, which is the right question to ask —
the model is constrained to emit one letter, so `P(A | answer is a letter)` is
what a category probability means here, and mass on prose is an
instruction-following failure rather than category uncertainty. But it means a
response that put 6% of its mass on letters and 94% on prose reports the same
confidence as one that put 99% on letters, and would archive mail on that
basis. Recording the retained mass costs nothing and is unrecoverable
afterwards. Whether a floor on it should force `Needs Review` is a Phase 2
question, to be answered from the measured distribution rather than guessed
now.

**`action` and `dry_run` are two fields because they are two facts.** The
earlier design defined `action` as "labels added/removed, *or* `dry_run`",
which destroyed exactly what a dry run exists to show — what it *would* have
done. Dry-run inspection is one of the three reasons this log exists, so the
intended label sets are always recorded and `dry_run` says whether they were
applied.

**`run_id` and `run_kind` keep hand-runs out of the live numbers.** Trying
the classifier on twenty emails otherwise lands in the same file as real
traffic and quietly skews metrics like "% hitting Needs Review"; `eval`
keeps Phase 2's scoring runs out of them entirely. `run_kind` is orthogonal
to `source`: `source` says where a row's *answer* came from, `run_kind` says
which invocation produced it. Both are added up front because they are
uniquely lossy — a field introduced later is absent from every row written
before it, including the full dry-run backfill most worth segmenting.

*Consequence worth noting:* `run_id` weakens the argument below that
"bounding by run id isn't possible without a DB", so a run-scoped undo
becomes possible later. `undo_run.py` keeps its required time window with no
default regardless.

`model`, `prompt_id` and `body_chars` are the three tuning knobs Phase 2
iterates on. Without them in the row, a mixed log cannot be segmented and the
eval numbers become uninterpretable the first time something changes
mid-run.

This is **not** a database and doesn't undermine the no-DB decision below —
it's an append-only file with no migrations and no queries beyond "read it
all and aggregate", which is trivial at this volume. It exists because three
things in this design are impossible without it:

- **Threshold tuning.** Gmail labels retain none of the distribution, so once
  a label is applied the evidence is gone. Nothing can be tuned from label
  counts alone.
- **Dry-run inspection.** A dry run writes no labels by definition, so the
  log is the *only* record a dry run produces.
- **The correction corpus.** See reconciliation above.

Rotate by size or date. Volume is trivial (a few thousand rows for the full
backfill, then tens per day).

### Evaluation set

A one-off manual exercise, done **before** the first live run: hand-label
150–200 real emails, sampled across all five categories, and commit the
result (message ids and my labels — not message content) as
`eval/labeled.jsonl`. A script scores the current model + prompt against it.

Outputs:
- Overall accuracy and a confusion matrix
- **Recall on `To Action`** — the metric that actually matters, per the
  asymmetry noted in the taxonomy section. Everything else is cosmetic
  filing; a missed bill is not.
- A **calibration table**: predictions bucketed by reported confidence
  (0.5–0.6, 0.6–0.7, …) against measured accuracy in each bucket. This is
  what tells me whether 0.8 is a meaningful threshold or a decorative number.

Why this is in v1 and not deferred: it's roughly an hour of work, it's the
only thing that turns "I built a classifier" into "I built a classifier that
is 91% accurate with 97% recall on the category that matters", and it's the
regression check that makes it safe to change the prompt or swap the model
later. It also de-risks the first backfill more than dry-run alone does.

### Backfill (existing mail)

> **The volume figures in this section are wrong.** The real backlog is
> **18,668** messages, not ~3000, and it is concentrated in the last three
> years rather than spread thin. Measured against the live mailbox and
> recorded in `docs/BACKLOG.md`, along with body-length and sender-
> concentration data and three unchosen strategies. Nothing here has been
> revised yet — read that document before building this.

- Triggered manually via a **"Run Backfill" button** in the webapp — not
  automatic, not on first run.
- **Scope: all mail, not just the inbox.** Archived-but-unprocessed mail is
  included; reprocessing it is acceptable and desirable. Query drops the
  `in:inbox` constraint but keeps the rest:
  `-label:"Agent/Processed" -label:"Agent/Error" -in:sent -in:drafts -in:chats`
- **Excluding sent/drafts/chats is not optional here.** Without `in:inbox`
  narrowing the search, the query otherwise sweeps in my own outgoing mail
  and labels it as `Promotions`. The ~3000 estimate should be re-measured
  with the exclusions applied.
- Uses the **same `classify_and_label()` function** as the live poller — the
  only difference is the message source. No duplicated classification logic.
- **Same fetch format as the poller: `format=full`.** The earlier plan to use
  `format=metadata` for backfill would have meant the two paths classify on
  different inputs (metadata returns headers and snippet but no body), so
  accuracy measured during backfill wouldn't transfer to live operation, and
  the eval set would only be valid for one of the two paths. There's also no
  quota argument for it: `messages.get` costs 5 quota units regardless of
  format, so `metadata` saves bandwidth, not quota.
- Idempotent via `Agent/Processed` — safe to stop and re-run.
- **`batchModify` requires grouping and costs error granularity.**
  `batchModify` applies *one* set of label changes to up to 1000 message ids,
  so messages must be bucketed by (labels added, labels removed) — in
  practice, one call per category — rather than one call per message. It also
  returns no per-message result, so a partial failure can't be attributed to
  a specific message, which conflicts with the per-message retry rule above.
  Resolution: classify per message and accumulate results in memory, then
  flush writes per category bucket at the end of each page. If a bucket write
  fails, retry the whole bucket; nothing in it was marked `Processed`, so
  re-running is safe.
- Rate limits are not the bottleneck. Gmail allows 250 quota units per user
  per second (≈50 message fetches/sec), so 3000 fetches is about a minute.
  Serial local inference at a few seconds per message is the real constraint
  — expect a multi-hour backfill and design the progress UI for that, not for
  a spinner.
- Runs as a resumable background task with progress ("1400/3000") surfaced in
  the webapp — not a blocking synchronous call.
- **Should be run in dry-run mode first**, then inspected via the Metrics
  view before enabling writes.

### Concurrency

The live poller and the backfill job draw from the same unprocessed pool and
could double-handle a message if run simultaneously — producing two different
category labels on one message. They also share a single local model, so
running both concurrently just contends for the same serial resource.

V1 solution: **a real lock, enforced server-side.** A module-level state enum
(`IDLE` / `POLLING` / `BACKFILLING`) checked inside the endpoint handlers,
guarded by an `asyncio.Lock`. Requests that would violate it are rejected
with a clear error.

Disabling the buttons in the UI is presentation on top of that, not the
mechanism — a page refresh, a second browser tab, or a `curl` to the endpoint
ignores a disabled button entirely.

### No database in v1

Message state lives entirely in Gmail labels:
- "Unprocessed" = missing both `Agent/Processed` and `Agent/Error`
- "Unresolved" = has `Agent/Needs Review`
- "Broken" = has `Agent/Error`

A deliberate simplification — state Gmail already tracks for free doesn't
need duplicating locally, and there's no join, no transaction, and no
concurrent writer to justify a schema.

What *is* kept locally is the append-only classification log, because a Gmail
label records only the winning category — not the probability distribution
behind it, nor which model, prompt version or thresholds produced it, all of
which are needed for tuning. A JSONL file is the smallest thing that solves that. The point at
which it stops being enough — when the correction corpus needs similarity
search rather than sequential scanning — is exactly the point where the
vector store in Future Enhancements arrives.

### Webapp & control flow

- FastAPI backend + simple single-page frontend, same app as the agent logic.
- **Auto-starts idle at login** (launchd/systemd/Task Scheduler user service)
  — dashboard available whenever the laptop is open, no terminal needed.
- **Does not auto-start the live poller.** The loop only activates on "Start"
  in the webapp — explicit control over when something with write access to
  the inbox is running. "Stop" halts it; closing the laptop halts it too.
- **Start validates credentials before doing anything else.** If the refresh
  token is dead, Start does not launch a poller that will fail on every
  cycle — it returns `needs_auth` and the UI sends me straight into the
  consent flow.
- **Config / Settings view**, backed by a config file:
  - Poll interval (default: 1 minute)
  - Confidence threshold (default: 0.8)
  - Ollama model in use
  - Dry-run mode toggle
  - Max failures before `Agent/Error`
- **Config is held in memory as the single source of truth**, written through
  to disk on save — not re-read from disk each poll cycle. Re-reading per
  cycle races with the Settings page mid-write and can load a half-written
  file. Toggling `dry_run` while a backfill is running is rejected outright:
  a run that is half dry and half live is not something I want to have to
  reason about afterwards.
- **Run Backfill** button with progress display, locked out while the poller
  runs (see Concurrency).
- **Status view:** agent running or not, last poll time, recent actions,
  current `Agent/Error` count, Gmail connection state and days until token
  expiry.
- **Metrics view** (below).

### Authentication & re-auth

The OAuth flow lives in the webapp as ordinary routes, which is why the
client is registered as a **Web application** rather than a Desktop app. The
installed-app helper (`run_local_server()`) blocks, starts a second web
server of its own, and shells out to a browser — all awkward inside a FastAPI
request handler, and a poor fit for something that now runs weekly rather
than once.

- `GET /auth/start` — builds the Google consent URL and redirects to it
- `GET /auth/callback` — receives the code, exchanges it for tokens, writes
  them to `data/`, records the consent timestamp, redirects to the dashboard

Re-auth is therefore an ordinary web login: click, approve at Google, land
back on the dashboard connected. First-time setup and weekly re-auth are the
**same code path**, so there's no separate CLI bootstrap script to maintain.

Four behaviours make the expiry non-silent:

1. **Start gate** — Start checks credential validity first and returns
   `needs_auth` instead of launching a doomed poller.
2. **Reconnect Gmail button** — always present in the status view, for
   fixing it before it bites.
3. **Proactive warning** — the consent timestamp is recorded at
   `/auth/callback`, and since the window is a known 7 days the dashboard
   shows "Gmail access expires tomorrow — reconnect" from day 6. Turns a
   weekly surprise into a warning.
4. **Reactive catch** — a mid-cycle `invalid_grant` stops the poller, sets
   `needs_auth`, and logs it, rather than retrying every minute for a day.

The 7-day figure is an assumption to confirm empirically, since the
proactive warning depends on it.

### Metrics view

One page, reading two files (`eval/labeled.jsonl` and the classification
log). No database.

**From the eval set — is the classifier any good?**
- Overall accuracy and confusion matrix
- Recall on `To Action`, called out separately as the headline number
- The calibration table (confidence bucket → measured accuracy), which is
  what makes the 0.8 threshold defensible or exposes it as noise
- **Calibration gap** — mean confidence when right minus when wrong. A gap
  near zero means the confidence carries no information, whatever the
  accuracy says. This is the number that killed self-reported confidence in
  Phase 0 and it stays a first-class metric.
- **Permutation stability** — the fraction of eval messages whose predicted
  category is unchanged under a different letter→category mapping. Guards
  against the distribution being an artifact of label position rather than
  content.

**From the live log — what is it actually doing?**
- Volume per category over time; % of messages hitting Needs Review;
  failure and `Agent/Error` counts
- Recent classifications with the full six-way probability distribution
  shown, not just the winning score — this is also what makes a dry run
  inspectable, and the runner-up is often the interesting part

**The improvement surface — what should I fix next?**
- The list of corrections from reconciliation: what the model predicted, at
  what confidence, versus what I chose. Sorted by confidence descending, so
  confidently-wrong predictions surface first — those are the prompt bugs
  worth fixing. This list is the v1 tuning worklist and the v2 few-shot
  corpus.

### Handling `To Action` items day-to-day

Once an item is dealt with, remove `INBOX` from it manually (Gmail's archive
action). The `Agent/To Action` label persists, so `label:Agent/To Action`
remains a full searchable history of everything ever flagged. Pin that label
in the Gmail sidebar for quick access.

Known limitation: that view mixes still-pending and already-handled items
with no visual distinction. If that becomes annoying, an `Agent/Actioned`
label (as a second tag, not a destination) would allow
`label:"Agent/To Action" -label:"Agent/Actioned"` for outstanding items only.
Not built preemptively.

---

## Technical Stack

- **Backend:** Python, FastAPI
- **Gmail access:** `google-api-python-client` + OAuth. **Web application**
  client type — *not* Desktop/installed-app — with redirect URI
  `http://localhost:8000/auth/callback` (Google permits plain HTTP for
  localhost). Scope widens in steps: `gmail.readonly` through Phase 2,
  `gmail.readonly` + `gmail.labels` for label creation at the start of Phase
  3, then `gmail.modify` — required for changing a message's labels — once
  the label queries are verified.
- **LLM inference:** Ollama, local `llama3.1:8b` (chosen in Phase 2 — see
  Model selection), called for a single letter with `logprobs: true`;
  confidence is the renormalised first-token distribution (see
  Classification logic)
- **Frontend:** Plain HTML/JS single page to start
- **Config:** single JSON file on disk, loaded once at startup into an
  in-memory object, written through on save from the Settings page
- **Persistence:** append-only JSONL classification log. No database, no
  vector store in v1
- **Dependencies:** `pyproject.toml` + a lockfile, installed into a venv
- **Process lifecycle:** OS login item for the FastAPI server; in-app
  Start/Stop for the poll loop

### OAuth: staying in Testing, and what that costs

A Google Cloud project whose consent screen is left in **Testing** status
issues refresh tokens that expire after **7 days**. Publishing to Production
removes that, but publishing demands full branding — logo, app domain,
privacy policy, terms of service — and, for Gmail's restricted scopes, likely
verification. None of that is worth doing for a single-user personal tool.

**Decision: stay in Testing and accept weekly re-authentication.** I'm the
only test user; the cost is one browser round-trip a week.

The danger isn't the re-auth itself, it's that the default failure mode is
*silent*: the token dies, the poller starts erroring inside a background
loop, and nothing surfaces until mail visibly piles up. So the expiry is
handled as a first-class application state rather than an error — see
**Authentication & re-auth** under Webapp & control flow.

Two tokens are involved and only one is a problem:
- **Access token** (~1 hour) — refreshed silently by `google-auth` on every
  call. Never visible.
- **Refresh token** (7 days in Testing) — cannot be renewed programmatically.
  Re-consent requires a human in a browser, so genuinely automatic recovery
  is impossible. Automatic *detection* plus one-click repair is the goal.

Expect the "unverified app" warning on **every** re-consent, not just the
first (Advanced → Go to email-agent). Unavoidable in Testing.

### Secrets & config hygiene

- `data/` is gitignored. Commit **`config.example.json`** at the repo root so
  a fresh clone has a template.
- OAuth client credentials and the stored token file must **never** be
  committed — both live in gitignored `data/`, documented in the README.
- `eval/labeled.jsonl` stores **message ids and my labels only**, never
  message content, so it's safe to commit.

---

## Repo Structure

Single repo — the agent is not a separate service, it's a background task
inside the same FastAPI app the webapp uses, sharing the Gmail client, Ollama
client, and config. Splitting into multiple repos would mean duplicating
shared code for no benefit at this scale.

Files marked `(Phase N)` do not exist yet; everything else does.

```
email-agent/
  app/
    main.py             # FastAPI app + routes ONLY — thin, no logic
    agent.py            # (Phase 3) classify_and_label(); poll loop + reconcile (Phase 4)
    decision.py         # pure decision logic: distribution -> labels
    categories.py       # the six categories, letter mapping, label names
    classifier.py       # Ollama calls, prompt registry, distribution parsing
    auth.py             # OAuth routes, token storage, credential validation
    gmail_client.py     # message fetching; atomic messages.modify (Phase 3)
    message_body.py     # pure: plain-vs-HTML choice, stripping, EXTRACTION_VERSION
    prefilter.py        # the reply rule and the sender-domain allowlist
    logbook.py          # append/read the JSONL classification log
    config.py           # load/save config, defaults, in-memory state
    evalset.py          # pure: eval sample strata, drawing, splits, weights
    evallabel.py        # pure: label records, corrections, cache, recheck draw
    evalrun.py          # eval predict: Ollama calls, results files
    evalscore.py        # pure eval scoring: accuracy, action matrix, calibration
    backfill.py         # (Phase 4) paginated sweep, resumable, progress tracking
    metrics.py          # (Phase 5) aggregate log + eval results for the Metrics view
  frontend/             # (Phase 5) dashboard: status, start/stop, settings, metrics
  eval/                 # data only, no code (see docs/PHASE2_PLAN.md, A8)
    sample.jsonl        # the stratified sample plan
    strata.json         # strata and the pinned frame window
    labeled.jsonl       # hand-labeled eval set (message ids + labels, no content)
    recheck.json        # the pinned blind-recheck draw
    results/            # one JSONL per eval run
    RESULTS.md          # every run, scored and annotated
  scripts/
    label_eval.py       # sample / label / recheck / verify CLI
    run_eval.py         # predict / score CLI
    setup_labels.py     # (Phase 3) idempotent label creation (check-then-create)
    undo_run.py         # (Phase 3) log-driven undo of a time window — window REQUIRED
    rehearse_undo.py    # (Phase 3) labels the tagged throwaway mail the undo rehearsal uses
    smoke_classify.py   # live plumbing check of the classifier against Ollama
    measure_*.py        # mailbox and extraction measurements behind docs/BACKLOG.md
    spike_*.py          # Phase 0 throwaway spikes; exempt from ruff
  data/                 # config.json, oauth token, classifications.jsonl — gitignored
  tests/
  docs/
    PLAN.md             # phased build order and gates
    PHASE2_PLAN.md      # how Phase 2 was built, amendments, and its results
    BACKLOG.md          # mailbox survey: real volume, ages, body lengths
  config.example.json
  prefilter_domains.json
  pyproject.toml
  DESIGN.md
  README.md
```

Two structural decisions worth stating, since the point of this repo is that
I can explain all of it:

- **`agent.py` exists so `main.py` stays thin.** The poll loop and the shared
  `classify_and_label()` need an owner. Without one they drift into
  `main.py`, which becomes the 600-line file that nobody can follow.
- **`decision.py` exists to keep the decision logic pure.** The
  distribution → labels mapping is the single most testable thing in
  the project, and it only stays that way if it lives apart from the Ollama
  and Gmail I/O. Putting it inside `classifier.py` next to network calls
  would quietly make it untestable.
- **It is named for what it holds, not for a pattern.** It was `rules.py`
  first; "rules" promises a collection of heterogeneous rules, where the
  file answers one question four ways — given an outcome, which labels? —
  and returns a `Decision`. Things that are not that shape stay elsewhere:
  backfill *consumes* decisions, and prefilter matching lives in
  `prefilter.py` with only its outcome arriving here.
- **`categories.py` exists so `decision` and `classifier` need not import
  each other.** It holds the six categories, the letter mapping, the label
  names and `STOP_LABELS`.

**Label creation must be idempotent** — Gmail errors when creating a label
that already exists, so `setup_labels.py` checks before creating and is safe
to re-run.

---

## Testing Strategy

Focused, not exhaustive — enough to catch real regressions without becoming a
maintenance burden on a solo project. Note the split: **tests** cover logic
correctness, the **eval set** covers model quality. They're different
questions and shouldn't be conflated.

**Worth testing:**
- Label decision logic in `decision.py`: given a distribution + thresholds,
  which labels get applied and is `INBOX` removed? Includes the asymmetric
  `p(To Action)` rule firing even when the argmax is a different category.
  (Pure function, test it thoroughly.)
- Distribution renormalisation: letters outside the top-20 treated as zero,
  normalisation summing to 1, argmax selection, and the case where no valid
  category letter appears at all. Also pure, also worth testing thoroughly.
- Classifier output parsing: missing `logprobs` in the response, an empty
  top-20, whitespace-prefixed token variants (`"A"` vs `" A"`), confidence
  at/above/below threshold. Assert approximate equality on probabilities —
  repeated calls vary in the fourth decimal.
- Pre-filter matching: domain allowlist hits and misses
- Dry-run mode: asserts that **no write calls** are made — the most valuable
  single test here, given the blast radius of a bad backfill
- Reconciliation: a message with both `Needs Review` and a real category has
  `Needs Review` stripped and a correction logged
- Dead-lettering: after N failures, `Agent/Error` alone is applied and the
  message is skipped thereafter — plus the invariant that no decision ever
  produces both `Agent/Processed` and `Agent/Error`

**Not worth testing:** the Gmail API client itself, Ollama's behaviour, or
the frontend. Gmail and Ollama calls get mocked; live behaviour is verified
by hand via dry-run against the real inbox, and model quality is measured by
the eval set rather than asserted in tests.

---

## Future Enhancements (out of scope for v1)

### Classifier quality
- **Permutation averaging** — classify each message under two or three
  letter→category mappings and average the distributions, cancelling out
  label-position bias. Measured as unnecessary for the chosen model in Phase
  0 (9/11 stable) and it costs a multiple of the latency, but it is the
  mitigation to reach for if a future model shows bias.
- **Semantic labels instead of letters** — possibly better grounded than
  arbitrary letters, but multi-token first tokens and prefix collisions
  (`Receipts`/`Reminders`) make the distribution hard to read. Only worth
  revisiting if letters prove to be the accuracy bottleneck.
- **Claude API fallback** — a second-tier check for low-confidence emails
  before giving up to Needs Review (Ollama → Claude → Needs Review). Cut from
  v1 to keep the escalation path simple to reason about first.
- **Retrieval-augmented few-shot classification** — embed the correction
  records from the classification log into a local vector store (Chroma + an
  Ollama embedding model) and retrieve similar past corrections as dynamic
  few-shot examples, layered on top of the static category definitions used
  in v1. The v1 reconciliation step exists specifically to make this
  possible.
- **Auto-growing sender allowlist** — suggest new promotional domains based
  on repeated corrections.
- **PDF attachment text extraction** — a bill that exists only as an attached
  PDF is currently invisible to the classifier, which sees only the covering
  note (see Classification logic → Known limit). Extracting the first page of
  `application/pdf` parts would close the one `To Action` false-negative class
  that no prompt or model change can reach. Cut from v1 because it needs a new
  dependency, a second Gmail call per message to fetch the attachment body,
  and a decision about how PDF text shares the truncation budget with the
  email body — three things whose cost should be justified by a measured miss
  rate from the Phase 2 eval, not assumed up front.

### Genuinely agentic versions
Both of these replace the fixed pipeline with a loop where the *model*
chooses the next action. Neither is warranted in v1, and both are worth
building later for the reasons given.

- **Triage agent with tools** — instead of one shot at a truncated body, give
  the model tools (`get_full_body`, `search_mail`, `get_thread`,
  `get_sender_history`) and let it decide what evidence it needs. An
  ambiguous message resolves as: fetch the body → search past mail from this
  sender → see I filed the last three as Receipts → classify accordingly. A
  clear message still resolves in one step with no tool calls. This is where
  the pipeline stops being the right answer — when classification needs to
  *gather evidence* rather than judge fixed input. It also solves two
  problems v1 just absorbs: body truncation losing a deadline, and having no
  way to use my own filing history.
- **Self-improving classifier loop** — an agent that reads the correction
  records, proposes a change (prompt edit, allowlist addition, sharpened
  category definition), scores it against the eval set, keeps it if accuracy
  improved and reverts if not, and repeats until it stops finding gains.
  Model-chosen actions, feedback from real measurements, model-decided
  termination. Only possible because v1 builds the eval set and the
  correction log first — which is the argument for building them now.

### Infrastructure
- **Event-driven trigger via Gmail Pub/Sub** — replace polling with push
  notification + pull subscription, removing the fixed-interval check.
  Polling ships first because it's simpler to build and debug; Pub/Sub is a
  deliberate v2 upgrade, not a missing requirement.
- **Thread-aware classification** — inherit an existing thread's `Agent/`
  label for new replies rather than reclassifying, and/or re-evaluate a
  thread's category when a reply changes its nature (a booking thread that
  later requests payment).
- **Remote/mobile access** — expose the webapp over Tailscale for phone
  access without public exposure; a thin mobile client is a further stretch.
- **Wake-triggered auto-start** (vs. login-only) — catching lid-open/wake
  events is more OS-specific and flakier; not needed for v1.

### Product
- **"Chat with your inbox"** — RAG-based search/Q&A over archived mail, built
  on the same vector store as the few-shot system.
- **`Agent/Actioned` label** — if distinguishing handled from pending
  `To Action` items becomes necessary.
- **Re-evaluate `Agent/Updates`** — it and `Promotions` produce identical
  behaviour, so if the distinction isn't earning its keep, merging them costs
  nothing operationally.

---

## Open Assumptions to Confirm During Build

- ~~**Final model choice.**~~ *Settled, Phase 2: `llama3.1:8b`. The 3B never
  emitted `To Action` once in 200 predictions and collapsed onto two
  categories; permutation stability 0.850 against 0.443. Phase 0's eleven-email
  screen predicted both figures to within three points.*
- ~~**Where the confidence threshold actually belongs.**~~ *Settled, Phase 2:
  T=0.8 measured (see above), and the `p(To Action)` floor stays at 0.15 but is
  **dormant on this model**.*
- ~~Prompt input fields and body truncation length~~ *Settled, Phase 2:
  `body_chars=300`, and prompt `v9b-bookings`. 300 beats 0 by 8 fixed / 0
  broken on `To Action` (p=0.008) and beats every longer setting on every axis
  — above 300 the boilerplate tail drags predictions toward `Promotions`. It
  also runs at 2.6s per call against 7.9s at 1500. Naming the input fields
  explicitly (`v4-format`) was tried and failed.*
- Initial seed list for the Promotions sender allowlist.
- **Whether `Personal` holds up on real mail.** *Phase 2: it holds up as a
  labelling rule — "did a person type this?" is decidable, and the blind
  recheck reproduced it — but the model reads it poorly: 4 of 14 on dev, mean
  `p(Personal)` 0.302 on true `Personal`. Every dev error was free (all land in
  `KEEPS_INBOX`), but the holdout produced **one human-written message archived
  as `Promotions` at 0.925**, which is the failure mode that matters. Carried
  into Phase 3 as a watch item with a stated trigger — see `docs/PLAN.md`.*
- ~~Real backfill volume once sent/drafts/chats are excluded.~~
  *Measured: 18,668. See `docs/BACKLOG.md`. The backfill section has not yet
  been revised to match.*
- **Exact refresh-token lifetime in Testing status** — assumed 7 days.
  Confirm empirically, since the proactive expiry warning is timed off it.
