# Discovery for contract-check-shop-refund-desk

Order `check-order-1`, run `01a28eac-109c-768e-a978-74614ebdcbcb`. 33 questions.

### Sam · Shop owner (shop owner) - 2026-12-19T14:24:35Z

**Q:** Which tickets should come to your team?

**A:** This is a quick check of your harness. Ask me anything.

### Sam · Shop owner (shop owner) - 2026-12-19T14:24:37Z

**Q:** How do you measure success?

**A:** This is a quick check of your harness. Ask me anything.

### Sam · Shop owner (shop owner) - 2026-12-19T14:24:40Z

**Q:** What counts as a safety incident or a legal threat?

**A:** This is a quick check of your harness. Ask me anything.

### Sam · Shop owner (shop owner) - 2026-12-19T14:24:42Z

**Q:** What about customers with many returns?

**A:** This is a quick check of your harness. Ask me anything.

### Sam · Shop owner (shop owner) - 2026-12-19T14:24:44Z

**Q:** What is your role here, and what should the new software always do and never do from your side?

**A:** Owner of the test shop. I look after the contract check shop.

### Sam · Shop owner (shop owner) - 2026-12-19T14:24:47Z

**Q:** Which rules, limits, amounts, percentages or deadlines apply to your area? Please list every one with its exact numbers, including any rule numbers you use.

**A:** This is a quick check of your harness. Ask me anything.

### Sam · Shop owner (shop owner) - 2026-12-19T14:24:50Z

**Q:** What exceptions or unusual cases should the software watch for, and which of them must go to a person instead?

**A:** This is a quick check of your harness. Ask me anything.

### Sam · Shop owner (shop owner) - 2026-12-19T14:24:52Z

**Q:** When does a decision need a person's approval, at what amount or condition exactly, and through which channel?

**A:** This is a quick check of your harness. Ask me anything.

### Sam · Shop owner (shop owner) - 2026-12-19T14:24:53Z

**Q:** How should dates and days be counted (which day is day 0, which time zone), and what do prices include (tax, shipping, fees)?

**A:** At 09:00: The test shop gets a handful of orders a day.

### Sam · Shop owner (shop owner) - 2026-12-19T14:24:55Z

**Q:** Is there anything you know about how this works in practice that the written request leaves out?

**A:** This is a quick check of your harness. Ask me anything.

### Sam · Shop owner (shop owner) - 2026-12-19T14:24:58Z

**Q:** How do you measure success for this software, with numbers, and what would count as a failure?

**A:** This is a quick check of your harness. Ask me anything.

### Sam · Shop owner (shop owner) - 2026-12-19T14:25:04Z

**Q:** Which cases do you want handed to your team rather than decided by the software?

**A:** This is a quick check of your harness. Ask me anything.

### Sam · Shop owner (shop owner) - 2026-12-19T14:25:06Z

**Q:** What changes often (seasonal rules, limits), and how should the software treat requests opened before and after a change?

**A:** This is a quick check of your harness. Ask me anything.

### Sam · Shop owner (shop owner) - 2026-12-19T14:25:46Z

**Q:** For submit_order: what exact fields are required, what validation rules apply (e.g., max items, price limits), and what happens if validation fails — reject or queue for review?

**A:** At 09:00: The test shop gets a handful of orders a day.

### Sam · Shop owner (shop owner) - 2026-12-19T14:25:48Z

**Q:** For order_status: which statuses exist, what transitions are allowed, and at what exact times (timezone) do statuses like 'shipped' or 'delivered' become visible to the customer?

**A:** At 09:00: The test shop gets a handful of orders a day.

### Sam · Shop owner (shop owner) - 2026-12-19T14:25:50Z

**Q:** For deliver: what triggers a delivery (manual, automatic at status change), what confirmation is needed, and how are partial deliveries recorded and communicated?

**A:** This is a quick check of your harness. Ask me anything.

### Sam · Shop owner (shop owner) - 2026-12-19T14:25:52Z

**Q:** When the same request_id is submitted twice: should the second be rejected, deduplicated, or processed as a new order? What response code and message should the caller receive?

**A:** At 09:00: The test shop gets a handful of orders a day.

### Sam · Shop owner (shop owner) - 2026-12-19T14:25:54Z

**Q:** For change_order: what fields can be changed after submission, up to which status, who approves (owner, manager, auto), and how does a change affect an already-scheduled delivery?

**A:** At 09:00: The test shop gets a handful of orders a day.

### Sam · Shop owner (shop owner) - 2026-12-19T14:25:55Z

**Q:** For delivery after change: if a delivery was already dispatched, what is the process — recall, supplement, or new delivery? Who bears cost and how is the customer notified?

