# NEUROMIX partner cabinet — 2026-12-08

Baseline: 8a347e79cac210da678c9924a1a210b209493c52. Scope: tanyapi only; separate task branch. Read-only reporting; no balance mutation, migration, payment-provider or withdrawal-policy change.

Preflight: production Mini App partner sheet shows only L1 count, current rates and available balance. Existing get_partner_overview returns additional counters, but HTTP handler drops them. partner_commissions records completed transaction attribution, frozen rate, amount and creation timestamp; transactions.created_at is invoice time, not reliable settlement time. prompt_repeat_events and partner_withdrawals are existing ledgers. Historical direct credit paths and older transactions may lack commission rows; do not reconstruct with current rates. Existing payout FSM remains authoritative.

Implementation: opt-in dashboard projection behind authenticated existing partner-overview handler; owner internal ID taken from validated context, not client. Current team membership and historical ledger separated. Bounded detail pages with no requisites, payment credentials, or Telegram IDs. Time windows: Moscow calendar day, last seven and thirty calendar days inclusive, lifetime. Existing canonical timestamps assumed UTC; verify PostgreSQL session timezone before release. Earnings and turnover shown from actual ledger entries; mismatch warning compares lifetime account turnover and repeat counters. This is a coverage indicator, not proof of reconciliation. Excluded/non-completed transactions do not contribute. A zero current rate is still a valid rate.

UI: responsive existing workspace sheet with actual totals, chart, L1/L2 tables, referral list/search, payment and withdrawal history; existing referral link and current rate display preserved. Existing Telegram payout flow opened via show_partner, not a new money-moving endpoint. Use theme tokens and existing serif/gold identity. No placeholder amounts.

Verification: add focused backend regressions for owner isolation, L1/L2, Moscow midnight, original commission amount, pending reservation, incomplete history. Existing auth, partner policy, browser/legacy compatibility and PostgreSQL integration must pass. Check exact branch build, browser screenshot/mobile/desktop, PostgreSQL ledger coverage and payout flow before removing draft status. Do not claim production until exact deploy SHA is verified. No test or deploy result claimed at preparation.

## Production read-only preflight results

On 2026-12-08: session timezone Europe/London (not UTC); updated PostgreSQL date grouping and timestamp serialization to use session timezone before converting to Europe/Moscow. 286 accounts with financial activity; 30,838 commission ledger rows linked to completed transactions. 76 accounts have turnover counters above the ledger (no accounts below), net turnover discrepancy 1,361,668.32 RUB; 6 repeat-counter discrepancies. 2,320 completed current L1 payments created after attachment lack the corresponding current-owner L1 ledger entry. Those payments cannot automatically be treated as credits: current ownership is not sufficient historical proof, and transaction.created_at is invoice time. Need evidence-backed reconciliation plan; no backfill or balance write. Draft remains blocked on historical coverage and exact browser/PostgreSQL verification.


## Follow-up hardening

Read-only production gap audit: 2,280 YooKassa, 30 Telegram Stars, 5 CryptoBot, 4 Lava, 1 manual smoke payment; invoice dates May 2–July 3, 2026; zero within the last 30 days by current direct-attachment predicate, none has frozen partner payment terms. This is a conservative evidence gap, not proven missing credit or debt. Expose a distinct coverage state and count/sum of unverified direct purchases; never add them to income. Add private/no-store response, literal LIKE search, visible stale-data state, accessible filter controls, real expanded-cabinet Chromium fixture, and a dedicated PostgreSQL projection test in existing ephemeral partner CI. Release remains gated on exact candidate results, historical reconciliation and independent browser-auth coverage. No financial balance writes.

Exact ef6f3bfb backend executed against production PostgreSQL via the actual PostgresConnection adapter on a separate read-only connection with statement_timeout; all 5 views passed on each of 2 representative accounts, bounded entries and no requisites/Telegram IDs in results. No writes. PostgreSQL CI detected a fixture NOT NULL constraint (order_id); corrected to seed canonical order IDs rather than weakening schema. Expanded browser flow now runs Chromium and WebKit, verifies L2 selection, and uploads viewport screenshots. Separate full SQLite Docker smoke invocation was blocked before execution; do not claim it passed for this revision.

## Mobile reference 2026-12-09 — backend first

Add owner-scoped repeat history with date/amount, real repeat counts per period, distinct purchase counts; preserve existing ledger-derived money and payout authority. No financial writes, no synthetic growth rates. Next UI replaces Motion nav position without renumbering existing Motion route, retains access from services, and removes mobile chart. Desktop presentation uses same API.

## Full-page UI

New stable tab ID 9 occupies the Telegram Motion navigation slot; existing Motion ID 3 remains reachable via Services, Astro authorization retained and rendered independently, native VK bar unchanged. New full-page layout follows mobile black/gold reference, desktop uses left section navigation and responsive panels. No graph or unverified period-growth percentages. Summary, referral list/payment history, repeat history, withdrawal history and rules all use existing authenticated data. Existing legacy sheet retained for backwards compatibility. Independent browser-only financial authority is not silently mapped to Telegram; standalone web-account cabinet remains a separate verification task.

Backend-only 9ec801fa: separate read-only PostgreSQL smoke of repeat history and distinct purchase counters across all four periods on two real accounts succeeded (8 projections). No writes. Full-page navigation smoke now exercises all five sections, periods, retained Motion route and responsive screenshot artifacts. Exact latest CI is required; previous successful checks are not a release result.
