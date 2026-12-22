# HappyWan completed result: bounded range recovery
Baseline: 30b719f803ff2fa63998bb39767c165d68cd9968 (tanyapi).
Incident: completed canonical video, two local download TimeoutErrors, eventual
normal delivery. Production authenticated GET Range returned 206 and exact
Content-Range/Length; no ETag or Last-Modified. Inspected inference video content
route: it selects the exact partner-owned generation MediaAsset, then streams
the existing provider-ready asset with Range forwarded. No paid POST involved.

Root cause in client: single full-response download, total timeout 180 seconds,
no socket-read timeout, no partial recovery. A stalled result delays sequential
reconciliation. Implement 4 MiB authenticated GET ranges with exact Content-Range,
consistent total, matching ETag/If-Range when available, bounded size, read-idle
timeout and up to two retries of interrupted range within the overall deadline.
The same immutable completed asset identity is used throughout. Ignore-Range
200 compatibility only before appending ranges. Atomic temp-file replacement
after complete read, cleanup on failure/cancel. No re-submission or billing
changes. Existing settlement/probe/delivery paths unchanged. Cap the transfer
within the TG and web lease budgets; if overall budget expires, normal polling
can retry the same ready asset (no persistent partial media).
Tests: synthetic timeout after bytes of second range; exact repeat same range;
wrong start/total/validator, ignored Range after partial, size cap, truncation,
503, deadline, ordinary 200. No paid generation or user message used.
Release: task branch via protected tanyapi PR; previous release #901 remains
blocked at GHCR manifest publication. Do not start a competing production deploy
while preceding release remains blocked; run PR checks and verify live SHA
when deployment is permitted.
