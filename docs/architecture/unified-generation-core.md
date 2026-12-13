# NEUROMIX Unified Generation Core — архитектурная спецификация

Статус: **PROPOSED / план, не описание уже выпущенного ядра**.
Дата аудита: 2026-12-12. Baseline: `f7b8e84031810dcbd31594e6b570e6bf9e5d7fe3`, ветка `tanyapi`.
Связанный backlog: [unified-generation-core-backlog.md](unified-generation-core-backlog.md).

## 1. Цель и границы

Новая модель является адаптером к общей платформе, а не новым приложением внутри приложения.
Одинаковый пользовательский результат (настройки, запуск, история, результат, публикация, повтор,
тренд, персонализация, доставка, администрирование) должен обеспечиваться общими сервисами.
Различаться могут реальные технические возможности модели, сценарии, лимиты, формат запроса,
правила тарификации, условия доступности платформ и поставщик.

Нельзя:
- удалять существующие функции ради интеграции другой модели;
- создавать вторую независимую систему трендов, каталога, биллинга или истории;
- обещать неподдерживаемые возможности (например, аудио для модели без аудио);
- исправлять несовместимость скрытой заменой модели, режима, длительности или референса;
- переносить кошельки и данные между платформами/проектами без отдельного согласованного проекта;
- начинать с большого переписывания, массовой миграции данных или новых микросервисов.

Первый scope: фото/видео NEUROMIX, Telegram и Mini App, плюс проверка совместимых существующих
web/VK путей. Генерация текста, музыка, голос, астрология, платежные провайдеры и экономика
рефералов остаются без изменений; их точки входа не должны регрессировать. Расширение на
другие продукты — отдельный этап после стабилизации, без объединения клиентских данных.

## 2. Состояние на baseline: подтвержденные части и ограничения

| Зона | Существующий код | Вывод для миграции |
|---|---|---|
| Каталог | `bot/model_catalog_service.py`: native_model_metadata, public_browser_catalog; `bot/model_capabilities.py`: VideoModelCapability, VIDEO_MODEL_CAPABILITIES | Уже есть переиспользуемое ядро, не строить второй реестр. Каталог пока собирает legacy IMAGE_MODELS/VIDEO_MODELS, добавляет Kling4/HappyWan и отдельно runtime Seedance 2.5. Read-only browser projection не равна праву платного запуска. |
| Валидация | `bot/video_generation_contract.py`: normalize_video_request, validate_video_request, build_repeat_video_state; `bot/video_reference_policy.py` | Есть нормализатор и правила референсов. Legacy нормализация может подбирать ближайшую длительность и первый ratio, а также ограничивает аудио одним элементом; не переносить такое поведение автоматически на новые multi-reference контракты. |
| Telegram | `bot/handlers/generation.py`, `bot/keyboards.py`, `bot/handlers/wan3_prime.py`, `bot/handlers/seedance_25_public_release.py` | Общий FSM и специальные ветви. Проверять единый контракт черновика и запуска, не только названия кнопок. |
| Mini App | `bot/miniapp.py` (bootstrap, generation, task detail, feed), `bot/handlers/miniapp_video_continuity_compat.py` | Центральный API плюс compatibility wrappers. Сохранить публичные маршруты и постепенно заменить реализацию за ними. |
| Lifecycle | `bot/services/wan3_prime_lifecycle.py` (quote, launch, handle_callback, reconcile_once, deliver_ready_once), `bot/web_generation.py` (quote/create, reserve, callback, worker), `bot/web_happywan.py` | Существуют несколько путей исполнения и восстановления. Выделить интерфейс orchestration, не копировать состояние, деньги и provider submission в новый engine без доказанной эквивалентности. |
| Billing | `bot/creator_tariff.py` (VideoQuote, quote_video_for_actor), `bot/pricing_final.py`, `bot/services/happywan_billing.py`, `bot/services/wan3_billing.py` | Общая политика и специализированный расчет/settlement. Существующие authoritative источники конфигурации сохраняются, текущие тарифы не меняются. |
| Provider | `bot/services/seedance_service.py`, `seedance_25_service.py`, `seedance_provider_fallback.py`, `happywan_transport.py`, `neironych_nano_banana_provider.py`, `rendergrid_nano_banana_provider.py` | Сохранять доказанные payload и provider contracts; общая маршрутизация отдельно от model spec. |
| Тренды | `bot/trend_api.py`, `bot/trend_catalog.py`, `bot/seedance_trend_admin_api.py`, `bot/seedance_trend_recipe.py`, `bot/services/wan3_prime_trends.py` | Несколько представлений и путей создания/повтора; общий рецепт должен поддерживать typed slots и модельные расширения без потери данных. |
| Персонализация | `bot/repeat_personalization.py`, `bot/trend_user_fields.py`, `bot/services/happywan_repeat_choices.py`, `bot/video_repeat_reference_contract.py` | Уже есть общий редактор вариантов и отдельные правила хранения/прав. Не унифицировать приватные материалы до анализа ACL. |
| Публикация | `bot/handlers/publication_scope_compat.py`, `bot/handlers/common.py`, `bot/handlers/telegram_photo_channel_share.py`, `bot/services/telegram_photo_repeat_links.py` | Единый scope и lineage, отдельный transport для Telegram rich/inline post. Текстовая ссылка не заменяет настоящий пост с кнопкой. |
| Доставка и media | `bot/services/delivery_state.py`, `bot/services/wan3_prime_delivery.py`, `bot/services/media_storage.py`, `bot/services/vk_result_delivery.py`, `bot/web_media_delivery.py` | Переиспользовать storage, terminal/retryable/uncertain состояния. Провайдер success и доставка пользователю — разные факты. |
| UI | `frontend/miniapp-v0/components/forms/image-generator-form.tsx`, `video-generator-form.tsx`, `tabs/trends-tab.tsx`, `task-detail-panel.tsx`, `seedance-trend-publisher.tsx`, `wan3-trend-publisher.tsx`, `trend-runner-dialog.tsx`, `repeat-image-options-editor.tsx` | Есть общие компоненты и model-specific editor branches; проверять контракты и повторно использовать компоненты. |
| Cross-platform | `bot/shared_accounts/`, `bot/web_generation.py`, `bot/model_catalog_service.py` | Не считать наличие модели в каталоге доказательством платного запуска; native VK/web actor, ACL и wallet остаются самостоятельными до согласованной миграции. |

