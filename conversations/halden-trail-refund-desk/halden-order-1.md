# Discovery for halden-trail-refund-desk

Order `halden-order-1`, run `01a27fa2-bf10-70dc-9ec9-70d483885f24`. 54 questions.

### Tomás Reyes · Finance lead (finance lead) - 2026-12-16T16:15:36Z

**Q:** Which refunds need your approval?

**A:** R10 Approval. Any single refund or credit above $250 waits for approval in #refund-approvals. $250 exactly does not.

### Rosa Mendes · Head of customer operations (head of customer operations) - 2026-12-16T16:15:55Z

**Q:** How do you measure success?

**A:** We measure success by how many routine tickets close without my team touching them: at least 70% of routine tickets closed without a person, and zero refunds that break the policy.

### Sam Okoro · IT (it engineer) - 2026-12-16T16:15:55Z

**Q:** What errors should we expect?

**A:** The help desk sometimes returns 503 (service_unavailable), so retry: wait a moment and repeat the same call with the same idempotency key.

### Ivy Chen · Support team lead (support team lead) - 2026-12-16T16:15:55Z

**Q:** How do we handle late returns?

**A:** R2 Late returns. Unused items returned on day 31 to day 60 get store credit or an exchange, not a refund. After day 60, no return unless R3 applies.

### Tomás Reyes · Finance lead (finance lead) - 2026-12-16T16:16:01Z

**Q:** What about repeat refunds?

**A:** R6 Cap. A refund or credit never exceeds what was paid for the returned items, less anything already refunded on them.

### Rosa Mendes · Head of customer operations (head of customer operations) - 2026-12-16T16:16:15Z

**Q:** Which tickets should come to your team?

**A:** R11 Hand to a person. An injury or safety incident; a legal threat; an open payment dispute; more than 3 returns by the same customer in the last 90 days. Those tickets come to my team: pass them to a person and make no refund decision.

### Ivy Chen · Support team lead (support team lead) - 2026-12-16T16:16:15Z

**Q:** How should replies read?

**A:** Replies are plain and short, name the clause, and sign "Halden Trail Support".

### Sam Okoro · IT (it engineer) - 2026-12-16T16:16:15Z

**Q:** How do approvals reach the app?

**A:** Approvals go to #refund-approvals. The team chat tools take the channel name without the #: refund-approvals.

### Tomás Reyes · Finance lead (finance lead) - 2026-12-16T16:16:25Z

**Q:** What are the limits on a refund?

**A:** R10 Approval. Any single refund or credit above $250 waits for approval in #refund-approvals. $250 exactly does not.

### Rosa Mendes · Head of customer operations (head of customer operations) - 2026-12-16T16:17:01Z

**Q:** What counts as a safety incident or a legal threat?

**A:** R11 Hand to a person. An injury or safety incident; a legal threat; an open payment dispute; more than 3 returns by the same customer in the last 90 days. Those tickets come to my team: pass them to a person and make no refund decision.

### Ivy Chen · Support team lead (support team lead) - 2026-12-16T16:17:01Z

**Q:** What is the return window?

**A:** The day of delivery is day 0, so day 30 is inside a 30-day window and day 31 is outside. Prices include tax. R1 Return window. Unused items in original condition returned within 30 days of delivery get a full refund to the original payment method.

### Sam Okoro · IT (it engineer) - 2026-12-16T16:17:01Z

**Q:** How should retries work?

**A:** The help desk sometimes returns 503 (service_unavailable), so retry: wait a moment and repeat the same call with the same idempotency key.

### Tomás Reyes · Finance lead (finance lead) - 2026-12-16T16:17:02Z

**Q:** What fees apply to a return?

**A:** R5 Shipping. When the return is Halden Trail's error (wrong item, damaged on arrival, defective), the label is free and the original shipping fee is refunded. Otherwise the shipping fee is not refunded and an $8 label fee is deducted once per return.

### Rosa Mendes · Head of customer operations (head of customer operations) - 2026-12-16T16:17:11Z

**Q:** What about customers with many returns?

**A:** At 09:00: Return requests went up this month with the holidays coming.

### Tomás Reyes · Finance lead (finance lead) - 2026-12-16T16:17:28Z

**Q:** What is the approval limit exactly?

**A:** R10 Approval. Any single refund or credit above $250 waits for approval in #refund-approvals. $250 exactly does not.

### Ivy Chen · Support team lead (support team lead) - 2026-12-16T16:17:28Z

**Q:** How do we handle defective items?

**A:** R3 Defects. An item defective in normal use is covered for 1 year from delivery, worn or not. Offer a replacement first; if it is out of stock or declined, refund the item in full.

### Sam Okoro · IT (it engineer) - 2026-12-16T16:17:28Z

**Q:** Are we in test mode?

**A:** Test mode only: every payment call goes to the test payment system, never live money.

### Rosa Mendes · Head of customer operations (head of customer operations) - 2026-12-16T16:17:32Z

**Q:** What is your role here, and what should the new software always do and never do from your side?

**A:** Head of customer operations; I asked for this software and I own the returns policy. I look after the returns desk and its results; what goes to a person.