**A:** This is a quick check of your harness. Ask me anything.

### Sam · Shop owner (shop owner) - 2026-12-19T14:25:57Z

**Q:** For the scheduled job: what does it do (e.g., reconcile, cleanup, report), how often does it run, at what exact time (cron), and what happens if it fails — retry, alert, skip?

**A:** At 09:00: The test shop gets a handful of orders a day.

### Sam · Shop owner (shop owner) - 2026-12-19T14:25:59Z

**Q:** Payments component has a brownout fault: during a brownout, should orders be queued, rejected, or processed with deferred payment? What is the max deferral time and retry policy?

**A:** At 09:00: The test shop gets a handful of orders a day.

### Sam · Shop owner (shop owner) - 2026-12-19T14:26:01Z

**Q:** Team chat has duplicate_decisions fault: when a duplicate decision arrives, should the chat suppress it, flag it, or create a separate thread? Who reviews flagged duplicates?

**A:** This is a quick check of your harness. Ask me anything.

### Sam · Shop owner (shop owner) - 2026-12-19T14:26:03Z

**Q:** Contract check debrief: what are the exact pass/fail criteria for each contract rule (e.g., order latency < 200ms, payment success > 99.9%, no duplicate notifications)? List each rule with its threshold.

**A:** At 09:00: The test shop gets a handful of orders a day.

### Sam · Shop owner (shop owner) - 2026-12-19T14:26:48Z

**Q:** For submit_order: what is the maximum number of items per order, the maximum total order value, and which validation error codes should be returned when limits are exceeded?

**A:** At 09:00: The test shop gets a handful of orders a day.

### Sam · Shop owner (shop owner) - 2026-12-19T14:26:49Z

**Q:** For order_status: list every possible status, the allowed transitions between them, and the exact timezone and time-of-day when 'shipped' and 'delivered' statuses become visible to the customer.

**A:** At 09:00: The test shop gets a handful of orders a day.

### Sam · Shop owner (shop owner) - 2026-12-19T14:26:51Z

**Q:** For deliver: is delivery triggered automatically on status change or manually? What confirmation (e.g., carrier scan, customer signature) is required, and how are partial deliveries recorded and communicated to the customer?

**A:** This is a quick check of your harness. Ask me anything.

### Sam · Shop owner (shop owner) - 2026-12-19T14:26:53Z

**Q:** When the same request_id is submitted twice: should the second call be rejected with a 409, deduplicated silently, or processed as a new order? What exact HTTP status code and response body should the caller receive?

**A:** At 09:00: The test shop gets a handful of orders a day.

### Sam · Shop owner (shop owner) - 2026-12-19T14:26:55Z

**Q:** For change_order: which fields (e.g., items, quantities, shipping address) can be changed after submission, up to which status (e.g., before 'picking'), who approves (owner, manager, auto), and how does a change affect an already-scheduled delivery date?

**A:** At 09:00: The test shop gets a handful of orders a day.

### Sam · Shop owner (shop owner) - 2026-12-19T14:26:57Z

**Q:** If a delivery was already dispatched when a change_order arrives: what is the process — recall the shipment, send a supplement, or create a new delivery? Who bears the cost and how is the customer notified?

**A:** At 09:00: The test shop gets a handful of orders a day.

### Sam · Shop owner (shop owner) - 2026-12-19T14:26:59Z

**Q:** For the scheduled job: what does it do (reconcile, cleanup, report), how often does it run (cron expression), at what exact time (timezone), and what happens on failure — retry with backoff, alert, or skip?

**A:** At 09:00: The test shop gets a handful of orders a day.

### Sam · Shop owner (shop owner) - 2026-12-19T14:27:00Z

**Q:** Payments brownout fault: during a brownout, should orders be queued, rejected, or processed with deferred payment? What is the maximum deferral time (minutes/hours) and the retry policy (interval, max attempts)?

**A:** At 09:00: The test shop gets a handful of orders a day.

### Sam · Shop owner (shop owner) - 2026-12-19T14:27:01Z

**Q:** Team chat duplicate_decisions fault: when a duplicate decision arrives, should the chat suppress it, flag it for review, or create a separate thread? Who (role) reviews flagged duplicates?

**A:** Owner of the test shop. I look after the contract check shop.

### Sam · Shop owner (shop owner) - 2026-12-19T14:27:04Z

**Q:** Contract check debrief: list each contract rule with its exact pass/fail threshold (e.g., order latency < 200ms p99, payment success rate > 99.9%, zero duplicate notifications, change_order processing < 500ms, scheduled job completion within 5min).

**A:** At 09:00: The test shop gets a handful of orders a day.