Ранее #387 добавил варианты изображений в повторе публикаций. #810 расширил HappyWan.
#824 добавил редактор в специальную форму создания HappyWan-тренда. На baseline отдельная
Seedance-форма не предоставляет тот же редактор. Это подтверждает расхождение точек входа,
но не устанавливает момент исчезновения функции у конкретного клиента.

На момент аудита #837 merged (baseline), #838 (HappyWan start) и #839 (Seedance choice)
открыты. Production Docker: running/healthy, revision b53ff51f. Ни merge, ни green health
старой версии не доказывают релиз новых функций. Эти три PR не заменяют архитектурную миграцию;
после их merge перед первым implementation PR повторно снять baseline. Не терять их изменения.

Аудит этой спецификации — выборочный source/history/CI review; это не полный runtime audit
каждой модели. Фактическая матрица, сверка БД и runtime traces являются отдельной задачей UGC-01.

## 3. Архитектурные решения (ADR)

**ADR-01: модульный монолит + ports/adapters.** Оставляем текущие Python runtime, aiohttp,
aiogram, Next export, существующие DB/Redis/storage. Не вводим брокер/микросервисы без измеренной
необходимости. Общие сервисы отделяем внутри текущего процесса. Альтернатива — полная замена
сразу — отклонена из-за финансовых и data compatibility рисков.

**ADR-02: дополняем существующие contracts.** `model_capabilities.py`, `model_catalog_service.py`,
`video_generation_contract.py` и существующий pricing config — точки расширения. Не объявляем
отдельный каталог в TS, Telegram или admin. Если требуется новый module, он потребляет
эти источники и не дублирует данные. Общее ядро не импортирует Telegram/Next/HTTP adapters.

**ADR-03: capability != provider != availability != parity.** Технический лимит модели,
маршрут провайдера, продуктовая фича, авторизация/платформа и доказательство ее работы
раздельны. Доступность не выводится из наличия кнопки или флага. Не заставляем
несовместимые модели поддерживать одинаковые сценарии.

**ADR-04: strangler migration.** Сохраняем старые route/callback/storage contracts,
заменяем поведение за фасадами по вертикальным срезам. Переключение через конфигурацию
по модели/сценарию/surface, без двойного исполнения и без dual debit.
Read-only shadow допускается; shadow submit/charge запрещен.

