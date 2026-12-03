# NEUROMIX

`NEUROMIX` — Telegram-бот и Telegram Mini App для генерации изображений и видео, работы с референсами, публикации контента, платежей, партнёрской программы и внутренних административных инструментов.

> Репозиторий исторически называется `banano_kling`, а в коде встречаются технические идентификаторы `banano-*`, `banana_*` и названия моделей семейства Nano Banana. Это внутренние и provider-идентификаторы. Пользовательский бренд продукта — **NEUROMIX**.

## Ветки и выпуск

Рабочая линия проекта — `tanyapi`, согласно [AGENTS.md](AGENTS.md):

```text
tanyapi → feature/* | fix/* | agent/* → PR в tanyapi
        → проверки и review → merge → production CI → автодеплой → smoke
```

Слияние в `tanyapi` запускает production-релиз. Ветки `dev` и `main` не участвуют в обычной работе агентов; отдельный DEV-контур используется только по прямому указанию Игоря. Его историческая конфигурация описана в [docs/development-deployment.md](docs/development-deployment.md).

## Production-схема

Проверено 2026-10-22:

| Компонент | Адрес / размещение | Назначение |
| --- | --- | --- |
| Telegram Mini App | `https://neuromixbot.com/mini-app/` | Канонический адрес; Nginx, статический Next.js export и reverse proxy к API |
| Backend API | `https://tanyapi.chillcreative.ru` | Telegram webhook, Mini App API, webhooks провайдеров и платежей |
| Media origin | `https://neuromixbot.com/uploads/...` | Стабильный URL-контракт; backend поддерживает local storage и Selectel S3 |
| Production checkout | `144.76.188.75`, `/root/tanya/banano_kling`, ветка `tanyapi` | Backend и актуальный frontend Nginx размещены на этом сервере |
| Backend runtime | Docker container `banano-kling-bot` | Compose, localhost API `127.0.0.1:1888`; старый `banano-kling.service` отключён |

Mini App загружает HTML/CSS/JS с frontend-домена, а `/mini-app/api/*` проксируется к backend. Внешний доступ к порту `1888` не требуется. Проверенный production baseline от 2026-10-22 хранит файлы в `static/uploads`; код также поддерживает Selectel S3 без изменения `/uploads/...` URL. Фактический backend хранилища нужно подтверждать по `/health`, runtime env и логам, а не предполагать по коду.

При восстановлении 2026-11-16 с компьютера заявителя воспроизведён разрыв TLS для имени `neuromixbot.com`, при исправном TLS на сервере и доступном альтернативном имени на том же IP. Временное восстановление использует существующий `tanyapp.chillcreative.ru` через `MINI_APP_URL`, `STATIC_BASE_URL`, `MEDIA_S3_PUBLIC_BASE_URL`; DNS и сертификаты не менялись. Пользователь требует сохранить именно канонический `neuromixbot.com`: резервный адрес не является окончательным решением инцидента. Оба frontend-vhost используют один каталог, поэтому обычный exact-SHA deploy обновляет оба адреса. Исторические `/uploads/` в ответах API приводятся к текущему origin приложения. Изменение `MINI_APP_URL` не переписывает ранее отправленные сообщения или отдельную настройку Main Mini App в BotFather. Подробности и фактический статус: [журнал восстановления](docs/agents/EXECUTION/telegram-domain-recovery-20261116.md).

## Основные возможности

### Telegram-бот

- webhook runtime на `aiogram 3` + `aiohttp`;
- FSM-сценарии генерации фото, видео и motion control;
- отправка фото/видео/референса в любой момент поддерживаемого сценария;
- история задач и повтор генерации;
- публикация в общую ленту и профиль либо только в профиль;
- платежи, баланс, промокоды, партнёрские начисления;
- административные и диагностические маршруты.

### Mini App

