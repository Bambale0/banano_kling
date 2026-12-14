# Creator pricing

Ordinary Seedance 2.0 launches currently use provider resolution 720p. Their
server quote therefore uses the configured ordinary 720p per-second rate even
when the caller omits quality. If that rate is absent, existing legacy duration
prices remain the fallback. This does not add a resolution selector or change
provider capabilities. Creator rates still override only for eligible creators;
administrators retain free access and see the ordinary quote. Existing accepted
task quotes and refund amounts are never recalculated after a price edit.

## Admin workflow

Open the Telegram admin panel → Prices → «🎬 Тариф креатора · Seedance».

1. Open «💰 Цены креатора». Enter independent rates for the needed models. Video rates are bananas per second; Nano Banana Pro, Nano Banana 2.1, Seedream 5 Pro and Seedream 5.5 rates are bananas per generated image and are configured per quality; Seedream 5.5 additionally has a per-input-reference rate. There is no common discount percentage and no prefilled creator price. Missing optional image, WAN or Genjutsu cells use the ordinary live price.
2. Fill every required rate, then select «Включить…» and confirm. Configured ordinary quality keys are retained, including a runtime 1080p price; this does not enable unsupported provider resolutions or change model capabilities.
3. Open «👤 Найти пользователя по ID», enter the Telegram ID of an existing user, and confirm grant or revoke. This changes only price-profile membership. It never grants admin rights or changes the balance.
4. Disable the profile to return assigned users to ordinary prices without losing their membership. Missing, invalid or incomplete configuration also uses ordinary prices. The admin screen explicitly shows this state.

Existing admin-free generation remains free. Enabling or editing the creator profile does not change ordinary rates, packages or provider routing. Nano Banana Pro, Nano Banana 2.1, Seedream 5 Pro and Seedream 5.5 use Creator image rates only for authenticated Creator members; all missing Creator image cells fall back to the ordinary live image price. Ordinary Seedance 2 quotes honor their configured 720p rate. New video-reference quotes charge each measured input-video second plus selected generated seconds at the configured model/quality/creator rate, **without a separate ×2 multiplier**. Several video references contribute their combined verified duration. Prices use the existing half-banana rounding. Previously accepted task charges and refunds retain their original snapshots.

Seedance 2.5 Auto and ordinary video-editing keep the existing five-second estimate; identity transfer retains its measured-duration billing. This change does not alter duration/provider policy.

### Nano Banana 2.1

The existing public model key `banana_2` now appears as Nano Banana 2.1 in the Creator price editor and Mini App catalog. Set 1K, 2K and 4K independently under «Цены креатора». Existing configured cells are retained; missing cells continue to use ordinary prices. The ordinary admin photo-price screen «Nano Banana Pro / 2.1» retains the shared Banana family resolution rates and explicitly identifies that they apply to both models. No prices or memberships are changed by this release.

## Storage and billing

- Rates use the existing runtime price configuration under `creator_tariff.enabled`, `creator_tariff.video_models.<model>.quality_costs.<quality>` and optional `creator_tariff.image_models.<model>.quality_costs.<quality>`.
- Creator image model keys are `nano-banana-pro`, `banana_2`, `seedream_5_pro` and `seedream_55`. Banana qualities are `1K`/`2K`/`4K`; Seedream 5 Pro qualities are `basic`/`high`; Seedream 5.5 qualities are `1K`/`1.5K`/`2K` with independent optional `reference_unit_cost`. The layers mode shares the `seedream_55` creator prices and does not create a duplicate tariff entry. Missing image cells use the ordinary admin-managed image price and do not invalidate an otherwise configured Creator tariff.
- Legacy Telegram service key `nanobanana` is normalized to `nano-banana-pro` for Creator pricing, matching the provider route; it must never inherit the `banana_2` Creator rate.
- Telegram image-repeat confirmation and launch always re-resolve the authenticated actor's current image price. Ordinary users pay the current ordinary price; Creator members pay their current configured Creator price, with ordinary fallback for missing cells. A source task's historical debit is never reused as the new repeat price, including a free admin source, an old discounted source or a repeat of a repeat. Mini App launches and remixes use the same actor-based pricing rule. The accepted repeated task stores the new debit; existing accepted tasks and refunds retain their original amounts.
- Seedream 5.5 ordinary rates remain managed by existing `costs_reference.image_models` keys (`seedream_55_1k`, `seedream_55_1_5k`, `seedream_55_2k`, `seedream_55_ref`). Optional Creator rates live under `creator_tariff.image_models.seedream_55.quality_costs` plus `reference_unit_cost`. Each absent Creator cell uses the ordinary rate. The Creator editor offers 1K, 1.5K, 2K and «референс»; it does **not** change public prices when those fields are edited.
- Creator users are identified exclusively from authenticated membership. Telegram, Mini App and remixes quote the same actor-selected rate. Seedream 5.5 layers reserve the selected maximum number of output images plus one reference, persist the accepted output/reference unit costs, then refund unused reservation from that immutable snapshot on settlement. Changing the tariff later cannot reprice an accepted task.
- No creator section is seeded into `data/price.json`, no economic rate is hardcoded, and no user is enrolled by deployment.
- `creator_tariff_memberships` stores Telegram ID, enabled state, updating admin and timestamp independently of administrative roles.
- `creator_tariff_audit` stores immutable membership/configuration event records with actor, target, before/after data and timestamp. Membership and its audit record share one DB transaction. Configuration uses audited intent/result events because the JSON file and DB cannot form one transaction.
- Membership changes are serialized on the target user; admin confirmation detects stale membership/configuration and duplicate clicks.
- Every paid Seedance or supported Creator image launch derives its profile from the authenticated actor. Client tariff/price fields are ignored. The server captures one immutable `billing_quote` before debit/provider submission and persists it with the accepted task.
- Accepted-job charge/refund amounts remain fixed after rate edits, grants, revocations or admin-role changes. An accepted provider job is not refunded merely because subsequent persistence/UI transport fails. Failure refunds use the original amount and existing idempotent task/refund markers.
- Bootstrap and repeat/catalog metadata are personalized after authentication without modifying shared model definitions or cached public cards. Historical task cost remains the original debit.

## Migration and rollout

Startup adds the two tables, audit index and append-only audit guards idempotently. PostgreSQL DDL goes through the existing native-DDL adapter; schema is also included in `schema_postgres.sql`. No existing table data or balances are rewritten.

Deploy only after normal repository CI and release approval. Preserve the runtime price volume/file using the existing deployment procedure; do not replace it with repository defaults. Existing runtime Creator state is preserved across deployment. New image cells are not seeded or auto-filled: an administrator must explicitly set any Creator image rates that should differ from ordinary pricing. Existing Creator membership and enablement remain unchanged.

Rollback can disable the profile through admin immediately. A code rollback may leave the additive membership/audit tables in place; do not delete audit records. In-flight task quote metadata is retained. No production migration, activation, assignment, paid generation or deployment was performed during this implementation.

Release verification adds `creator-tariff-postgres.yml` with a disposable loopback-only PostgreSQL16 database and randomized schemas. Creator browser fixtures run in the required main CI browser gate; all requests are intercepted and no paid generation is made. Baseline Handlebars critical advisories are fixed by the compatible4.7.10 lockfile update;20 moderate test-dependency advisories remain below the unchanged high-severity audit threshold.
