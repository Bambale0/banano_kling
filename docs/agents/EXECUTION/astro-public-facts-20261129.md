# Astro public local facts rollout — 2026-11-29

Baseline 909bbb44bed93c4914a78b6845c42f03c510674a, production container and tanyapi HEAD agree.
Seven local facts services and GeoNames exist. Astro navigation and all APIs were admin-only. Reports run a paid external LLM without billing; their admin-only start/status/retry/history/delivery, consent, owner isolation, price catalog and balances remain unchanged.

First release: signed Telegram Mini App actors can use seven local facts services and city search via ASTRO_PUBLIC_FACTS_ENABLED. Default backend is closed; production compose explicitly opts in, rollback set ASTRO_PUBLIC_FACTS_ENABLED=0 in compose interpolation environment and recreate through normal release procedure. No SQL or price changes. Public navigation keeps Motion, hides report controls/prices and states that AI reports are unavailable. Existing admin experience retained with flag off. VK, locked, and unsigned access remains blocked. Public actor request admission and actual-running-thread bound protect shared process.

Tests: red auth test reproduced missing public facts access; add backend API, auth, limit and frontend navigation/preview tests. Verify focused tests, four protected CI gates, actual deployed SHA and production smoke. Second release for AI reports needs explicit billing, atomic reservation/debit/refund, per-click idempotency, owner authorization and cost limits, plus paid journey tests. Do not mark full release complete before verification.

Local verification: 95 focused backend tests, 50 Jest tests, TypeScript no-emit, focused Ruff, git diff --check and critical-flows syntax passed. Browser E2E and production Docker checks must run in protected CI. Prior React styled-jsx warning present in Jest output; no failing assertions. No production mutation.
