# Telegram webhook hardening — staged reconciliation (2026-11-30)

Draft only. Reconciles old PR #68 with the current tanyapi lifecycle, without replacing the entrypoint or monkeypatching startup/shutdown. Stage 1 authenticates the webhook before reading the body, registers the same secret, limits request body size and caps background update tasks while retaining existing latency metrics and handler semantics. Explicit independent secret is recommended; the existing bot token can derive a rollout secret without exposing it.

Remaining before ready/merge: verify startup registration failure/rotation behavior, audit effective nginx ingress and proxy headers, design durable update-id admission and crash recovery without acknowledging lost updates, confirm existing CI and dedicated tests. No runtime configuration change or production request replay in this stage. Old draft remains in git ancestry; do not merge without completing the remaining requirements and protected gates.
