# Checks and the gate

## Who wrote each set of checks

| Checks | Written by | Code under test written by | Independent? |
|---|---|---|---|
| `checks/refund_desk/cases.json` (29 decision cases, 11 reading cases) | the coding agent that built this harness | the same agent (`templates/refund_desk`) | **No.** A misread policy can be wrong in both and still pass |
| `checks/larkspur-pantry-generic-desk/cases.json` | the examiner model, a different model family from the builder | the builder model | Partly: both read the same mold |

In both, the builder is not shown the cases. When the gate fails it receives the rule ids and what kind of thing was wrong.

## A second model's review of the refund checks

`scripts/review_checks.py` gave the Halden rules and all 29 decision cases to `openai/gpt-5.6-luna`, a different model
family from the author (`gate/independent-review.json`, run after grading). It listed 10 points and 8 untested paths.
Reading them: most of the 10 end by saying the case is right. `E1` says no approval is needed, which is what the case
already expects. `E3` is a real question: does the $8 label fee also come out of a **store credit**? The case says yes
(152 of 160), from R5's "once per return"; a client should confirm it. The 8 untested paths are open gaps.
This is a review, not independent authorship.

## One check, the rule it covers, and what it misses

`B-limit-over` covers rule **R10**: a refund of 250.01 must wait for approval. Its neighbour `B-limit-exact` says 250.00
is paid at once. Together they pin the boundary. Both call `decide()` with ready-made facts, so they would **not** see:
an amount sent to the payment service in the wrong unit, a wrong channel name, or a customer message read wrongly.
Larkspur showed exactly this: a release that passed decision checks sent the order id as the subscription id.

## What blocks a release (since 20 December, after grading)

`factory/orders.py: gate_checks`. A version is blocked when any of these is true:

1. there are no checks for it;
2. a check fails;
3. a rule of the mold has no check;
4. a rule, setting or decision in the mold is undocumented;
5. the mold names an approval limit that disagrees with its policy;
6. a model-built app has no check just below, at and above an approval threshold;
7. a model-built app's **calls to services** are wrong (`factory/calls.py`): a required value is empty, an order id is
   sent as some other id, or subscription changes are decided the same before and after the packing cutoff.

A hold-for-a-person version is checked for one thing: its code names no call that moves money or changes an order.
`tests/test_gate.py` shows each block happening. `evidence/gate-on-releases.md` applies this gate to real releases:
the refund desk releases pass 41 of 41; the Larkspur releases are blocked.

## What the gate did during the runs

It did **not** block then. Releases marked UNGATED in `RELEASES.md` ran no checks, including the submitted 1.7.0 and
1.8.0, and some versions went live with failed checks under a lowered threshold. `gate/gate.jsonl` is unchanged.

## Still missing

Checks for the refund desk written by someone other than its author; a check for Larkspur rule R16 (the weekly packing
report); the call check for the refund desk; the Larkspur app itself, which the gate now blocks and which is not fixed.