**ADR-05: финансовая и ACL authority остается у текущих сервисов.** Новый orchestrator
вызывает существующие authoritative wallet, task, permission, delivery и reconciliation
ports. Отдельная миграция денежных схем требует отдельного ADR и reconciliation.

**ADR-06: parity — независимый evidence gate.** Матрица ожидаемых функций версионируется
и сопоставляется с тестами публичных seams, а не с самообъявлением нового реестра.
Ослабление ранее поддержанной функции — только отдельный approved change с доказанным
техническим основанием, UX/migration plan и тестами.

## 4. Целевые границы и зависимости

```mermaid
flowchart TD
  TG[Telegram FSM] --> ENTRY[Application facades]
  MA[Mini App API] --> ENTRY
  WEB[Web / VK bridges] --> ENTRY
  ENTRY --> CORE[Generation orchestration]
  ENTRY --> PUB[Publication / trends / repeat]
  PUB --> CORE
  CORE --> CATALOG[Existing model capabilities + catalog]
  CORE --> MEDIA[Typed references + ACL]
  CORE --> PRICE[Existing quote and wallet authority]
  CORE --> TASK[Task repository / state transitions]
  CORE --> ADAPTER[Model adapter + provider transport]
  TASK --> DELIVERY[Result storage + delivery + history]
  ADAPTER --> TASK
  PUB --> MEDIA
```

Контракты ниже целевые, имена иллюстративные, не утверждение о существующих API.
Структуру package согласовать с текущими imports после UGC-01. Пример:
`bot/generation_core/{contracts,orchestration,ports,errors}.py`,
`bot/generation_core/adapters/` (тонкие обертки текущих services),
`bot/generation_core/recipes/` (compat codecs, slot planning).
Никакого прямого импорта bot/miniapp.py или FSM из domain core.
UI передает команды use case; адаптер модели не формирует клавиатуру, не меняет баланс,
не публикует тренд и не отправляет сообщение. Исключения только в изолированных
platform adapters.

### 4.1 Единая конфигурация

ModelSpec: canonical model key, aliases, output kind, scenario specs, typed option schema,
provider route references, media limits/roles/geometry, special constraints,
runtime configuration references. ScenarioSpec: required/optional fields,
allowed media types, min/max per kind, duration policy (fixed/explicit/auto/source),
quality, ratio, prompt requirement, options and their validation dependencies.
FeaturePolicy: publish, feed, create/edit trend, repeat, personalization, sharing,
saved refs, creator tariff, supported surfaces, role/availability, reason code.
Availability: actor/platform authorization + rollout + current config + proven route.
Feature states: supported_verified / planned / unsupported / disabled / unknown.
Runtime capability payload не должен раскрывать секреты, private prompt, admin-only prices.
Стабильный reason code + локализованный текст для unsupported/disabled.
Provider routing и тарифы берутся из текущих настроек; технические неизменные ограничения
подтверждаются provider contract fixtures. Admin changes audited, versioned and validated;
quote invalidation при изменениях.

### 4.2 Контракт запроса и черновика

```python
# Conceptual target, not a new implemented API.
class GenerationRequest:
    schema_version: int
    model_id: str
    scenario: str
    prompt: str
    parameters: dict   # typed by ScenarioSpec
    references: list  # ordered ReferenceInput
    source: dict | None  # generation / publication / trend lineage

class ReferenceInput:
    slot_id: str
    media_type: str
    role: str          # identity, outfit, start_frame, end_frame, motion, audio...
    position: int      # explicit provider mapping, not list inference
    asset_id: str
    origin: str        # owner upload, authorized preset, fixed template, selected choice

class GenerationCommand:
    actor: object      # resolved server-side PlatformActor / wallet authority
    surface: str
    request: GenerationRequest
    client_request_id: str
    approved_quote_id: str | None
```

Draft state: editing → ready → quoting → confirmation_required/auto_approved →
submitting → accepted/failed/unknown. Revision + actor-scoped lock; stale callback
не может запустить другую ревизию. Кнопка запуска всегда доступна при валидном черновике
либо явно объяснено недостающее поле. Автозапуск, если он предусмотрен текущим UX,
идет по той же команде. Никаких скрытых mode switches после загрузки без уведомления.
При смене параметров quote аннулируется. Старые saved requests читаются codec
по версии, не заменяются молча defaults; отсутствие/некорректность критического
поля блокирует launch с понятной ошибкой. Промпт и материалы остаются приватными.

### 4.3 Model adapter и provider adapter

