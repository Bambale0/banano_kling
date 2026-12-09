# Tanyapi reliability, issues 795–798

Baseline: `1c38360ff931e0a3a2f0b3d071ff32de3fe2fb20`, matching production at preflight.

1. Mini App bootstrap: return allowlisted reason codes for existing authentication errors and stop background refresh after an expired session. Preserve signature validation and existing initialization wait.
2. FreeKassa: reuse the provider order ID already persisted for API checkouts. Preserve amount and currency checks and the atomic existing settlement path. Keep historical hosted-form orders compatible.
3. Seedance: correlate terminal fallback records with provider request IDs while preserving routing, wallet and delivery policy. Verify outcomes against production telemetry.
4. HappyWAN: extend bounded retry for the already idempotent chunk endpoint to timeout responses, recording read and persistence timing under the validated upload ID.

No schema migrations or configuration changes planned. Release through protected tanyapi PR and verify exact production revision after mandatory gates.

Local verification: 150 focused Python tests and 9 subtests passed. The three HappyWAN Jest suites passed 54 tests, including replay of an HTML 524 after a previous chunk succeeded. TypeScript type check and git diff check passed. A first backend test run caught a missing clock dependency in the isolated route fixture. The fixture now supplies the clock and the suite passes.

PR #799 first full CI found two additional fixtures of the changed interfaces: the isolated Wan3 chunk route lacked a clock binding and manual FreeKassa verification lacked a provider payment ID. Both fixtures now match the runtime contract; focused rerun passed 35 tests and 16 subtests. The local static production build also passed. Production database verification found one delivered historical Seedance fallback and three KIE generation failures with recorded refunds.
