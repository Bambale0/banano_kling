# New trend first in selected folder — 2026-12-24

Baseline `tanyapi` 9a8ff454243ecd70cc6d3b4802521e921013e4fa.
The Mini App common TrendsTab publisher (including Seedance upload and HappyWan)
creates a trend, then invokes `set_trend_categories` for selected categories,
then refreshes the showcase. Existing catalog reads order membership rows by
sort_order ascending; membership insertion used MAX + 1, hence new trends
landed at the end even though the global unassigned listing is newest-first.
The admin revision and audit records already exist; no schema or UI fields
are required. The bot text catalog has no folder assignment operation.

1. Reproduce through real authenticated admin HTTP placement and viewer catalog:
   new video card was [old1, old2, new] rather than [new, old1, old2].
2. Allocate MIN - 1 under existing category row locks, sorted across all
   added/removed folders; preserve relative order, badges, unchanged membership,
   manual reorder and move semantics. SQLite uses its existing BEGIN IMMEDIATE.
3. Verify folder scope, repeat placement idempotence, concurrent publisher
   ranks and regression suite; no paid calls, provider/price/payment impact,
   no migration and no rewrite of old data. Existing admin audit and cache
   invalidation cover the unchanged route.
4. Protected tanyapi PR, CI, standard deploy; verify exact runtime revision and
   read-only listing, no synthetic live publication.

## Local verification

- Read repository AGENTS.md and .agents README; used Bambale0/.agents
  diagnosing-bugs, test-driven-development and verification-before-completion;
  reviewed Bambale0/claw backend integration and Anthropic webapp-testing.
- API regression red before patch: exact viewer order [1, 2, 3], wanted
  [3, 1, 2]. Green after patch; repeat assignment does not bump revision or
  alter the source prompt, and the unrelated folder snapshot remains identical.
- 34 focused catalog, HTTP and audit tests passed. SQLite concurrently assigns
  two trends above the original at distinct sort positions -2, -1, 0.
- Disposable PostgreSQL 16 acceptance: two concurrent publications into the
  same two folders, opposite insertion request order, both complete within
  ten seconds, distinct -2/-1/0 ranks in each folder. Existing opposite
  category reorder regression also passed (2 tests total).
- Ruff and git diff --check passed. Existing test framework warnings only.
  No browser asset/type change; actual HTTP seam and database integration
  are covered. CI, deployment and real-device UI are not yet verified.