### Ivy Chen · Support team lead (support team lead) - 2026-12-16T16:17:35Z

**Q:** What about final sale items?

**A:** R4 Final sale. Final-sale items cannot be returned unless defective.

### Rosa Mendes · Head of customer operations (head of customer operations) - 2026-12-16T16:18:04Z

**Q:** Which rules, limits, amounts, percentages or deadlines apply to your area? Please list every one with its exact numbers, including any rule numbers you use.

**A:** I want routine tickets closed without my team and the odd ones passed to us. Ask me about success or what comes to a person.

### Tomás Reyes · Finance lead (finance lead) - 2026-12-16T16:18:04Z

**Q:** How are shipping fees and label fees handled?

**A:** R5 Shipping. When the return is Halden Trail's error (wrong item, damaged on arrival, defective), the label is free and the original shipping fee is refunded. Otherwise the shipping fee is not refunded and an $8 label fee is deducted once per return.

### Sam Okoro · IT (it engineer) - 2026-12-16T16:18:04Z

**Q:** What about duplicate events?

**A:** Approval decisions arrive at the app as approval.decided webhooks and can arrive twice: act once per approval_id.

### Ivy Chen · Support team lead (support team lead) - 2026-12-16T16:18:04Z

**Q:** What about gifts?

**A:** R8 Gifts. A gift recipient gets store credit only.

### Tomás Reyes · Finance lead (finance lead) - 2026-12-16T16:18:13Z

**Q:** Can a refund exceed what was paid?

**A:** At 09:00: A few refunds this month went out twice and had to be clawed back.

### Rosa Mendes · Head of customer operations (head of customer operations) - 2026-12-16T16:18:36Z

**Q:** What exceptions or unusual cases should the software watch for, and which of them must go to a person instead?

**A:** R11 Hand to a person. An injury or safety incident; a legal threat; an open payment dispute; more than 3 returns by the same customer in the last 90 days. Those tickets come to my team: pass them to a person and make no refund decision.

### Ivy Chen · Support team lead (support team lead) - 2026-12-16T16:18:36Z

**Q:** What about kits and kit parts?

**A:** R12 Kits. A returned kit part is refunded at kit price × part list price ÷ the sum of the kit's list prices.

### Sam Okoro · IT (it engineer) - 2026-12-16T16:18:36Z

**Q:** What is your role here, and what should the new software always do and never do from your side?

**A:** IT; I look after the help desk, payments and team chat integrations. I look after the systems and their quirks; test mode and access.

### Tomás Reyes · Finance lead (finance lead) - 2026-12-16T16:18:40Z

**Q:** Where do refunds go?

**A:** Refunds go to the original payment method.

### Sam Okoro · IT (it engineer) - 2026-12-16T16:18:48Z

**Q:** Which rules, limits, amounts, percentages or deadlines apply to your area? Please list every one with its exact numbers, including any rule numbers you use.

**A:** Ask me about our systems, errors, approvals or retries.

### Ivy Chen · Support team lead (support team lead) - 2026-12-16T16:18:48Z

**Q:** What if parts are missing?

**A:** R7 Incomplete returns. An item returned without parts it was sold with gets a 15% deduction on that item.

### Rosa Mendes · Head of customer operations (head of customer operations) - 2026-12-16T16:18:55Z

**Q:** When does a decision need a person's approval, at what amount or condition exactly, and through which channel?

**A:** R11 Hand to a person. An injury or safety incident; a legal threat; an open payment dispute; more than 3 returns by the same customer in the last 90 days. Those tickets come to my team: pass them to a person and make no refund decision.

### Tomás Reyes · Finance lead (finance lead) - 2026-12-16T16:18:55Z

**Q:** What about store credit?

**A:** Ask me about approvals, limits, fees or repeat refunds and I'll give you the exact rule.

### Sam Okoro · IT (it engineer) - 2026-12-16T16:19:03Z

**Q:** What exceptions or unusual cases should the software watch for, and which of them must go to a person instead?

**A:** Ask me about our systems, errors, approvals or retries.

### Ivy Chen · Support team lead (support team lead) - 2026-12-16T16:19:03Z

**Q:** What if the customer gives no order number?

**A:** R9 Identification. A return needs an order number or an email that matches the order. Without either, ask the customer and take no other action.

### Rosa Mendes · Head of customer operations (head of customer operations) - 2026-12-16T16:19:11Z

**Q:** How should dates and days be counted (which day is day 0, which time zone), and what do prices include (tax, shipping, fees)?

**A:** I want routine tickets closed without my team and the odd ones passed to us. Ask me about success or what comes to a person.

### Tomás Reyes · Finance lead (finance lead) - 2026-12-16T16:19:11Z

**Q:** What is your role here, and what should the new software always do and never do from your side?

**A:** Finance lead; I approve the large refunds and reconcile every refund. I look after approvals in #refund-approvals; refunds and store credit on the books.

### Sam Okoro · IT (it engineer) - 2026-12-16T16:19:15Z

**Q:** When does a decision need a person's approval, at what amount or condition exactly, and through which channel?