Model adapter: validate_model_constraints, compile_provider_request,
normalize_result / map_error. Разрешено model-specific payload mapping, e.g.
@ImageN, ordered refs, provider resolution format, required metadata, measured
source seconds. Provider transport: submit, poll, callback normalization/auth,
capability-aware lookup, download support. Типизированные результаты:
accepted(external_id), rejected_definitely, outcome_unknown, terminal_success,
terminal_failure, retryable_status. Не превращать timeout в definitive rejection.
Поддерживать multi-output и expiry. Внешний submit retry допустим только при
доказанном idempotency/lookup или definitive rejection. Fallback после accepted
или unknown запрещен до reconciliation; не отправлять один платный запрос дважды.
Provider-specific fields versioned; snapshots canonical и redacted.

## 5. Lifecycle, billing и целостность

Состояния концептуально: draft → validated → quoted → reserved → submitting →
accepted/unknown/rejected → processing → provider_succeeded/provider_failed →
result_persisted → delivered/delivery_pending/delivery_unknown.
Settlement — отдельная ось: not_reserved/reserved/captured/refunded/reconciliation_required.
Не вводить новый DB enum до сопоставления legacy state transitions.

1. Authenticate actor & authorize surface/source; validate recipe, assets, model config.
2. Quote from existing authoritative tariff (including creator, admin, source seconds).
   Quote binds actor, normalized request, asset identities/order, lineage, tariff/config
   revision and expiry. Reject stale quote before debit; prompt never leaves trusted path.
3. Atomic reserve/intent transaction with stable idempotency scope actor+request ID;
   same key/same fingerprint returns previous operation; same key/different fingerprint
   rejects. Balance never negative; concurrent launches preserve wallet invariants.
4. Commit intent before external network call. Submit with provider correlation and
   idempotency if supported. Persist external ID; unknown outcome remains recoverable.
5. Poll/callback share transition logic. Auth webhook, dedup events, validate model/task
   ownership, ignore stale/out-of-order states. Persist/archive media before expiry.
6. Exactly-once logical settlement using current transaction/ledger constraints;
   provider success is not delivery success. Refund only under current product policy,
   after definitive failure or audited reconciliation. Never refund solely because client
   disconnected. Do not invent cross-provider retry economics.
7. Delivery has its own durable state. Bounded retry only when known safe; ambiguous
   Telegram send does not trigger repeated blind sends. Large media: existing safe
   download/link fallback; result remains in history.

Production financial migration: not in this epic without separately accepted scope.
No replay of legacy tasks, webhooks, referral bonuses or debit on re-read. Native
Telegram, independent web and VK authoritative wallets remain isolated until audited.

## 6. Unified recipes, references, trends and publication

Common VersionedRecipe snapshot: model/scenario/options, hidden prompt,
ordered typed slots, immutable asset references, personalization schema, preview,
lineage/owner, publication policy, tariff reference (not hardcoded sale price),
recipe revision and model adapter codec version. Preserve old IDs/links and read
legacy recipe shape (generic, Seedance typed, Wan/HappyWan recipe, Genjutsu).
No untrusted client can supply hidden prompt, arbitrary URL or grant access.
Recipe edits are optimistic revisioned; publication/visibility/choice mutation
atomic under existing authority. Old active requests use frozen approved snapshot
subject to existing revocation policy; next run gets new revision/quote.

Slot policies: fixed_hidden, user_required, user_optional, curated_choice,
curated_or_user, excluded. Every slot has stable ID, media type, role and provider
position mapping. Identity is independent from outfit; exactly one ordered image
binding per actual provider occurrence as required. Catalog choice contains stable
ID and approved asset reference; client submits choice ID where new API supports,
server resolves to exact allowed slot+asset. Legacy URL selection validate exact
catalog URL and slot; reject cross-slot swap, arbitrary remote URL, other owner
upload, expired/withdrawn choice, or missing required slot before quote/reserve.
Private sources never leaked through public DTO, logs, history, sharing preview,
error text or legacy alias. Reuse existing storage policy; HappyWan draft-private
asset ACL cannot be weakened to public /uploads by unification. Audit legacy choice
publicity and retention; no destructive migration or widening access.

Personalization shared editor supports labeled image tiles, custom upload when
authorized, text/number/choices, identity vs clothing vs objects; backend policy
controls allowed fields. Creating from scratch, publishing a completed generation,
creating a trend from result, editing existing trend, public repeat and private
owner repeat use the same schema where supported. Existing trends without
personalization render and run as before. Seedance @ImageN rewritten exactly once
by existing recipe compiler; Wan ordered replacement keys retain original mapping;
Genjutsu graph recipe is an explicit typed extension, not coerced into flat prompt.

