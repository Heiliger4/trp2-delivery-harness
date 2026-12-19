# Design

## Front door

`factory/frontdoor.py` implements Factory contract v1 (`describe`, `submit_order`, `order_status`, `deliver`) once,
behind two transports. **HTTPS** (`factory/server.py`): a hand-written MCP Streamable HTTP server at `/mcp`. Every
call is checked against Standard Webhooks headers with the `whsec_` secret; a timestamp more than 5 minutes off is
refused, and a repeated `webhook-id` gets the first answer back without acting again. **Relay** (`factory/relay.py`):
the harness connects out and loops `endpoint_inbox_next` → `endpoint_inbox_ack` → handle by kind (`call`, `health`,
`webhook`, `probe`) → `endpoint_reply`, with three polls waiting at once and growing, randomised waits after errors; an answered `message_id` is answered again
from memory if it is offered again. `submit_order` answers at once and runs the order in the background; the same
`order_id` twice is one order.

## Discovery and the mold

`factory/discovery.py` asks every person from `view` a role-tagged question bank (rules with exact numbers,
exceptions, approvals, date counting, reply style, systems and errors, scheduled jobs, what changes), in parallel
across people, up to 60 questions; with a model it adds follow-ups for vague answers. Every question and answer is
logged to `conversations/<product>/<order>.jsonl` (and copied into the product repo). For the refund desk,
`factory/mold.py` reads parameters out of the answers with patterns kept inside plausible bounds; each parameter
records the person and words that set it, or is marked **default** with the reason the harness chose it. Products no
template covers get their mold from the builder model (`factory/builder.py: analyse`), which must mark defaults too.
`mold.json` is what the code reads; `MOLD.md` is the same for people. A change order appends to `policy_history`
with its `effective_from` virtual time, so a ticket opened before the change keeps the old policy.

## Stages and routing

`factory/orders.py` runs: discover → analyse → implement → evaluate (gate) → deploy → `mark_build_complete`;
a change runs analyse-change → implement → evaluate → deploy beside → switch → `report_change_live`. Each stage run
is a ledger row (`ledger/ledger.jsonl`: product, stage, harness, model, tokens, cost, seconds, outcome, commit), and
each commit names its issue and its run and stage run. Routing, and why:

- **Arithmetic and policy never go to a model.** Refund amounts, day counts and approval limits are code
  (`app/decide.py`): same facts, same decision, checkable before release, free per delivery.
- **The refund desk is template-instantiated.** The worked case is fully specified, so a model adds cost and
  variance and nothing else. The template was written by a coding agent and is regenerated from the mold.
- **Unknown products** also get specific discovery questions written by the model, a practice test on recorded
  tickets (`factory/smoke.py`), up to four build tries with a judge, and a rebuild of rules, checks and code on a change
  order (`orders.py: change_generic`). If no version passes every check, the best one that never overpays and passes at
  least 40% is released marked ungated; otherwise every case goes to a person (`templates/safe_triage`).
- **Unknown products go to a builder model**, with the refund desk as a structural example, and a **different model
  family examines** them.
- **For the refund desk, change orders are read by patterns first** (milliseconds, repeatable); a model only when patterns read nothing.
  The change goes live in about a second, which is what the change score measures.
- **Customer text is read by rules**; a model, if configured for reading, may only add caution (flag injury or a
  legal threat, name a fault) and never sets an amount or an action.

## Where the checks live

Holdout cases live in `checks/` in the harness repository. They are never copied into a product repository
(products get `app/`, `appkit/`, the mold, conversations and issues only), never placed in a builder prompt, and the
gate runs them in a separate process against an exported copy of the candidate commit. When the gate fails, the
builder is told only the rule ids and which aspect was wrong (outcome, money, status), not the cases. Money cases run
k=3 times; the gate also checks invariants over 400 random cases on the mold's own policy (money out ≤ what was paid
plus shipping; anything above the limit waits for approval; nothing moves for R9 or R11 cases). After each release,
16 planted bugs are run against the checks and the result goes to `gate/mutation.jsonl`. For the refund desk the
cases were written from the client's own rules and worked examples (E1–E10, the change examples) plus boundaries.

## Deployment and the traffic channel

`factory/deploy.py` runs each released version as its own process on 127.0.0.1 from an immutable export of its
commit, with a shared per-run store (`app.sqlite`, WAL) so pending approvals survive a switch. The registry knows
every version, its health, and which is live. `factory/traffic.py` takes each `deliver`: a stored result for the
same `request_id` is returned as is; an in-flight one is awaited; otherwise the live version is chosen at arrival,
recorded as `served_by_version`, and given the deadline less a margin. If it cannot finish in time the channel
answers `deferred` within the deadline and lets the version finish. Every delivery is logged to
`deliveries/<run>.jsonl`. Webhooks (`approval.decided`, `refund.settled`) arrive at `/webhooks/<product>` (verified
with `world.webhook_secret`) or as relay items, and go to the live version.

Exactly once inside the app: decisions are stored under ticket + hash of what the customer said, so a re-sent
request returns the same decision and changes nothing; every money call carries an idempotency key from ticket,
line and action; an approval is claimed by its id before it acts, so a duplicate event does nothing.

## How a change goes live

The change order's text becomes a parameter patch; the mold gets a new version and `effective_from`; the code is
regenerated and committed; the gate runs (including the change's own cases); the new version starts beside the
old one; once it answers its health check the live pointer is switched in one assignment. Requests already sent to
the old version finish there; new ones go to the new version; the old process stops only when it holds no request.
Then `report_change_live` is called with the version and commit.
