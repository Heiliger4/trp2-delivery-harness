Three things were routed: **build** (questions, mold, code, change) and **check** (holdout cases, judge). Run figures
are sums over `ledger/ledger.jsonl` rows for that Sim Hours run. Offline figures are from `evidence/`.

| # | Change (UTC, 19 Dec) | Reason | Measured effect |
|---|---|---|---|
| 1 | Gemini (used before Friday) → build `claude-sonnet-5.5`, check `gpt-5.6-terra` (about 07:30) | A test call to the Gemini checker timed out and one returned 503; a paid OpenRouter key became available | Run `01a28d58`: $0.1031; the mold reply hit the 6,000-token limit and was cut off (`JSONDecodeError`), so no checks were written and a fallback was released. Score 47. Fix: larger limits, reasoning capped |
| 2 | Same models, fixed limits (run `01a28de3`, 10:40) | Effect of the fix | Build passed 17/20 at best; $1.0397, of which $0.7132 code and $0.1091 judge. The change order failed with `402 Payment Required`: the key's $3 limit was nearly spent |
| 3 | → build `z-ai/glm-5.3:free`, check `nemotron-3-ultra:free` (offline only) | No credit for the paid models | GLM: 17/22 checks, no crashes on 15 recorded tickets (`evidence/offline-build-glm.log`). Gemini tried alongside: 5/11 (`offline-build-gemini.log`). Before the live run GLM answered `429`, and Nemotron wrote code with a syntax error (`offline-build-nemotron.log`). Never used in a scored run |
| 4 | → build `claude-haiku-5.5` with reasoning off, check `gpt-5.6-luna` (15:00) | Cheapest paid model that fits the remaining credit; with reasoning on it used all 32,000 output tokens and returned no code | Run `01a28ed7`: $0.0989 (about a tenth of change 2), build 12/16 at best, change 13/17 at best. Score 77 |

### What each choice trades

| # | Gains | Gives up, or risks |
|---|---|---|
| 1 | a checker that answered; a stronger builder | cost per build; large replies were cut off until limits were raised |
| 2 | more checks passed (17/20 at best) | about $1.04 a run; the credit ran out before the change order |
| 3 | no cost | rate limits (`429`) and code that did not load; no coverage that could be relied on in a live run |
| 4 | about a tenth of the cost of change 2 | fewer checks passed at best (12/16); with reasoning off the builder is weaker on multi-rule cases |

For an operator: use the paid builder when a release must pass the gate; use the cheap one for repairs that the
practice test can verify; do not rely on free models during a timed run.

`claude-haiku-5.5` returned invalid JSON for the mold once in testing; the harness now asks for a JSON object and
retries. Fallbacks after 402/429/5xx are listed in `factory/llm.py` and `HARNESS_MODEL_FALLBACKS`.