Publish service: validate ownership, publication scope (private/profile/public),
visibility and consent; preserve stable generation/feed/trend IDs and referral
attribution; unpublish immediately denies fresh public repeat and new share.
Telegram channel transport supports genuine rich in-post or inline button below
when platform permissions allow; share text-only explicit separate action.
Comments are Telegram channel policy, not guaranteed by button choice.
Existing links resolve correct published snapshot or safe unavailable response.
Never expose unpublished result because someone guesses ID. Channel publish
requires caller authorization and bot channel rights rechecked before send.

## 7. Unified UX

Same semantic sequence in bot and Mini App: choose model → describe/upload →
settings → ready/quote → launch → progress → result → actions. Preserve visual
identity and user-friendly Russian labels; Telegram may use FSM/buttons, Mini App
forms. Render common fields from capability/feature DTO and reusable components;
model-specific advanced controls use registered extension slots. Mandatory input
explanation, clear start action, actual charge/confirmation, errors, repeat,
new prompt, download, publish, share, add to prompt library/trend when supported.
Shared result action builder enforces publication policy, no share action on private
result. Variant editor appears for compatible model/scenario and surface, not hardcoded
on model name. Unsupported controls do not silently disappear: documented reason
in the relevant flow; admins see disabled reason/availability.
Accessibility, iPhone WebKit, Android Chromium, desktop Telegram/web; keyboard,
IME, upload cancellation, loading/error/retry, no stale state after model switch.

## 8. Feature parity and CI: the critical control

Create reviewed, versioned expected feature manifest independent of runtime config,
with row key model_id × scenario × surface × role × journey/feature. For each row:
expected status, reason/constraint, baseline evidence (test IDs + fixture,
source ref, date), required suite and owner, rollout status. Initially unknown
until verified; known baseline failures documented as blocking migration tasks
rather than fabricated passes. Every public generation model/scenario must have
mandatory core journeys for its supported surface; optional capabilities require
either evidence of supported journey or explicit reason not supported. Do not
allow arbitrary new hidden model to masquerade as fully released.

Mandatory journey assertions:
- catalog option → select → draft → launch readiness; valid prompt does not strand user;
- same model/quality/ratio/duration/reference order reaches actual mocked provider seam;
- quote equals reserved/settled amount, invalid/expired inputs never debit;
- duplicate command/callback, timeout, malformed result, late webhook, crash and restart;
- result persisted and delivered or recoverable; history can open/repeat/download;
- publish/unpublish ACL, manual and result-based trend creation/edit, repeat,
  own refs/choice tiles, wrong slot rejection, private prompt/reference redaction;
- links resolve exact source and current sharer attribution; photo post button layouts;
- model-specific constraints (first/last, auto/source duration, audio, motion, extension);
- platform auth/account/wallet isolation and role/config changes.

Test at real seams: Telegram callback dispatch + FSM, Mini App HTTP handler, actual
serializer/slot compiler, fake HTTP transport capturing real provider request,
Postgres transaction tests, browser Chromium/WebKit. Unit tests supplement, never
replace user-flow tests. Fixtures synthetic; no production keys or paid calls in CI.
Reuse `tests/test_unified_public_model_catalog.py`, `test_video_repeat_prompt_composition.py`,
`test_repeat_image_choices.py`, `test_repeat_catalog_publication_integrity.py`,
`test_publication_scope_compat.py`, `test_wan3_prime_lifecycle.py`,
`test_web_generation_fence.py`, `test_trend_seedance_25_compat.py`,
`test_happywan_telegram_prompt_fragments.py`, E2E scripts for repeat-personalization,
seedance-trend-upload, video-repeat-reference-slots, feed sharing.
Add parametrized journey matrix, provider contract recordings and UI runtime assertions;
ensure tests executed (collection counts and report, no skip/xfail for required rows).
Run base vs head expected matrix, validate coverage per row, report new/missing/failed
cases; changes to supported→unsupported require explicit owner review and migration
plan, not simply editing expected manifest. Protect manifest/CI changes through review;
do not allow new model PR to alter gate criteria and waive its own failed tests.
Add required job to existing `.github/workflows/ci.yml` or aggregate required status
and verify branch protection actual required contexts. Existing four protected CI
gates remain. Verify path-filtered workflows cannot skip core parity checks and fail
closed on missing evidence. Browser smoke must be required for critical flows,
not optional green elsewhere. Check exact merge SHA before deploy.
Future capability/feature reports are generated artifacts; status PASS only after test run,
not after declaring supports=true. Full matrix at least on every model integration /
cross-cutting refactor; per-PR targeted and all previously supported rows as required
release gate, shard for runtime budget without removing coverage.

