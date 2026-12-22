# #898 — shared 503 recovery for KIE Market/Kling status reads

Scope: `tanyapi` only. Follow AGENTS.md, primary playbook, .agents systematic debugging/TDD/verification. This is safe read recovery, **not** retrying a paid creation request and not closure of #898.

## Evidence

KIE Market `_get_json` parsed HTTP 503 body as an ordinary task outcome, even if stale JSON claimed code 200. It also returned body code 503 without retry. Kling `_kie_get` immediately returned None on HTTP 503. During a task-status outage, this can delay delivery; a stale terminal failure is especially unsafe for fallback/refund decisions. Four Market and one Kling red regressions demonstrated the exact behaviors.

## Change

A shared `read_json_with_503_retry` is used by Market and Kling GET adapters. It retries the same GET at most once on HTTP 503 or JSON code 503, within the original timeout; short Retry-After (numeric or HTTP-date) is respected, malformed/long delays defer to normal polling. HTTP 503 bodies are never parsed as task state. This preserves existing non-503 handling and makes no generation POST, price, balance, schema, or provider-route change. No customer-facing provider log changes.

## Verification

- 97 focused tests passed on base 83f284bb: status read retry tests, existing KIE webhook and Seedance fallback tests. Fake HTTP boundary only, no paid API or actual user data.
- Changed-line Ruff gate and diff check; production CI/deploy not yet run. No physical iPhone required for internal transport-only change, no device claim.
- Remaining #898: exact same-key durable paid retry only where provider contract supports it; KIE terminal resubmission requires authenticated known-task failure, explicit no-charge evidence and a durable claim before new POST. Unknown create acceptance cannot be resolved by this read fix. Do not blanket-retry paid POST.
