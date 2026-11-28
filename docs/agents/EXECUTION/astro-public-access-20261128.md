# Astro public rollout — 2026-11-28

Baseline: 978352ffb0c49ff09f3277e3270f80f060b07d84 (#718, production verified healthy). User explicitly authorized opening Astro to all users. Existing Astro billing is disabled; do not enable debits or modify configured tariffs. Preserve existing Telegram authentication (including existing validated studio bridge), reject VK, keep price editing admin-only.

Audit: navigation + bootstrap, calculation API, report API, worker and Telegram delivery all enforce admin access independently; simply exposing the tab would fail. Reports already owner-scoped in SQL and encrypted; keep consent, retry limits, leases, checkpoints and retention. Introduce a server-owned rollout flag (ASTRO_PUBLIC_ENABLED, default 0) propagated through authenticated bootstrap. Add durable global/per-owner free-report admission quotas for new starts and retries, configurable, protect duplicate request idempotency. No public activation until the protected branch release is deployed. Existing admins retain their current access.

Acceptance: non-admin authenticated access to all seven Astro services, price catalog and own report lifecycle; no anonymous, VK or cross-owner access, no balance changes. Test public flag off/on, owner scoping, admission concurrency/idempotency and browser public flow. After protected CI and merge, verify exact deployment then enable public flag on production and verify bootstrap/routes, worker/delivery. No real user birth data or tariff mutations.

External playbooks Bambale0/skills and Bambale0/claw were not accessible in previous inspection; repository instructions take precedence. No local execution claimed.
