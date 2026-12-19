# Tanya Nano Banana 3 production operator

The existing Telegram admin and internal-admin sessions are unchanged; prefer
the normal Telegram admin route when an authorized operator is present. The
optional fallback is policy-controlled, no HTTP endpoint, and cannot submit a
generation. Standard/Creator historical prices are not included in the repository.

## Provision protected access (once, before using this workflow)

- In GitHub configure **production-nano3-operator** with required reviewers,
  prevent self-review and restrict deployment to protected `tanyapi` only.
  An implicitly created environment is not authorization. Do not dispatch
  before these controls are independently verified.
- Place the private approved request in that environment's
  `NANO3_OPERATOR_APPROVED_REQUEST`. For preview/publish its fields are
  `standard`, `creator` (maps for 1K, 2K, 4K), and `enabled: true`; for reconciliation
  it contains only `preview` (from an unresolved protected audit intent).
  Do not paste the values into issues, PRs, public workflow inputs or logs.
- The protected job uses the normal pinned production SSH principal. It must
  be authorized for Docker root exec; a non-root principal is rejected by the
  server-side wrapper rather than promoted or impersonated. The app itself
  remains UID 10001, separate from the privileged local operator UID 0.

## Exact rollout and commands

Use the verified default branch `tanyapi` and the same exact SHA as the successful
protected deployment. The GitHub job requires that result and checks pinned SSH.
The installed wrapper refuses a different checkout/container, unhealthy state,
non-single Python writer or additional RW mounts into the price data, and holds
the same host flock used by production deploy. Production deployment preserves
existing price data; normal manual host price-file writes are unsupported.
The UDS is container-local without external mounts. A healthy app release with
kernel UID 0 alone does not admit a request: the wrapper installs an exact-SHA
root-owned mode 0444 marker under the deploy flock, and removes it in an exit trap.
The app reads the opened fd with no-follow, checking ownership, mode, age and exact
contents. The marker expires after 75 seconds even if the SSH wrapper crashes.
The app checks both admission and liveness again after the provider catalog GET
and serializes through the internal tariff publisher's existing asyncio lock.

1. Dispatch `preview` for a no-write check. No rates or digest are output.
2. Once exact private rates are confirmed, dispatch `publish`. The app preview
   computes a full persisted config CAS; apply rechecks it, validates the Creator
   tariff, and only changes six rate cells and the Nano3-enabled flag. It audits
   the intent, replaces the file atomically, reloads in the running process, and
   checks both persisted bytes and the effective rates before committing audit.
3. Re-check public availability and actual runtime rates through approved read-only
   surfaces. No paid generation is required or expected.
4. If interrupted after intent, inspect the private audit. `reconcile` only adds
   a terminal event where exact persisted fingerprint and effective runtime match
   the recorded before or after state. It never writes prices. A third writer,
   incomplete audit or mismatched runtime blocks reconciliation/publish and must
   be escalated; never restore a whole-file snapshot. Audit appends fsync the file;
   only creation of the audit file fsyncs its parent directory. If a record fsync
   fails, the writer truncates back to the prior offset and fsyncs that recovery
   before the price rollback can record its terminal outcome.
5. A Git rollback does **not** disable a persisted enabled flag. To stop
   exposure, an authorized Telegram admin opens **Цены → Цены на фото** and uses
   the dedicated **⛔ Выключить Nano Banana 3** control. This emergency control is
   visible while the persisted gate is enabled even when Nano3 is hidden from the
   user/admin model picker. It is disable-only: it cannot enable the model or alter
   prices for any other model. Re-check public availability after switching it off.
   Re-enabling requires a separately reviewed release/approval path. Normal code
   rollback is separate and must preserve stored data. Audit recovery is not a reversal.

Repository default branch is main, not tanyapi. GitHub manual dispatch additionally requires an inert same-name workflow registration on main through its own protected PR, with no production behavior when run there. This is a separate provisioning gate and is not included in this PR.