## 9. Observability and SLOs

Structured event chain: actor (pseudonymous where feasible), surface, request/trace ID,
internal task ID, external task ID, model/scenario, provider route, recipe revision,
quote ID, config revision, media counts/types (not URL or hidden prompt),
transition, reason code, latency, retries, charge/refund/delivery status, deployed SHA.
Log provider submit attempts, chosen route/fallback reason, stale callback rejected,
ACL denial, quote mismatch, settlement mismatch, delivery uncertainty.
Metrics: accepted/failed/unknown/reconciled, time-to-quote/submit/result/delivery,
age of pending and unknown intents, duplicates prevented, refund backlog,
media expiry and missing assets, API latency, UI launch-ready/render action drift.
Record baseline for traffic/model and compare canary cohort against existing.
Zero tolerance: duplicate debit/credit/referral, unauthorized disclosure, cross-wallet
write, unknown double-submit. Stop rollout on any occurrence. Numeric latency/error
SLO thresholds calibrated from measured baseline and approved config (not hardcoded
guesses); define owner/on-call and runbook. No full hidden prompts, tokens, private URLs,
provider credentials or payment secrets in logs; access/retention policy.

## 10. Rollout, data compatibility and rollback

1. Baseline inventory and replay sanitized fixtures; freeze contract evidence.
2. Read-only projections and facade; compare legacy/new without network side effects.
3. Introduce codecs and common services behind default-OFF routing controls.
   Additive schema only if required (expand → backfill → verify → contract).
   Backfill dry-run/count/checksum/error buckets, batch bounded and resumable,
   preserve unknown extension fields, no deletes. Do not mutate original payloads
   until parity validated and backup+restore rehearsal documented.
4. Migrate one end-to-end cohort (HappyWan/Seedance priority), including both surfaces,
   publication and repeat, behind feature flag. Existing in-flight tasks stay pinned
   to original lifecycle/routing version; workers understand both.
5. Canary admin/test identities, isolated provider stubs; controlled paid smoke only
   with authorized budget/test actor/destination. Check exact SHA, provider payload,
   settlement and delivery, not merely health. Expand after evidence.
6. Rollback by disabling new routing for fresh requests, retain codecs/workers for
   in-flight tasks, drain/reconcile; never roll back schema destructively or replay debits.
   Revert via protected workflow if needed. Preserve release artifacts and compatible DB.
7. Remove legacy only when all active supported rows verified, old pending tasks drained,
   archived recipes still readable, no traffic to old routes except compatibility shims,
   approved separate cleanup PR and rollback strategy.

No deadline estimates before baseline scope. No automatic monitoring scheduled by this document.

## 11. Definition of done and engineering standard

Every new model PR includes: official/verified provider contract evidence, canonical
model/scenario entry, adapter tests, pricing mapping to existing config and admin
availability, lifecycle and ACL checks, generated UI capabilities, full supported
journey evidence, migration/rollback and observability. Model-specific exceptions
must be explicit with reasons and tests. Do not use blanket unsupported for missing
implementation. Verify existing model parity. Changes to `AGENTS.md` and relevant
`.agents` playbook plus enforced CI are UGC-02 deliverables; this proposed spec
does not itself establish new protection or change repository rules.

Final acceptance: 100% of approved required manifest rows pass; no missing or skipped
rows, no outstanding high-severity security/financial regressions; old generation/trend
fixtures restore unchanged; all supported surfaces show correct actions; no duplicate
provider submission/debit/refund in failure tests; exact deployed SHA and controlled
smoke verified. Remaining unsupported features and platform restrictions visible.
A docs PR, green unit tests or an enabled auto-merge alone is not done.

References already in repository:
- [Shared model catalog](../agents/EXECUTION/shared-model-catalog-20261120.md)
- [Video repeat contract](../VIDEO_REPEAT_PROMPT_CONTRACT.md)
- [Current architecture](../architecture.md)
- [VK parity](vk-platform-parity.md)
- [Backlog and acceptance](unified-generation-core-backlog.md)
