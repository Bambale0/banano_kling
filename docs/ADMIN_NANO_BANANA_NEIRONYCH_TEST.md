# Nano Banana 2.1 / Pro — закрытый тест Нейроныча

Telegram → 🧪 Тест → 🍌 Nano Banana 2.1 · Нейроныч или Nano Banana Pro · Нейроныч.
Оба пункта используют одну приватную лабораторию; модель выбирается явно.
Все callback и FSM-обработчики проверяют настроенного администратора и личный чат.
Mini App, публичные модели, цены, пользовательский баланс и их маршрутизация не меняются.

## Контракт

- Точные slug: `nano-banana-2.1`, `nano-banana-pro`.
- Конфигурация: существующие `NEIRONYCH_API_KEY`, `NEIRONYCH_API_BASE_URL`,
  `NEIRONYCH_HTTP_TIMEOUT_SECONDS`. Перед новым платным вызовом проверяется GET /v1/models.
- Text: POST /v1/images/generations. Edit: POST /v1/images/edits,
  `images: [{"image_url": "https://..."}]`. Параметры на верхнем уровне:
  model, prompt, aspect_ratio, resolution (1k/2k/4k), n=1, response_format=b64_json.
- Обе модели: 1:1, 16:9, 9:16, 4:3, 3:4, 3:2, 2:3, 5:4, 4:5, 21:9.
  Только 2.1: 1:4, 4:1, 1:8, 8:1.
- До 14 HTTPS-референсов; Telegram-файлы JPEG/PNG/WEBP до 20 МБ
  сохраняются существующим механизмом reusable reference storage. Один результат
  за запуск, чтобы ограничить расходы тестового аккаунта. Промпт до 20 000 символов.
- Синхронный API возвращает data[0].b64_json и X-Request-Id. Изображение
  проверяется Pillow и передаётся без перекодирования как документ.
- Пользовательские бананы не списываются; расходуется баланс Нейроныча.
  Статус показывает actual_charge_rub, если API его вернул. Тарифы не дублируются в коде.

## Восстановление

В bot_settings по admin ID хранятся черновик и последняя задача:
immutable request body/path, client UUID, state, provider request ID и Telegram
document file_id после подтверждённой отправки. UUID записывается до POST
и передаётся в Idempotency-Key и X-Client-Request-Id. Запуск защищён nonce
и per-admin lock; старая кнопка не создаёт вторую задачу. Нет автоматического
повтора платного POST, скрытого переключения на KIE или смены ключа при timeout.

Статус: GET /api/v1/generations/by-client-request-id/{UUID}.
При неопределённом исходе кнопка «Получить / восстановить» повторяет
точно исходный POST с исходным ключом, используя replay Нейроныча.
Подтверждённая доставка повторно использует Telegram file_id без API.
Если отправка не удалась, задача сохраняется в ready и повтор доступен.
Upstream хранит ответы ограниченное время; до успешной доставки не откладывайте
восстановление. Это не video API: webhook/polling не требуются, используется
синхронная выдача плюс отдельный read-only status endpoint.
В логах только admin_id, client_request_id, model, provider ID, status;
без токенов, промптов и URL референсов.

## Проверки

`tests/test_neironych_nano_banana_admin_lab.py`: payload обоих моделей,
валидация разрешений/пропорций/референсов, native paths, каталог,
повтор с тем же ключом, отказ не-админу, nonce и повторная доставка.
Проверить protected tanyapi CI, exact-SHA deploy и живую генерацию каждой модели.
