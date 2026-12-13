# Wan 3.0: manual closure without an automatic refund

The existing operation review supported binding a verified provider task,
result retrieval, and refunding. It had no way to close an expired,
unconfirmed submission while leaving manual compensation to an administrator.

The private Telegram admin command is `/wan3_resolve ID close REASON`. It
shows the original reserve and requires the same administrator to confirm.
Use it only after review. The operation must have expired, must have no
provider ID, recovery candidate or result, and must not be financially settled.
Concurrent resolution fails closed. History is marked failed locally; this
does not assert the provider rejected the request. The audit records the
administrator, reason and unchanged wallet balance. The command never
updates the wallet, submits another generation, or sends a refund report.
It does not replace the separate operator credit workflow.

Release: private admin Telegram only; no public UI, migration or configuration
changes. Tests cover an active lease, a recovery candidate, a non-admin,
duplicate closure and refund attempts, unchanged balance, and the command
confirmation. Real execution requires the signed-in project administrator.
