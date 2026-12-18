# HappyWan manual trend browser evidence — 2026-12-18

Baseline: `396f1df89ebc6927803cac05119cedaffab51d33` (`tanyapi`).
Scope: manual curated photo creation for `happywan` and `happywan_prime`,
not the separate workflow that publishes an already-generated result.

The browser test executes the real Mini App admin UI at 320 and 390 CSS pixels
using a synthetic Telegram actor. It intercepts HTTP requests, supplies only
synthetic media and asserts the exact model, ordered refs, private draft token,
replacement slot, own-photo option and a single publication payload. No live
uploads, generation, account activity or billing are allowed. The existing
mobile picker fixture invalidates original handles when the input resets.
The test covers no file selected, a rejected upload and same-file retry.
The component retains the selected file until the request settles, then resets
the picker for both success and failure.

Local browser: both model cases passed with system-installed test Chromium;
27 focused shared editor/Seedance Jest cases passed. The same browser test
failed at the photo option on the unmodified baseline. CI runs it within
critical-flows. This does not claim physical iPhone validation, live publication,
server-side authorization from a mocked browser, or complete UGC-01/02.
Complementary backend coverage remains in #878; update the gap index only
with exact CI execution evidence after merge.
