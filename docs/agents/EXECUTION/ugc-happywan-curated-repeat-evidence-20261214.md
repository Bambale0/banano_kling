# HappyWan published curated repeat evidence — 2026-12-14

Scope: update the UGC-01 pilot evidence for the published curated photo repeat
journey over the Telegram-authenticated quote/launch API for `happywan` and
`happywan_prime`. Documentation only; no runtime, payment, database, or provider
configuration changes.

## Executed evidence

- Checkout: `79c6cc3dc4f20c2c8fe9f0d6918b9414ab06439f` (production release SHA).
- GitHub Actions push CI: [run 49301756025](https://github.com/Bambale0/banano_kling/actions/runs/49301756025).
- Safe regression job: `151696009304`; both model-specific parametrized nodes passed:
  - `tests/test_wan3_happywan_telegram_photo_choices.py::test_curated_happywan_choice_and_own_photo_pass_real_quote_and_launch_capture[happywan]`
  - `tests/test_wan3_happywan_telegram_photo_choices.py::test_curated_happywan_choice_and_own_photo_pass_real_quote_and_launch_capture[happywan_prime]`
- Source blob: `831a4e29d5df958a9852ba4c04e5d67ea5c93642`.

The test captures the quote and provider-launch payload for the published
photo-choice repeat path, verifies an owned replacement photo, rejects stale or
foreign selections before reserve, and checks revocation with idempotent replay.
The provider is a test double; the actor and media are synthetic fixtures. This
is API-level CI evidence, not a Telegram UI browser journey or a live provider,
payment, or customer transaction.

## Remaining coverage

The two Telegram-authenticated pilot rows are now VERIFIED. Mini App repeat rows,
manual-trend rows, and remaining Seedance pilot rows are still UNKNOWN. The
historical index remains 213 rows / 206 unique nodes; 40 model baseline statuses
remain UNKNOWN; `coverage_complete: false`. UGC-02 protected Feature Parity Gate
is still not wired into the required branch checks.
