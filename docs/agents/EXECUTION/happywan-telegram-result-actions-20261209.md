# HappyWan: Telegram result actions

## Scope and evidence

- Base: `b343273c8ba6377831bd07132d24dc5454e68f11` (Creator pricing/mode UX release).
- A successful HappyWan result carried download and main menu only. The shared
  Telegram delivery service suppressed the Wan repeat/editor CTA for every
  HappyWan message. The normal HappyWan draft editor already has a separate
  cost calculation and confirmation, with a durable idempotency key.
- Restore an editable draft with the owner's saved settings, prompt and ordered
  reference assets. The restored draft gets a new identity and no quote. Lock
  the saved prompt against accidental caption replacement while permitting a
  deliberate edit. Check successful source intent and normal availability.
- For a source-derived trend/feed result, revalidate the consented plan and
  reopen its existing scoped slot editor; do not reveal or copy fixed material.
  Confirmation is new per quote. Scope is private Telegram conversations.
- Keep download/media fallback/receipt behavior, existing legacy Wan actions,
  data/pricing and model activation unchanged. Do not send or modify past
  result messages. No actual provider generation or spending in verification.

## Verification

Run the HappyWan result and prompt-fragment suites and the shared Wan Telegram,
delivery and lifecycle suites with isolated DB and mocked transport. Exercise
video/local/document/link result sends via the documented Telegram handler,
completed/cross-user/failure denial, model availability, refresh and stale
quote confirmation, and changed source grants. Live paid generation is not
part of this smoke.
