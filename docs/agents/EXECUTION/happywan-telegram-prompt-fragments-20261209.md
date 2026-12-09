# HappyWan Telegram prompt fragments

Base `112a989941672014b805b15c9d2884b041b84c31`. Scope: native Telegram HappyWan and HappyWan Prime draft editing only. Templates, Mini App, historic tasks, other model routers, provider contracts, pricing and payment processing are unchanged.

## Evidence and design
- Production investigation found the exact saved and prepared provider prompt matched byte-for-byte; the old Telegram draft applied a last-text-wins rule and lacked fragment assembly. Production logs did not retain the report's inbound text fragments, so the exact historical cause is not asserted.
- Reuse the repository's existing fragment quiet-window parameters in a draft-only collector; order by Telegram message ID and deduplicate by chat, user, thread and direct-message topic. New explicit editing invalidates the previous entry. Reject late text after an assembled prompt until explicitly editing; a caption is not a fragment and cannot silently overwrite the assembled text. This path never auto-launches or auto-quotes.
- Drop the stale quote as soon as the first fragment is queued. Gate quote and launch while collecting, while explicitly editing, or after a too-long input. Do not truncate. The 20,000-character limit is shared with the HappyWan contract. If a process restarts mid-buffer, the persisted pending state blocks further pricing until the user reopens the prompt field; only draft text is affected.

## Verification
- Local Ruff and 75 isolated tests passed (including 5 new actual router scenarios: order, retries, old vs new entries, cross-topic/chat exclusion, slash command, overflow, caption and late text). Checks use fake runtime only; no provider call or charge.
- Before release: exact PR and production branch CI, standard protected deploy, verify exact server/container/public revision and smoke. Physical Telegram input not independently exercised.
- Rollback: reviewed revert of this PR, normal protected deployment. No migration or backfill.
