# Public Nano Banana 2.1 — Neironych primary

- Public product ID remains `banana_2`; no tariff, user balance, Pro or Lite change.
- New Telegram/Mini App and authenticated native web generations use exact model
  `nano-banana-2.1` through the native Neironych API when the existing
  `NEIRONYCH_API_KEY` is configured. `NANOBANANA2_NEIRONYCH_ENABLED`
  defaults to 1; set it to 0 and restart through the normal deploy process to
  restore the previous route for new tasks. Already-submitted `nbn:` tasks
  continue to use their native status endpoint even when the flag is off.
- Text-to-image uses /v1/images/generations, image-to-image uses
  /v1/images/edits with ordered HTTPS images. Resolution 1K/2K/4K and exact
  supported aspect ratio are preserved. Legacy inputs not representable by
  the native contract (e.g. auto or an empty prompt) and catalog unavailable
  before POST use the existing queued KIE path. No fallback on a model
  refusal, timeout, conflict or other potentially billed POST outcome.
- Stable UUIDv5 from local task ID is recorded before sending the native
  request and used for both Idempotency-Key and X-Client-Request-Id.
  Provider task IDs use the short `nbn:<UUID>` namespace. Native status
  lookups must match both client ID and model. Completed status is only
  accepted with a signed result URL bound to that generation ID and exact
  configured Neironych HTTPS origin. S3 archival precedes completion and
  delivery; a failed archival is retried using a fresh signed URL.
- Telegram/Mini App use the existing managed image poller; native web
  uses its existing durable wallet/lease worker and restores a persisted
  native task ID after process loss without resubmitting. A pre-submit
  intent followed by a crash before admission may remain pending until
  existing task expiry/refund rules apply; this is intentional to avoid
  unverified double charges. Old KIE/RenderGrid/Nexus jobs remain readable.
- Native POST is synchronous at the provider boundary. Web workers retain
  their existing submission lease and process model tasks sequentially;
  latency and saturation should be measured after rollout.

Verification: `tests/test_neironych_nano_banana_primary.py`, protected CI,
exact production image SHA, read-only routing and catalog check; paid
generation/delivery smoke must be recorded separately and must not be
inferred from CI alone.

## Telegram entry point

The main text-bot menu includes a public «🍌 Nano Banana 2.1» shortcut
(`main_img_banana_2`). It creates a fresh image FSM draft and opens the
standard optional-reference step; continue/skip leads to aspect ratio,
1K/2K/4K, tariff-aware price and prompt. The photo model picker also displays
Nano Banana 2.1 while retaining `model_banana_2` and the public ID `banana_2`.
No new provider, tariff, balance, history or result-delivery path is introduced.
