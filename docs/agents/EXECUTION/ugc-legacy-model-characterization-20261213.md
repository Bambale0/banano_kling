# UGC-01 — remaining legacy model characterization

- Base 04a823fb692a22c5983d4c33d51051848bfd59c0. Existing Kling 4K provider payload and alias tests passed in #842 CI 49096551233, job 151024996668, checkout fb97752ac125b175ac9e08807c1e47e3d2f55cdc; source tests/test_advanced_video_contract.py blob 282727a64b9293f945b9b9a0ceb0cbbb3fe8217d.
- Add classic Banana to existing mocked Web dispatch fixture; assert two internal video identifiers are not advertised/purchasable through independent Web; test Veo Lite service payload through fake transport. This does not open paid availability or prove real provider acceptance. No runtime, wallet, database or production config changes.
- Tests characterize existing behavior, not a bug fix. Local full application checkout/dependencies unavailable; mandatory CI must execute new tests before merge. No tests marked passed in advance. No complete parity claim.