- единый бренд **NEUROMIX** в заголовках, metadata, загрузчике и основных экранах;
- отдельный полноэкранный загрузчик во время получения Telegram `initData` и bootstrap;
- браузерный вход через подтверждение в NEUROMIX Telegram-боте: `/login` → одноразовый deep link `/start auth_...` → кнопки «Подтвердить / Отклонить» → сайт автоматически выдаёт существующую веб-сессию; запрос действует 5 минут, привязан к открывшему сайт браузеру, Telegram OIDC/widget остаются резервными способами;
- создание фото, видео и motion generation;
- загрузка пользовательских файлов и сохранённых референсов;
- лента, тренды, профили, remix/repeat/share;
- публикация готового собственного Genjutsu-видео в ленту и приватный повтор со своими фото/видео ([контракт](docs/GENJUTSU_FEED.md));
- синхронизация статуса задач с backend;
- статическая production-сборка без Node.js runtime на frontend-сервере.

### Сезонное оформление Mini App

В админке Telegram: `/admin` → «🎄 Новогоднее оформление» → «Включить» или «Выключить». Настройка глобальная, хранится в `bot_settings`, по умолчанию выключена. Telegram Mini App и авторизованная браузерная версия обновляют оформление при следующей успешной синхронизации bootstrap. Повторный деплой не нужен. Режим уменьшенной анимации, экономия трафика, 2G, малая память и скрытая вкладка используют статичный декор без видео. VK, публичный лендинг и экран входа не меняются.

### Media delivery

- backend выбирается через `MEDIA_STORAGE_BACKEND=local|s3`; default и старый production baseline — `local`;
- в S3 mode Selectel хранит канонический объект `uploads/<relative>`, а локальный файл является staging/cache;
- существующие `/uploads/...` URL и записи БД не переписываются;
- публичная лента и WebP-превью кешируются Cloudflare;
- приватные и временные uploads не получают годовой публичный кеш;
- DEV использует отдельный checkout/media root и не должен писать в production `static/uploads`.

Пошаговая миграция, проверка и rollback: [docs/selectel-s3-media.md](docs/selectel-s3-media.md).

## Стек

- Python 3;
- `aiogram 3`, `aiohttp`;
- SQLite/PostgreSQL compatibility layer;
- Redis для FSM/cache с fallback;
- Next.js 16, React 19, Tailwind CSS 4;
- Nginx, Docker Compose, systemd, Certbot;
- Cloudflare Free для production media proxy/cache;
- provider integrations для генерации изображений и видео;
- GitHub Actions для DEV и production CI/CD.

## Структура репозитория

```text
.
├── .github/workflows/            # DEV/production CI и deploy
├── bot/                          # Backend, Telegram handlers, Mini App API
├── data/                         # Цены и runtime data
├── docs/                         # Основная документация
├── frontend/miniapp-v0/          # Next.js Mini App frontend
├── ops/media/                    # Nginx/media-конфигурация и инструкция
├── scripts/                      # Deploy, migration, diagnostics, repair
├── static/uploads/               # Media текущего checkout/окружения
├── tests/                        # Regression и integration tests
├── cdn.sh                        # Менеджер frontend-host и удалённого deploy
└── requirements.txt
```

## Рабочий процесс разработчика

1. Получить текущий `origin/tanyapi` и создать отдельную task-ветку или worktree.
2. Добавить регрессию, внести изменение, пройти соответствующие backend/frontend проверки и review.
3. Открыть PR в `tanyapi`; дождаться зелёных обязательных CI-проверок.
4. После merge проверить production CI и автодеплой для точного merge SHA.
5. Сверить SHA контейнера и Mini App `revision.txt`, health и smoke изменённого сценария, затем проверить логи.

Обычный production deploy выполняет CI/CD. Ручной deploy используется для явно согласованного восстановления или диагностики.

## Локальные проверки

### Backend

```bash
. venv/bin/activate
python -m pytest tests/ --ignore=tests/live -m 'not live_smoke'
python -m py_compile $(find bot tests scripts -name '*.py')
```

### Frontend

Актуальный frontend gate основан на production build и Browser E2E. Jest проверяет компоненты и API-контракты; browser E2E проверяет критические пользовательские сценарии с подменёнными внешними API.

