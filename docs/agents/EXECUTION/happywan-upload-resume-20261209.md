# HappyWan reference upload recovery — #798 follow-up

Baseline: `d60fee0d3fe3a3da0cce8c4a4dc091342aaff734`, exact #805 production.
#799 retries one HTTP 408/504/524 with the same chunk and correlates request read
and total save time. Reproduction: after a second 524, old client cancels the
reservation and discards all previously accepted chunks. Two fixture tests
failed before implementation on this behavior.

1. Opt only HappyWan/Prime reference fields (shared ordinary/repeat forms) into
   continuation. Keep an in-memory checkpoint for the same selected File
   identity and same owner-scoped upload ID. Advance only after acknowledgment;
   retry exactly the same bytes of any unacknowledged chunk.
2. On chunk/complete transport exhaustion leave that reservation recoverable.
   User's existing Retry continues at the last verified boundary. A separately
   chosen identical-name file never reuses it. Explicit discard cancels the
   matching incomplete session; current owner, expiry and hash gates remain.
   A reload loses the selected File; no cross-reload resume promise.
3. Add separate measured read, physical write and session work timing under
   the existing validated upload ID. Existing limits, billing, provider
   selection, admin promo and generic Wan defaults remain unchanged.

Verify Android 524/HTML fixture, exact resumed indices, mismatched File,
discard, finalization response loss, expired/owner storage, existing cancel
and trend branches. Relieve risk with protected review, CI and exact deployment
then run only synthetic transport smoke; no actual generation or charges.

Independent review caught an unreachable paused reservation when resetting or
leaving the field. Added best-effort exact File + current signed-owner/ID
cleanup and fenced stale discard responses against the new draft. Tests
exercise reset, unmount, late rejection, cross-account isolation and same-owner
cleanup. When signed context or network is no longer available, existing server
expiry remains the backstop. TypeScript + 81 Jest, 54 Python / 16 subtests and
changed-line Ruff passed locally.
