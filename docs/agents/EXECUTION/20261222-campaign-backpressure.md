# Notification campaign workload backpressure (2026-12-22)

Production baseline 2568a0d; release branch parent 5f00678 (#904).
Read-only incident measurements: 518 Telegram updates in 20 min, median
198 ms, p95 5.245 s, 60 >2 s, max 56.4 s. Queue wait up to 22.48 s;
slow handler up to 88.3 s over a longer window. Three Redis timeouts.
Campaign 59 active with about 110k delivery rows; actual database
aggregate cost 88.2 ms in one sample, parallel bitmap heap aggregate.
The old worker recounted the entire campaign after every recipient.
This is a demonstrated avoidable workload, not proof it is the only
source of latency.

- Recount running campaigns and incomplete cancelled counters once per
  30-second maintenance period; derive from durable delivery state, not
  in-memory deltas. Restart and idle detection still finalize via periodic
  reconciliation; a slow/failing scan cannot trigger immediate repeated scans.
- Preserve immediate test-send summaries, original per-part receipt and
  attempt-token fences, retry timestamps, send states, recovery, cancellation
  and immutable payloads. No new sends, campaigns, migrations, or manual
  changes to production rows by this patch.
- Defer new campaign claims while at least half the normal Telegram webhook
  slots are occupied; finish any already claimed delivery under the same
  lease. Resume automatically; 250 ms minimum breather between deliveries.
- Aggregate duration/campaign-count logging verifies refresh cadence without
  including recipient data. Operational counters may lag by the maintenance
  interval plus an in-flight delivery or interactive backpressure.
- Test first: original worker performed 50 recounts for 50 deliveries and
  claimed work despite backlog; both regressions reproduced. New worker
  bounds refreshes and resumes after pressure, with admin test receipts
  immediately reflected. Isolated PostgreSQL tests cover finalization after
  worker restart and cancelled campaign counts; real CI required before release.
- Post-deploy: verify exact SHA and health, compare 15-minute p95/queue
  delays and periodic refresh logs, preserve campaign 59; do not claim the
  whole latency incident resolved until production telemetry improves.

Skills: systematic-debugging, test-driven-development,
verification-before-completion.

Review follow-up: managed environment values for backlog threshold, periodic
refresh seconds and per-delivery breather, bounded and validated with the original
4/30/.25 defaults. Runtime config tests reproduce the missing setting and cover
valid overrides and fallback for invalid/nonfinite values. See production
deployment documentation. No production config changes are required.