```bash
cd frontend/miniapp-v0
npm ci
npm audit --audit-level=high
npm run lint
npm run build
npx playwright install --with-deps chromium
rm -rf .e2e-server
mkdir -p .e2e-server/mini-app
cp -R out/. .e2e-server/mini-app/
node e2e/critical-flows.mjs
```

Проверка static export:

```bash
test -s out/index.html
test -d out/_next/static
grep -q '_next/static' out/index.html
```

## Ручные production-команды

Команды ниже предназначены для диагностики, первоначальной настройки или аварийного восстановления. Обычный выпуск выполняется GitHub Actions после merge task PR в `tanyapi`.

### Backend status

```bash
cd /root/tanya/banano_kling
git switch tanyapi
git status --short
sudo bash scripts/deploy_backend_docker.sh status
curl -fsS http://127.0.0.1:1888/health
```

### Frontend status

```bash
cd /root/tanya/banano_kling
sudo bash cdn.sh --remote-status tanyafrontend
```

### Media origin

```bash
cd /root/tanya/banano_kling

LETSENCRYPT_EMAIL='admin@example.com' \
ORIGIN_IPV4='144.76.188.75' \
sudo -E bash scripts/deploy_media_origin.sh
```

## Источники истины

При расхождении документации и реализации использовать следующий приоритет:

1. `.github/workflows/ci-development.yml`, `deploy-development.yml`, `deploy-frontend-development.yml` — DEV CI/CD;
2. `.github/workflows/deploy-production.yml`, `deploy-frontend-production.yml` — production CI/CD;
3. `bot/main.py` — runtime wiring и HTTP server;
4. `bot/miniapp.py` — Mini App API и auth contracts;
5. `bot/config.py` — env surface;
6. `frontend/miniapp-v0/lib/api.ts` и `lib/app-context.tsx` — frontend runtime contract;
7. `data/price.json` и `bot/services/preset_manager.py` — модели и цены;
8. `tests/` — ожидаемое поведение;
9. документация.

## Документация

- [docs/development-deployment.md](docs/development-deployment.md) — DEV-бот, отдельные credentials, autodeploy и promotion `dev -> tanyapi`;
- [docs/README.md](docs/README.md) — карта документации;
- [docs/production_auto_deploy.md](docs/production_auto_deploy.md) — production autodeploy строго из `tanyapi`;
- [docs/architecture.md](docs/architecture.md) — архитектура и потоки данных;
- [docs/production-deployment.md](docs/production-deployment.md) — полный production deploy от DNS до smoke tests;
- [docs/miniapp-frontend-deployment.md](docs/miniapp-frontend-deployment.md) — frontend/CDN и `cdn.sh`;
- [ops/media/README.md](ops/media/README.md) — media-домен, Nginx, SSL и Cloudflare;
- [docs/environment.md](docs/environment.md) — переменные окружения;
- [docs/runbook.md](docs/runbook.md) — ежедневная эксплуатация;
- [docs/troubleshooting.md](docs/troubleshooting.md) — диагностика и аварийные сценарии;
- [docs/branding.md](docs/branding.md) — правила бренда NEUROMIX;
- [frontend/miniapp-v0/README.md](frontend/miniapp-v0/README.md) — frontend development и build.

## Безопасность

- не коммитить `.env`, Telegram bot tokens, provider/payment keys, private keys и Cloudflare credentials;
- не использовать production `BOT_TOKEN` в DEV runtime;
- не использовать одну database, Redis prefix, upload root или payment webhook для DEV и production;
- DEV workflows не должны fallback на `PROD_*` secrets;
- environment `development` ограничить веткой `dev`, environment `production` — веткой `tanyapi`;
- не передавать секреты в аргументах команд, если они попадут в shell history;
- хранить Cloudflare token в root-only файле;
- не публиковать backend runtime port наружу без необходимости;
- перед ручными аварийными действиями создавать backup и проверять `nginx -t`;
- HTML не кешировать надолго, hashed assets кешировать как immutable;
- не использовать `rsync --delete` при обычном frontend deploy из-за кеша Telegram WebView.