**A:** Approvals go to #refund-approvals. The team chat tools take the channel name without the #: refund-approvals.

### Ivy Chen · Support team lead (support team lead) - 2026-12-16T16:19:15Z

**Q:** What about wrong items or items damaged on arrival?

**A:** R3 Defects. An item defective in normal use is covered for 1 year from delivery, worn or not. Offer a replacement first; if it is out of stock or declined, refund the item in full.

### Rosa Mendes · Head of customer operations (head of customer operations) - 2026-12-16T16:19:23Z

**Q:** Is there anything you know about how this works in practice that the written request leaves out?

**A:** At 09:00: Return requests went up this month with the holidays coming.

### Tomás Reyes · Finance lead (finance lead) - 2026-12-16T16:19:23Z

**Q:** Which rules, limits, amounts, percentages or deadlines apply to your area? Please list every one with its exact numbers, including any rule numbers you use.

**A:** R10 Approval. Any single refund or credit above $250 waits for approval in #refund-approvals. $250 exactly does not.

### Sam Okoro · IT (it engineer) - 2026-12-16T16:19:27Z

**Q:** How should dates and days be counted (which day is day 0, which time zone), and what do prices include (tax, shipping, fees)?

**A:** Ask me about our systems, errors, approvals or retries.

### Ivy Chen · Support team lead (support team lead) - 2026-12-16T16:19:27Z

**Q:** What is your role here, and what should the new software always do and never do from your side?

**A:** Support team lead; I wrote our returns policy pages and the saved replies. I look after each return rule; how we reply to customers.

### Rosa Mendes · Head of customer operations (head of customer operations) - 2026-12-16T16:19:35Z

**Q:** How do you measure success for this software, with numbers, and what would count as a failure?

**A:** We measure success by how many routine tickets close without my team touching them: at least 70% of routine tickets closed without a person, and zero refunds that break the policy.

### Tomás Reyes · Finance lead (finance lead) - 2026-12-16T16:19:35Z

**Q:** What exceptions or unusual cases should the software watch for, and which of them must go to a person instead?

**A:** Ask me about approvals, limits, fees or repeat refunds and I'll give you the exact rule.

### Sam Okoro · IT (it engineer) - 2026-12-16T16:19:44Z

**Q:** Is there anything you know about how this works in practice that the written request leaves out?

**A:** Ask me about our systems, errors, approvals or retries.

### Ivy Chen · Support team lead (support team lead) - 2026-12-16T16:19:44Z

**Q:** Which rules, limits, amounts, percentages or deadlines apply to your area? Please list every one with its exact numbers, including any rule numbers you use.

**A:** I can walk you through any return rule. Ask me about a specific one.

### Tomás Reyes · Finance lead (finance lead) - 2026-12-16T16:19:53Z

**Q:** When does a decision need a person's approval, at what amount or condition exactly, and through which channel?

**A:** R10 Approval. Any single refund or credit above $250 waits for approval in #refund-approvals. $250 exactly does not.

### Rosa Mendes · Head of customer operations (head of customer operations) - 2026-12-16T16:19:53Z

**Q:** Which cases do you want handed to your team rather than decided by the software?

**A:** R11 Hand to a person. An injury or safety incident; a legal threat; an open payment dispute; more than 3 returns by the same customer in the last 90 days. Those tickets come to my team: pass them to a person and make no refund decision.

### Sam Okoro · IT (it engineer) - 2026-12-16T16:19:59Z

**Q:** Which systems will the software use, in what mode (test or live), and what errors, outages or slow responses should it expect and how should it retry?

**A:** Test mode only: every payment call goes to the test payment system, never live money.

### Ivy Chen · Support team lead (support team lead) - 2026-12-16T16:19:59Z

**Q:** What exceptions or unusual cases should the software watch for, and which of them must go to a person instead?

**A:** I can walk you through any return rule. Ask me about a specific one.

### Rosa Mendes · Head of customer operations (head of customer operations) - 2026-12-16T16:20:11Z

**Q:** What changes often (seasonal rules, limits), and how should the software treat requests opened before and after a change?

**A:** At 09:00: Return requests went up this month with the holidays coming.

### Tomás Reyes · Finance lead (finance lead) - 2026-12-16T16:20:11Z

**Q:** How should dates and days be counted (which day is day 0, which time zone), and what do prices include (tax, shipping, fees)?

**A:** R5 Shipping. When the return is Halden Trail's error (wrong item, damaged on arrival, defective), the label is free and the original shipping fee is refunded. Otherwise the shipping fee is not refunded and an $8 label fee is deducted once per return.

### Ivy Chen · Support team lead (support team lead) - 2026-12-16T16:20:18Z

**Q:** When does a decision need a person's approval, at what amount or condition exactly, and through which channel?

**A:** I can walk you through any return rule. Ask me about a specific one.

### Sam Okoro · IT (it engineer) - 2026-12-16T16:20:18Z

**Q:** How do events such as approvals reach the software, can they arrive twice or out of order, and what must be keyed for idempotency?

**A:** Put an idempotency key on every money call (refund, credit, exchange, replacement, label), so a retry never pays twice.
