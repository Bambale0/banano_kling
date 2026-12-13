# HappyWan native Neironych primary — 2026-12-13

Baseline `d61da2bec3abb2d88a7be815dc7d1c2be3f8cb61`, production image and origin/tanyapi match. Keep production checkout untouched (operator price.json changes). Telegram/Mini App share wan3_prime_lifecycle, standalone web has its own wallet worker. Both currently submit HappyWan via KIE; KIE jobs must keep their original poll/delivery path. Public `happywan` differs from separate `happywan_prime` SKU. Authenticated read-only GET /v1/models from current container returns 200 with happywan; key exists, not printed. Model page documents 2–45 s, 480/720/1080, 50/10/10 refs, edit omit duration/ratio, no seed; public upstream prices 3.06/6.13/12.25 RUB/s are not retail prices. Existing retail quote uses same rate for input video/output and no charge for audio/photos; keep it unchanged. Frames/extend/auto length outside confirmed happywan examples stay on pre-submit KIE compatibility route until documented. No paid smoke authorized.

1. Red/green adapter tests: payload, idempotency, ambiguous POST, retries and credentials/redirect guard.
2. Add durable native operation storage and polling, authenticated content, safe provider routing. Keep wallet reservation and legacy routes. No external API key or full URL in telemetry. No fallback after an attempted native POST. Recover exact frozen bytes and original key.
3. Connect existing lifecycle/web workers, verify receipt persistence and crash recovery; preserve old KIE IDs and publication permissions.
4. Test isolated mocked API and existing flows; review exact diff; PR against tanyapi, never main. Require CI before release, and disclose any unverified modes or runtime checks.

## Implemented and verified

- Primary for documented public happywan text/reference/edit fixed-duration modes. Existing KIE route remains only before a native operation is registered (unsupported legacy mode, disabled native routing, catalog unavailable). Existing separate prime SKU unchanged.
- HTTPS media URLs go directly to the native provider, without KIE image upload. Selected published references are checked before the original submission and before each same-key replay. Persisted exact body and UUID are fenced by the existing parent reservation/lease. Correlation uses X-Client-Request-Id and the documented partner lookup endpoint. Maximum three paid POST attempts by default, all sharing the same idempotency key and bytes; after exhaustion only read-only reconciliation, with a five-minute retry delay. Ambiguous operations retain their reservation.
- Native status normalized to existing lifecycle and delivery contracts, authenticated content download with origin restriction and redirect disabled, size cap and atomic local write. Existing retail pricing, creator settings, history and delivery code reused. No credential added to source.
- Runtime configuration: existing NEIRONYCH_API_KEY, NEIRONYCH_API_BASE_URL; optional NEIRONYCH_HAPPYWAN_MODEL_ID (happywan), HAPPYWAN_NEIRONYCH_ENABLED (default on with key; disables new native routing only), NEIRONYCH_HAPPYWAN_SUBMIT_ATTEMPTS (3), NEIRONYCH_HAPPYWAN_HTTP_TIMEOUT_SECONDS (25), NEIRONYCH_HAPPYWAN_DOWNLOAD_TIMEOUT_SECONDS (180).
- Isolated regression run: 188 passed, 1 skipped, 31 subtests passed. Includes shared Telegram/Mini App lifecycle timeout/receipt reconciliation and refund; standalone web wallet recovery, delivery archive and single capture; same-key retries, rate limit, concurrent submit, malformed/mismatched receipt, withdrawn reference, authenticated bounded MP4 download and no KIE upload for native references.
- No paid generation requested or executed. Production rollout requires repository CI and verification of deployed SHA; PostgreSQL and actual provider generation/delivery not proven by this local SQLite/mocked run.

## CI lint follow-up

- GitHub CI reported UP017 and SIM117 in the native adapter. Use datetime.UTC and a combined async context without changing behavior. Updated against current tanyapi.
