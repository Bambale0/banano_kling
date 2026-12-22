# #898 — documented idempotency header for RenderGrid inline retries

Scope: `tanyapi` only. Follow AGENTS.md/.agents systematic debugging/TDD/verification. Internal source: https://rendergrid.io/docs/idempotency and https://rendergrid.io/docs/errors, checked 22 December 2026. Public customer copy unchanged.

## Evidence

The provider documents `X-Idempotency-Key`, scoped to one API credential, and same exact request body/key on retries after ambiguous network or 5xx outcomes. Existing `RenderGridClient` sent `Idempotency-Key` (missing X-), so the protection was not documented for the emitted header even though it reused the same value inside the call. Two RED fake HTTP 503→202 tests reproduced the missing header for explicit and generated operation keys. This is a risk, not proof of actual double charges. Read-only last-24h model aggregate 13:04 Moscow: banana_pro 1304 tasks, 60 failed attributed to this route, but failure codes absent and none attributed specifically to 503. No old tasks touched.

## Fix and verification

Use documented header; existing retry loop still sends the same prepared body and same key across its bounded attempts. 37 focused tests passed (actual wire-call mock, adapter, provider ID, legacy policy), Ruff and diff check; no live paid API request, no pricing/routing/schema/UI change. The rest of the contract (durable reuse across process loss, no cross-provider fallback after ambiguous create, respect long Retry-After, and verified terminal retry) remains #898. Do not blanket-retry paid POST or claim whole epic complete. No physical iPhone claim.
