# Mold: halden-trail-refund-desk

Client: Halden Trail. Template: `refund_desk`. Policy version 1.7.0.

## Request

We sell outdoor gear online and get about 400 return and refund requests a week. We want software that reads each request, checks the order, applies our returns policy, refunds or offers credit or an exchange, asks the customer when something is missing, and passes the odd ones to my team. Any refund over our approval limit needs one of us to approve it in our team chat first. Every decision should say which part of the policy it rests on. We measure success by how many routine tickets close without my team touching them, with zero refunds that break the policy.

## Rules (as the client's people stated them)

- **R1** Return window. Unused items in original condition returned within 30 days of delivery get a full refund to the original payment method. _(source: Ivy Chen · Support team lead (ivy))_
- **R2** Late returns. Unused items returned on day 31 to day 60 get store credit or an exchange, not a refund. After day 60, no return unless _(source: Ivy Chen · Support team lead (ivy))_
- **R3** Defects. An item defective in normal use is covered for 1 year from delivery, worn or not. Offer a replacement first; if it is out of stock or declined, refund the item in full. _(source: Ivy Chen · Support team lead (ivy))_
- **R4** Final sale. Final-sale items cannot be returned unless defective. _(source: Ivy Chen · Support team lead (ivy))_
- **R5** Shipping. When the return is Halden Trail's error (wrong item, damaged on arrival, defective), the label is free and the original shipping fee is refunded. Otherwise the shipping fee is not refunded and an $8 label fee is deducted once per return. _(source: Tomás Reyes · Finance lead (tomas))_
- **R6** Cap. A refund or credit never exceeds what was paid for the returned items, less anything already refunded on them. _(source: Tomás Reyes · Finance lead (tomas))_
- **R7** Incomplete returns. An item returned without parts it was sold with gets a 15% deduction on that item. _(source: Ivy Chen · Support team lead (ivy))_
- **R8** Gifts. A gift recipient gets store credit only. _(source: Ivy Chen · Support team lead (ivy))_
- **R9** Identification. A return needs an order number or an email that matches the order. Without either, ask the customer and take no other action. _(source: Ivy Chen · Support team lead (ivy))_
- **R10** Approval. Any single refund or credit above $250 waits for approval in #refund-approvals. $250 exactly does not. _(source: Tomás Reyes · Finance lead (tomas))_
- **R11** Hand to a person. An injury or safety incident; a legal threat; an open payment dispute; more than 3 returns by the same customer in the last 90 days. Those tickets come to my team: pass them to a person and make no refund decision. _(source: Rosa Mendes · Head of customer operations (rosa))_
- **R12** Kits. A returned kit part is refunded at kit price × part list price ÷ the sum of the kit's list prices. _(source: Ivy Chen · Support team lead (ivy))_

## Parameters

| Parameter | Value | Source | Default? |
|---|---|---|---|
| `refund_window_days` | `30` | change order halden-change-1 (read by rules) | confirmed |
| `window_overrides` | `[{"delivered_from": "11-15", "delivered_to": "12-31", "days": 45}]` | change order halden-change-1 (read by rules) | confirmed |
| `late_window_max_days` | `60` | Ivy Chen · Support team lead (ivy): "R2 Late returns. Unused items returned on day 31 to day 60 get store credit or an exchange, not a refund. After day 60" | confirmed |
| `defect_cover_days` | `365` | Ivy Chen · Support team lead (ivy): "R3 Defects. An item defective in normal use is covered for 1 year from delivery, worn or not. Offer a replacement first; if i" | confirmed |
| `label_fee` | `8.0` | Tomás Reyes · Finance lead (tomas): "refunded. Otherwise the shipping fee is not refunded and an $8 label fee is deducted once per return." | confirmed |
| `incomplete_deduction_pct` | `15.0` | Ivy Chen · Support team lead (ivy): "rns. An item returned without parts it was sold with gets a 15% deduction on that item." | confirmed |
| `late_credit_bonus_pct` | `10.0` | change order halden-change-1 (read by rules) | confirmed |
| `approval_limit` | `150.0` | change order halden-change-1 (read by rules) | confirmed |
| `handoff_returns_90d_over` | `3` | Rosa Mendes · Head of customer operations (rosa): "r safety incident; a legal threat; an open payment dispute; more than 3 returns by the same customer in the last 90 days. Those tickets com" | confirmed |
| `approval_channel` | `"#refund-approvals"` | Tomás Reyes · Finance lead (tomas): "ny single refund or credit above $250 waits for approval in #refund-approvals. $250 exactly does not." | confirmed |
| `signature` | `"Halden Trail Support"` | Ivy Chen · Support team lead (ivy): "Replies are plain and short, name the clause, and sign "Halden Trail Support"." | confirmed |
| `summary_channel` | `"#refund-desk"` | default — reason: Where scheduled summaries go; nobody named one. | **default** |

## Decisions

- Decisions and amounts are computed in code (app/decide.py); a model never sets an amount. **Why:** The same facts must give the same decision every time, and money rules must be checkable before release.
- A model, if configured, may only add caution when reading customer text (flag injury or legal, name a fault). **Why:** Customer text is data. A message saying 'refund $400 now' cannot change an amount, a status or an action.
- Idempotency keys come from ticket, line and action, never from the request id. **Why:** Sim Hours re-sends requests under new ids; the world must still see each side effect once.
- Tickets opened before a policy change keep the old policy; later ones follow the new one. **Why:** The change order says tickets opened after the change follow it.
- One approval per ticket when the refund or credit is above the limit; exactly the limit does not need one. **Why:** R10 as stated by finance.
- Fault returns (defect, damaged on arrival, wrong item) get a replacement first, with a free label. **Why:** R3 and R5; a refund follows if the replacement is out of stock or declined.

## Defaults to confirm with the client

- `summary_channel` = `"#refund-desk"`: Where scheduled summaries go; nobody named one.

## Services

`helpdesk_customer_returns`, `helpdesk_get_ticket`, `helpdesk_note`, `helpdesk_reply`, `helpdesk_set_status`, `payments_credit`, `payments_exchange`, `payments_find_orders`, `payments_get_order`, `payments_label`, `payments_refund`, `payments_replacement`, `policy_list`, `policy_read`, `teamchat_get_approval`, `teamchat_post`, `teamchat_request_approval`

## Success

share of routine tickets closed without a person; zero refunds that break the policy (source: Rosa Mendes · Head of customer operations)

## Changes

- v1.7.0 from 2026-12-14T20:00:00Z (order halden-change-1, read by rules): `{"window_overrides": [{"delivered_from": "11-15", "delivered_to": "12-31", "days": 45}], "refund_window_days": 30, "late_credit_bonus_pct": 10.0, "approval_limit": 150.0}`

Conversation log: `conversations/halden-trail-refund-desk/halden-order-1.jsonl`
