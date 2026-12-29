# Полная карта интеграции AI-моделей через kie.ai

> **Дата:** 29.06.2026  
> **Назначение:** Документация по всем AI-моделям, их маппингу, маршрутизации и полноценной интеграции в проект  
> **Основной провайдер:** `https://api.kie.ai` (KIE = Kie.ai)

---

## 1. АРХИТЕКТУРА ИНТЕГРАЦИИ

### 1.1. Роль kie.ai

**kie.ai** выступает как **роутер/прокси/Market API** ко множеству моделей. Почти все сервисы отправляют POST на единый эндпоинт с полем `model`, которое выбирает конкретную модель внутри KIE.

### 1.2. Основные эндпоинты KIE

| Эндпоинт | Назначение | Используется в |
|---|---|---|
| `POST /api/v1/jobs/createTask` | Создание задачи генерации | Kling, Grok, GPT Image, Seedream, Seedance, Wan 2.7, Nano Banana Pro/2 |
| `GET /api/v1/jobs/recordInfo` | Получение статуса задачи | Все сервисы-наследники KlingService |
| `POST /api/file-stream-upload` | Загрузка файлов (refs) | KieFileUploadService |
| `POST /codex/v1/responses` | Responses API (GPT-5.5) | Photo/Video Prompt Service |
| `/gpt-5-2/v1/chat/completions` | Chat Completions | AI Assistant, Admin AI |
| `/claude/v1/messages` | Claude API | Admin AI |
| `/api/v1/veo/generate` | Veo 3.1 Video | VeoService |

### 1.3. API-ключи (из config.py)

| Переменная | Назначение |
|---|---|
| `KIE_AI_API_KEY` | **Основной ключ** для всех kie.ai запросов |
| `NANOBANANA_API_KEY` | Legacy ключ (используется как fallback для KIE) |
| `GEMINI_API_KEY` | Нативный Gemini API (fallback) |
| `KLING_API_KEY` / `PIAPI_API_KEY` | Legacy Kling ключи |
| `NANOBANANA2_FALLBACK_API_KEY` | Fallback для Nano Banana 2 (Gemini-compat) |
| `NANO_BANANA_PRO_FALLBACK_API_KEY` | Fallback для Nano Banana Pro (Gemini-compat) |
| `REPLICATE_API_TOKEN` | Replicate API (старая интеграция) |

### 1.4. Базовые URL

```python
KIE_BASE_URL = "https://api.kie.ai"
NANOBANANA_BASE_URL = "https://api.nanobanana.com/v1"
PIAPI_BASE_URL = "https://api.piapi.ai"
NOVITA_BASE_URL = "https://api.novita.ai"
FREEPIK_BASE_URL = "https://api.freepik.com/v1"
```

---

## 2. ПОЛНАЯ КАРТА МОДЕЛЕЙ

### 2.1. Видео-модели (Video)

#### 2.1.1. Kling 3.0 (v3_std, v3_pro)

| Параметр | Значение |
|---|---|
| **Внутренний ID** | `v3_std`, `v3_pro`, `kling_v3`, `kling_3`, `kling_3_pro` |
| **Модель Kie.ai** | `kling-3.0/video` |
| **Сервис** | `KlingService.generate_kling_3_video()` |
| **Параметры** | prompt, mode (std/pro), duration (3-15), aspect_ratio (16:9/9:16/1:1), image_urls, sound (bool), multi_shots, kling_elements, callBackUrl |
| **Длительность** | 3-15 секунд |
| **Особенности** | Поддержка multi-shots, Kling Elements (до 3 элементов), звук |
| **Цена** | `KlingService` — базовая |

#### 2.1.2. Kling 2.5 Turbo Pro (v26_pro)

| Параметр | Значение |
|---|---|
| **Внутренний ID** | `v26_pro`, `kling_25_turbo_pro` |
| **Модели Kie.ai** | `kling/v2-5-turbo-text-to-video-pro` (текст→видео), `kling/v2-5-turbo-image-to-video-pro` (изображ→видео) |
| **Сервис** | `KlingService.generate_kling_25_turbo_video()` |
| **Параметры** | prompt, duration (5/10), aspect_ratio, image_url (опц.), negative_prompt, cfg_scale (0.0-1.0), callBackUrl |
| **Длительность** | 5 или 10 секунд |
| **Цена** | Базовая через `pricing_final` |

#### 2.1.3. Kling AI Avatar (avatar_std, avatar_pro)

| Параметр | Значение |
|---|---|
| **Внутренний ID** | `avatar_std`, `avatar_pro`, `kling_avatar_std`, `kling_avatar_pro` |
| **Модели Kie.ai** | `kling/ai-avatar-standard`, `kling/ai-avatar-pro` |
| **Сервис** | `KlingService.generate_kling_ai_avatar()` |
| **Вход** | image_url (фото персонажа), audio_url (аудио), prompt |
| **Особенности** | Генерация говорящего аватара |

#### 2.1.4. Kling Motion Control (motion_control)

| Параметр | Значение |
|---|---|
| **Внутренний ID** | `motion_control_v26`, `motion_control_v30`, `kling-2.6/motion-control`, `kling-3.0/motion-control` |
| **Модели Kie.ai** | `kling-2.6/motion-control`, `kling-3.0/motion-control` |
| **Сервис** | `KlingService.generate_motion_control()` |
| **Вход** | image_url (фото персонажа), video_urls (видео движения), preset_motion, prompt, motion_direction, mode (720p/1080p) |

#### 2.1.5. Kling Glow (glow)

| Параметр | Значение |
|---|---|
| **Внутренний ID** | `glow` |
| **Модель Kie.ai** | Специальная (Motion Control c glow) |
| **Сервис** | `KlingService.generate_video()` → `generate_motion_control()` |
| **Особенности** | Перенос glow-стиля на референсного персонажа |

#### 2.1.6. Grok Imagine (grok_imagine)

| Параметр | Значение |
|---|---|
| **Внутренний ID** | `grok_imagine` |
| **Модель Kie.ai** | `grok-imagine/image-to-video` |
| **Сервис** | `GrokService.generate_image_to_video()` |
| **Вход** | image_urls (до 7), prompt, mode, duration, resolution, aspect_ratio |
| **Особенности** | Превращает изображения в видео |
| **Цена** | 6🍌 (по умолчанию) |

#### 2.1.7. Grok Imagine 1.5 (grok_imagine_v15)

| Параметр | Значение |
|---|---|
| **Внутренний ID** | `grok_imagine_v15` |
| **Модель Kie.ai** | `grok-imagine-video-1-5-preview` |
| **Сервис** | `GrokService.generate_image_to_video_v15()` |
| **Вход** | 1 image_url, prompt, duration (1-15), resolution (480p/720p), aspect_ratio |
| **Особенности** | **NEW** — улучшенное качество, поддержка resolution/aspect_ratio |
| **Цена** | 8🍌 (по умолчанию) |

#### 2.1.8. Grok Imagine i2i (grok_imagine_i2i)

| Параметр | Значение |
|---|---|
| **Внутренний ID** | `grok_imagine_i2i` |
| **Модель Kie.ai** | `grok-imagine/image-to-image` |
| **Сервис** | `GrokService.generate_image_to_image()` |
| **Вход** | image_urls, prompt |
| **Особенности** | Генерация изображения из изображения + промпта |

#### 2.1.9. Bytedance Seedance 2.0 (seedance_2)

| Параметр | Значение |
|---|---|
| **Внутренний ID** | `seedance_2` |
| **Модель Kie.ai** | `bytedance/seedance-2` |
| **Сервис** | `SeedanceService.generate_video()` |
| **Вход** | prompt, duration (5-15), aspect_ratio (16:9/9:16/1:1), resolution (480p/720p/1080p), first_frame_url, last_frame_url, reference_image_urls (до 9), reference_video_urls (до 3), reference_audio_urls (1), return_last_frame, generate_audio, web_search |
| **Особенности** | first/last-frame НЕ совместимы с multimodal references. Перед отправкой provider boundary нормализует Seedance reference tags в канонический вид `@Image1`, `@Video1`, `@Audio1`; legacy-варианты с другим регистром/пробелами исправляются. Если старый prompt нумеровал все media одним рядом (`@IMAGE 4` при 3 image + 1 video), alias переводится в `@Video1`. Запрос блокируется до KIE, если prompt ссылается на reference tag, для которого нет фактически переданного media. После загрузки Seedance video-reference UI больше не предлагает действие, которое молча очищает этот reference. |
| **Цена** | 5🍌 (по умолчанию) |

#### 2.1.10. Veo 3.1 (veo3, veo3_fast, veo3_lite)

| Параметр | Значение |
|---|---|
| **Внутренний ID** | `veo3`, `veo3_fast`, `veo3_lite` |
| **Эндпоинт** | `POST https://api.kie.ai/api/v1/veo/generate` |
| **Сервис** | `VeoService` (отдельный, не наследник KlingService) |
| **Модели** | Google Veo 3.1 — Quality / Fast / Lite |
| **Цена** | 6🍌 (по умолчанию) |

#### 2.1.11. Gemini Omni (gemini_omni)

| Параметр | Значение |
|---|---|
| **Внутренний ID** | `gemini_omni`, `gemini_omni_video`, `gemini_omni_audio`, `gemini_omni_character` |
| **Сервис** | `GeminiOmniService` |
| **Особенности** | Поддержка аудио и character ID |
| **Под-типы** | video (фото→видео), audio (аудио→видео), character (персонаж→видео) |
| **Цена** | от 6🍌 |

---

### 2.2. Изображения (Image Models)

#### 2.2.1. Nano Banana Pro (banana_pro / nano_banana_pro)

| Параметр | Значение |
|---|---|
| **Внутренний ID** | `banana_pro`, `nano_banana_pro`, `nanobanana` |
| **Модель Kie.ai** | `nano-banana-pro` |
| **Сервис** | `NanoBananaProService.create_task()` |
| **Параметры** | prompt, image_input, aspect_ratio, resolution (1K/2K/4K), output_format |
| **Primary** | `KIE_AI_API_KEY` → `https://api.kie.ai` |
| **Fallback** | `NANO_BANANA_PRO_FALLBACK_API_KEY` → `api.apiyi.com` (Gemini-compat, модель `gemini-3-pro-image-preview`) |
| **Эндпоинт KIE** | `POST /api/v1/jobs/createTask` |
| **Загрузка файлов** | Через `KieFileUploadService` → `/api/file-stream-upload` |
| **Цена** | 1.5🍌 для 1K/2K, 2🍌 для 4K |

#### 2.2.2. Nano Banana 2 (banana_2 / nano_banana_2)

| Параметр | Значение |
|---|---|
| **Внутренний ID** | `banana_2`, `nano_banana_2` |
| **Модель Kie.ai** | `nano-banana-2` |
| **Сервис** | `NanoBanana2Service.create_task()` |
| **Primary** | `KIE_AI_API_KEY` → `https://api.kie.ai` |
| **Fallback** | `NANOBANANA2_FALLBACK_API_KEY` → `api.apiyi.com` (Gemini-compat, модель `gemini-3.1-flash-image-preview`) |
| **Цена** | 1.5🍌 для 1K/2K, 2🍌 для 4K |

#### 2.2.3. GPT Image 2 (flux_pro)

| Параметр | Значение |
|---|---|
| **Внутренний ID** | `flux_pro`, `gpt_image`, `gpt_image_2` |
| **Модели Kie.ai** | `gpt-image-2-text-to-image` (text→img), `gpt-image-2-image-to-image` (img→img) |
| **Сервис** | `GPTImageService` (наследует `KlingService`) |
| **Параметры** | prompt, aspect_ratio (auto/1:1/9:16/16:9/4:3/3:4), nsfw_checker, input_urls (для i2i), callBackUrl |
| **Ограничения** | prompt ≤ 20000 символов, input_urls ≤ 16 |
| **Эндпоинт** | `POST /api/v1/jobs/createTask` |
| **Цена** | 5🍌 |

#### 2.2.4. Seedream 4.5 Edit (seedream_edit)

| Параметр | Значение |
|---|---|
| **Внутренний ID** | `seedream_edit`, `seedream` |
| **Модель Kie.ai** | `seedream/4.5-edit` |
| **Сервис** | `SeedreamService` (наследует `KlingService`) |
| **Параметры** | prompt, image_urls (до 5), aspect_ratio, quality (basic/high), nsfw_checker, callBackUrl |
| **Поддержка AR** | 1:1, 4:3, 3:4, 16:9, 9:16, 2:3, 3:2, 21:9 |
| **Цена** | 4🍌 |

#### 2.2.5. Seedream 5 Pro (seedream_5_pro)

| Параметр | Значение |
|---|---|
| **Внутренний ID** | `seedream_5_pro` |
| **Модели Kie.ai** | `seedream/5-pro-text-to-image` (text→img), `seedream/5-pro-image-to-image` (img→img) |
| **Сервис** | `SeedreamService` |
| **Параметры** | prompt, aspect_ratio, quality (basic/high), image_urls (опц. для i2i), callBackUrl |
| **Роутинг** | Без `image_urls` → text-to-image, с `image_urls` → image-to-image |
| **Поддержка AR** | 1:1, 4:3, 3:4, 16:9, 9:16, 2:3, 3:2, 21:9 |
| **Цена** | Временно тот же tier, что и `seedream_edit` |

#### 2.2.6. Wan 2.7 Image (wan_27)

| Параметр | Значение |
|---|---|
| **Внутренний ID** | `wan_27`, `wan` |
| **Модели Kie.ai** | `wan/2-7-image-pro` (по умолч.), `wan/2-7-image` |
| **Сервис** | `Wan27Service` (наследует `KlingService`) |
| **Параметры** | prompt, aspect_ratio, input_urls (до 9), n (1-4 / 1-12 sequential), resolution, pro, enable_sequential, thinking_mode, watermark, seed, callBackUrl |
| **Особенности** | thinking_mode только для text-to-image; sequential → до 12 изображений |
| **Цена** | 5🍌 |

#### 2.2.7. Gemini Image (banana_api legacy)

| Параметр | Значение |
|---|---|
| **Внутренний ID** | `flash`, `pro` (legacy) |
| **Модели** | `google/gemini-2.5-flash-image`, `google/gemini-3-pro-image-preview` |
| **Сервис** | `GeminiService` (отдельный, не через KIE) |
| **Эндпоинт** | `https://api.nanobanana.com/v1/chat/completions` (Nano Banana) или нативный Gemini API |
| **Параметры** | prompt, model, image_input, aspect_ratio, resolution (1K/2K/4K), enable_search, reference_images (до 14), preserve_faces |
| **Особенности** | Multi-turn chat, edit image, style transfer, composite, search grounding, thinking mode |
| **Статус** | **Устаревшая интеграция** — заменена на Nano Banana Pro/2 через KIE |

---

### 2.3. Текстовые / Чат-модели (Text/Chat)

#### 2.3.1. Gemini 3.1 Pro — анализ фото и видео

Основной маршрут `PhotoPromptService`, `VideoPromptService` и фото-входа `PromptAnalyzerV2Service` — `KieGemini31Service`: `POST /gemini-3.1-pro/v1/chat/completions`, Bearer `KIE_AI_API_KEY`. [Контракт KIE](https://docs.kie.ai/market/gemini/gemini-3-1-pro): фото и видео передаются одинаково через `image_url.url`, `stream=false`, `include_thoughts=false`, `reasoning_effort=high`. Видео передаётся целиком.

Выбор хранится в `bot_settings.media_analysis_provider`: `kie_gemini31` по умолчанию, `qwen38` для переключения обратно. Администратор может посмотреть его командой `/analysis_provider` и изменить через `/analysis_provider kie_gemini31` или `/analysis_provider qwen38`. Изменение аудируется через `updated_by_telegram_id`; другие аккаунты не имеют доступа. Новая миграция не требуется.

При выборе `qwen38` фото, фото V2 и видео идут через Нейроныча. Используются `NEIRONYCH_API_KEY`, HTTPS-адрес `NEIRONYCH_API_BASE_URL` и `NEIRONYCH_MEDIA_MODEL` (по умолчанию `gpt-6.2-sol`). GPT 6.2 Sol использует `POST /v1/responses` с input_image, кадрами с таймкодами и reasoning.effort=low; явно выбранная Qwen 3.8 сохраняет `POST /v1/chat/completions`. Каждая операция получает отдельный Idempotency-Key, сетевые повторы сохраняют его. При HTTP 503 от явно выбранной основной модели Qwen 3.8 резервная `NEIRONYCH_MEDIA_FALLBACK_MODEL` (по умолчанию `qwen4-max`, пустое значение отключает) допускается только после подтверждения через API статуса исходной операции: тот же ключ и модель, окончательная ошибка, отсутствие списания. Резервный запрос сохраняет исходные изображения/кадры, имеет отдельный детерминированный ключ и выполняется без thinking. Неизвестный результат, тайм-аут, ошибки авторизации и оплаты не запускают резервную модель. Для GPT 6.2 Sol повтор сохраняет исходный ключ и модель; автоматического перехода на Qwen нет. Если резерв завершился неудачей, третья автоматическая генерация не запускается. Явно выбранная администратором legacy-модель и голос не меняются. Чистый текст в режиме qwen38 и текстовый ассистент используют отдельный NEIRONYCH_TEXT_MODEL (по умолчанию qwen4-max), через Neironych /v1/chat/completions, с цепочкой Qwen4 Max → Qwen 3.8 Max → GPT 6.2 Sol (Responses) только после подтверждённого отказа до допуска: совпадающая квитанция 503 либо точный первый ответ 404 model_not_available. Настраивается NEIRONYCH_TEXT_FALLBACK_MODELS; ошибки после принятия, неизвестный результат, тайм-аут, авторизация и оплата не меняют модель. Фото/видео не изменены.

Нейроныч не принимает video_url для этой модели. FFmpeg извлекает до `NEIRONYCH_VIDEO_FRAMES` кадров (24 по умолчанию, диапазон 1–48, до 2 кадров/с). Кадры отправляются как image_url в хронологическом порядке с примерными отметками времени при известной длительности. Звук и события между кадрами не анализируются. При неудаче цепочки Qwen видео не запускает дополнительную генерацию через KIE. Фото в OpenRouter не пересылаются. Переключение на `kie_gemini31` сохраняется. Цены для пользователей и порядок возврата не меняются.

Настройки транспорта: `KIE_MEDIA_ANALYSIS_TIMEOUT_SECONDS` (по умолчанию 180, ограничен 1–300 сек на попытку), `KIE_MEDIA_ANALYSIS_MAX_ATTEMPTS` (по умолчанию 2, ограничен 1–3). Повторяются сетевые ошибки, HTTP 429 и 5xx; HTTP 4xx, пустой/некорректный ответ не повторяются. Логи связывают модель, request_id, user_id, попытку, статус, конечный результат и переход на резервного провайдера; категории ошибок не содержат медиа, промпта, тела ответа или ключа.

Для синхронного Mini App анализа `POST /mini-app/api/photo-to-prompt` production nginx использует отдельный exact location с `proxy_read_timeout 900s` на `tanyapi.chillcreative.ru`, `tanyapp.chillcreative.ru` и `tanyapp.xn--e1aikcel5c5a.online`. Это покрывает стандартную ограниченную цепочку Gemini + Qwen; остальные API остаются на прежнем таймауте. При повышении попыток/таймаутов провайдеров нужно согласовать общий бюджет с прокси. Деплой Mini App не управляет nginx; конфигурация хранится на сервере. Проверено на синтетических фото и видео 2026-09-29.

#### GPT-5.5 + Responses API — голос и резервный маршрут

| Параметр | Значение |
|---|---|
| **Эндпоинт** | `POST /codex/v1/responses` |
| **Используется** | Голосовой вход PhotoPromptService/PromptAnalyzerV2Service и legacy VideoPromptService при отключённой конфигурации Нейроныча |
| **Модель** | `gpt-5-5` (переменная `PHOTO_PROMPT_MODEL`) |
| **Дополнительно** | Поддержка аудио-входа (max 10MB), видео без тестовых ограничений по размеру и длительности. Скачивание зависит от Telegram, для внешних URL действует общая защита загрузки медиа |

#### 2.3.2. AI Assistant + Admin AI

| Параметр | Значение |
|---|---|
| **Эндпоинт** | `/gpt-5-2/v1/chat/completions` |
| **Альтернатива** | `/claude/v1/messages` (Claude API) |
| **Сервисы** | `ai_assistant_service.py`, `admin_ai_service.py` |
| **Используется** | Помощник для пользователей, AI-админ |

---

## 3. МАППИНГ: ВНУТРЕННИЙ ID → MODEL KIE.AI

### 3.1. Полный маппинг видео-моделей

| internal_id | kie.ai model | service_class | endpoint |
|---|---|---|---|
| `v3_std` | `kling-3.0/video` | `KlingService` | createTask |
| `v3_pro` | `kling-3.0/video` (mode=pro) | `KlingService` | createTask |
| `v26_pro` | `kling/v2-5-turbo-text-to-video-pro` / `kling/v2-5-turbo-image-to-video-pro` | `KlingService` | createTask |
| `avatar_std` | `kling/ai-avatar-standard` | `KlingService` | createTask |
| `avatar_pro` | `kling/ai-avatar-pro` | `KlingService` | createTask |
| `motion_control_v26` | `kling-2.6/motion-control` | `KlingService` | createTask |
| `motion_control_v30` | `kling-3.0/motion-control` | `KlingService` | createTask |
| `glow` | (Motion Control c glow-style) | `KlingService` | createTask |
| `grok_imagine` | `grok-imagine/image-to-video` | `GrokService` | createTask |
| `grok_imagine_v15` | `grok-imagine-video-1-5-preview` | `GrokService` | createTask |
| `grok_imagine_i2i` | `grok-imagine/image-to-image` | `GrokService` | createTask |
| `seedance_2` | `bytedance/seedance-2` | `SeedanceService` | createTask |
| `veo3` / `veo3_fast` / `veo3_lite` | (Veo API) | `VeoService` | `/api/v1/veo/generate` |
| `gemini_omni` | (Gemini Omni) | `GeminiOmniService` | createTask |
| `gemini_omni_video` | (Gemini Omni Video) | `GeminiOmniService` | createTask |
| `gemini_omni_audio` | (Gemini Omni Audio) | `GeminiOmniService` | createTask |
| `gemini_omni_character` | (Gemini Omni Character) | `GeminiOmniService` | createTask |

### 3.2. Полный маппинг изображений

| internal_id | kie.ai model | service_class | загрузка refs |
|---|---|---|---|
| `banana_pro` / `nano_banana_pro` | `nano-banana-pro` | `NanoBananaProService` | KieFileUploadService |
| `banana_2` / `nano_banana_2` | `nano-banana-2` | `NanoBanana2Service` | KieFileUploadService |
| `flux_pro` / `gpt_image_2` | `gpt-image-2-text-to-image` / `gpt-image-2-image-to-image` | `GPTImageService` | — |
| `seedream_edit` | `seedream/4.5-edit` | `SeedreamService` | KieFileUploadService |
| `seedream_5_pro` | `seedream/5-pro-text-to-image` / `seedream/5-pro-image-to-image` | `SeedreamService` | KieFileUploadService |
| `wan_27` / `wan` | `wan/2-7-image-pro` / `wan/2-7-image` | `Wan27Service` | — |
| `flash` / `pro` (legacy) | `google/gemini-2.5-flash-image` / `google/gemini-3-pro-image-preview` | `GeminiService` | — |

### 3.3. Отображение для пользователя (keyboards.py)

#### VIDEO_MODEL_LABELS

```python
{
    "v3_std": "Kling v3",
    "v3_pro": "Kling 3.0",
    "v26_pro": "Kling 2.5 Turbo Pro",
    "avatar_std": "Kling AI Avatar Standard",
    "avatar_pro": "Kling AI Avatar Pro",
    "motion_control_v26": "Kling 2.6 Motion Control",
    "grok_imagine": "Grok Imagine",
    "grok_imagine_v15": "Grok Imagine 1.5",
    "seedance_2": "Bytedance Seedance 2.0",
    "glow": "Kling Glow",
    "veo3": "Veo 3.1 Quality",
    "veo3_fast": "Veo 3.1 Fast",
    "veo3_lite": "Veo 3.1 Lite",
    "gemini_omni": "Gemini Omni",
    "gemini_omni_video": "Gemini Omni Video",
    "gemini_omni_audio": "Gemini Omni Audio",
    "gemini_omni_character": "Gemini Omni Character",
}
```

#### IMAGE_MODEL_LABELS

```python
{
    "flux_pro": "GPT Image 2",
    "banana_pro": "Nano Banana Pro",
    "banana_2": "Nano Banana 2",
    "seedream_edit": "Seedream 4.5",
    "seedream_5_pro": "Seedream 5 Pro",
    "grok_imagine_i2i": "Grok Imagine",
    "wan_27": "Wan 2.7 Pro",
    "nanobanana": "Nano Banana Pro",
}
```

---

## 4. СТРУКТУРА ЗАПРОСА KIE

### 4.1. Единый формат createTask

```python
payload = {
    "model": "kling-3.0/video",        # Идентификатор модели в KIE
    "input": {
        # Параметры зависят от модели
        "prompt": "...",
        "aspect_ratio": "16:9",
        ...
    },
    "callBackUrl": "https://..."        # Опционально: вебхук для уведомлений
}
```

### 4.2. Формат ответа createTask

```python
{
    "code": 200,
    "data": {
        "taskId": "uuid-задачи"
    },
    "msg": "success"
}
```

### 4.3. Формат статуса задачи

```python
# GET /api/v1/jobs/recordInfo?taskId=...
{
    "data": {
        "status": "succeeded",          # или "pending", "running", "failed"
        "output": "https://result.url", # URL результата
        "taskId": "uuid-задачи"
    }
}
```

---

## 5. МАРШРУТИЗАЦИЯ (ROUTING)

### 5.1. Видео-маршрутизация

В `KlingService.generate_video()`:

1. **Проверка на NON_KLING_MODELS** — если модель в этом списке, возвращается ошибка (предотвращает случайную отправку image-моделей в Kling)
2. **Motion Control** → `generate_motion_control()`
3. **Kling 3.0** (v3, omni) → `generate_kling_3_video()`
4. **Kling 2.5 Turbo** (v26_pro) → `generate_kling_25_turbo_video()`
5. **Avatar** → `generate_kling_ai_avatar()`
6. **Glow** → `generate_motion_control()` (с glow-style)
7. **Остальное** → ошибка unsupported_model

### 5.2. Изображения — маршрутизация

В `handlers/generation.py` через `img_service`:

- `banana_pro` / `nano_banana_pro` → `NanoBananaProService`
- `banana_2` / `nano_banana_2` → `NanoBanana2Service`
- `flux_pro` / `gpt_image_2` → `GPTImageService`
- `seedream_edit` → `SeedreamService`
- `seedream_5_pro` → `SeedreamService`
- `wan_27` → `Wan27Service`
- `grok_imagine_i2i` → `GrokService`
- `flash` / `pro` (legacy) → `GeminiService`

### 5.3. NON_KLING_MODELS (защита от неверной маршрутизации)

```python
NON_KLING_MODELS = {
    "grok_imagine", "grok_imagine_v15", "seedance_2",
    "grok_imagine_i2i", "banana_pro", "banana_2",
    "seedream_edit", "flux_pro", "gpt_image_2",
    "nano_banana_pro", "nano_banana_2",
}
```

---

## 6. СТОИМОСТЬ (pricing_final.py)

### 6.1. Image модели

| internal_id | стоимость (🍌) |
|---|---|
| `nanobanana`, `banana_pro`, `banana_2` | 1.5 для 1K/2K, 2 для 4K |
| `nano_banana`, `nano_banana_pro`, `nano_banana_2` | 1.5 для 1K/2K, 2 для 4K |
| `seedream`, `seedream_edit` | 4 |
| `grok_imagine_i2i`, `grok` | 3 |
| `gpt_image_2`, `gpt_image` | 5 |
| `wan_27`, `wan` | 5 |

### 6.2. Видео модели

Цена рассчитывается через `preset_manager.get_video_cost_per_second()`.

---

## 7. FALLBACK-ПРОВАЙДЕРЫ

### 7.1. Nano Banana Pro / Nano Banana 2

Оба сервиса поддерживают двухуровневую архитектуру:

1. **Primary:** `KIE_AI_API_KEY` → `https://api.kie.ai`
2. **Fallback:** `NANO_BANANA_PRO_FALLBACK_API_KEY` / `NANOBANANA2_FALLBACK_API_KEY` → `api.apiyi.com`

При отказе primary, запрос автоматически перенаправляется на Gemini-совместимый fallback:
- **Pro:** модель `gemini-3-pro-image-preview` + проприетарный `imageConfig`
- **Banana 2:** модель `gemini-3.1-flash-image-preview` + проприетарный `imageConfig`

### 7.2. GeminiService (legacy)

Многоуровневый fallback:
1. Nano Banana API (`api.nanobanana.com/v1/chat/completions`)
2. Нативный Gemini API (`google-genai` SDK)

---

## 8. ЗАГРУЗКА ФАЙЛОВ (KieFileUploadService)

**Базовый URL:** `https://kieai.redpandaai.co`

### 8.1. Процесс

1. Получает локальный путь к файлу из `static/uploads/`
2. Проверяет кэш (48h TTL)
3. Если файл имеет стабильный публичный URL → использует его
4. Иначе → POST `multipart/form-data` на `/api/file-stream-upload`
5. Возвращает временный URL для использования в `image_urls`

### 8.2. Используется в

- `NanoBananaProService` (загрузка референсов)
- `NanoBanana2Service` (загрузка референсов)
- `SeedreamService` (загрузка референсов)
- `SeedanceService` (загрузка first/last frame + reference images)
- `GrokService` (загрузка референсов)

### 8.3. Кэширование

- Ключ: `{local_path}:{st_size}:{st_mtime_ns}`
- TTL: 48 часов

---

## 9. ОБРАБОТКА ВЕБХУКОВ (Callbacks)

Все сервисы поддерживают опциональный `callBackUrl` для асинхронного получения результата.

### 9.1. KIE Webhook

- **Путь:** `/webhook/kie_ai` (настраивается через `KIE_AI_WEBHOOK_PATH`)
- **Полный URL:** `config.kie_notification_url`
- **Обработчик:** `KIE_AI_WEBHOOK_PATH`

#### Подтверждение результата KIE (2026-10-01)

Маршруты `/webhook/kie_ai`, `/webhooks/kie` и `/webhook/kie_seedance25` используют callback как сигнал с task ID. Статус, ошибка и ссылки из входящего payload не являются основанием для изменения задачи: обработчик получает текущую запись через авторизованный provider API. Market использует `GET /api/v1/jobs/recordInfo`, Veo — `GET /api/v1/veo/record-info`, выбранный по сохранённой модели задачи.

HMAC не является обязательным условием обработки: в используемой интеграции его работоспособность не подтверждена владельцем. [Документированный HMAC](https://docs.kie.ai/common-api/webhook-verification) подписывает ID и timestamp, а проверка provider record также подтверждает статус и URL результата. Существующий optional query-secret generic-маршрута сохраняется как дополнительный фильтр.

- Неизвестные, завершённые и устаревшие ID после retry игнорируются; актуальность проверяется повторно после provider GET.
- Состояния pending/generating не переводят задачу в failed. Ошибка получения записи, неизвестный формат или несовпавший task ID возвращают HTTP503 без изменения задачи, чтобы событие можно было повторить.
- Окончательный generic failure использует атомарный переход pending/processing→failed и возврат в одной транзакции, с проверкой текущего provider ID. Повторный callback не начисляет возврат второй раз. Новые выполненные возвраты сохраняют refund_claimed/refund_state.
- Обработка callback одной задачи сериализуется в текущем единственном bot process: блокировка охватывает provider GET, запуск платного retry и доставку. Повтор после смены provider ID игнорируется. Перед переходом к нескольким bot workers потребуется межпроцессный processing claim; текущая блокировка такой гарантии не даёт.
- Поток Seedance 2.5 сохраняет существующее транзакционное подтверждение возврата и периодическую сверку/доставку результата.

Контракты: [Market recordInfo](https://docs.kie.ai/market/common/get-task-detail), [Veo record-info](https://docs.kie.ai/old-model/veo3-api/get-veo-3-video-details). Для Veo successFlag0 означает обработку,1 — успех,2/3 — отказ.

### 9.2. Другие вебхуки

| Сервис | Путь | Свойство config |
|---|---|---|
| Kling (legacy) | `/webhook/kling` | `kling_notification_url` |
| Replicate | `/webhook/replicate` | `replicate_notification_url` |
| Z Image Turbo | `/webhook/z-image-turbo` | `z_image_turbo_notification_url` |
| Wanx | `/webhook/wanx` | `wanx_notification_url` |

---

## 10. НЕОБХОДИМЫЕ ПЕРЕМЕННЫЕ ОКРУЖЕНИЯ (полный список)

### 10.1. Обязательные

```bash
# Telegram
BOT_TOKEN=

# Основной ключ AI (kie.ai)
KIE_AI_API_KEY=

# Вебхуки
WEBHOOK_HOST=
```

### 10.2. Опциональные / Fallback

```bash
# Nano Banana
NANOBANANA_API_KEY=                # Для GeminiService + fallback для KIE
NANOBANANA2_FALLBACK_API_KEY=      # Fallback для Nano Banana 2
NANO_BANANA_PRO_FALLBACK_API_KEY=  # Fallback для Nano Banana Pro
NANOBANANA2_FALLBACK_BASE_URL=     # Обычно https://api.apiyi.com
NANO_BANANA_PRO_FALLBACK_BASE_URL= # Обычно https://api.apiyi.com

# Gemini (legacy)
GEMINI_API_KEY=

# Kling (legacy)
KLING_API_KEY=
PIAPI_API_KEY=

# Другие провайдеры
FREEPIK_API_KEY=
NOVITA_API_KEY=
REPLICATE_API_TOKEN=
REPLICATE_WEBHOOK_SECRET=

# Prompt analysis
PHOTO_PROMPT_MODEL=gpt-5-5
PHOTO_PROMPT_MAX_AUDIO_BYTES=10485760
NEIRONYCH_VIDEO_FRAMES=24
```

### 10.3. Платёжные провайдеры

```bash
PAYMENT_PROVIDER=cryptobot  # или yookassa, lava, tbank, telegram_stars
CRYPTOBOT_API_TOKEN=
LAVA_API_KEY=
YOOKASSA_SHOP_ID=
YOOKASSA_SECRET_KEY=
TBANK_TERMINAL_KEY=
TBANK_SECRET_KEY=
TELEGRAM_STARS_ENABLED=1
```

---

## 11. ДИАГРАММА ВЗАИМОДЕЙСТВИЯ

```
Пользователь (Telegram)
       |
       v
  generation.py (handlers)
       |
       +---> img_service выбора
       |       |--- banana_pro → NanoBananaProService → kie.ai POST createTask (model=nano-banana-pro)
       |       |--- banana_2  → NanoBanana2Service  → kie.ai POST createTask (model=nano-banana-2)
       |       |--- flux_pro  → GPTImageService     → kie.ai POST createTask (model=gpt-image-2-*)
       |       |--- seedream  → SeedreamService     → kie.ai POST createTask (model=seedream/4.5-edit)
       |       |--- wan_27    → Wan27Service        → kie.ai POST createTask (model=wan/2-7-image-*)
       |       |--- legacy    → GeminiService        → api.nanobanana.com / native Gemini
       |
       +---> v_model выбора
               |--- v3_std/pro             → KlingService     → kie.ai POST createTask (model=kling-3.0/video)
               |--- v26_pro                → KlingService     → kie.ai POST createTask (model=kling/v2-5-turbo-*)
               |--- grok_imagine(v15)      → GrokService      → kie.ai POST createTask (model=grok-imagine-*)
               |--- seedance_2             → SeedanceService  → kie.ai POST createTask (model=bytedance/seedance-2)
               |--- veo3*                  → VeoService       → kie.ai POST /api/v1/veo/generate
               |--- gemini_omni*           → GeminiOmniService→ kie.ai POST createTask
               |--- avatar*                → KlingService     → kie.ai POST createTask (model=kling/ai-avatar-*)
               |--- motion_control*        → KlingService     → kie.ai POST createTask (model=kling-*-/motion-control)
               |--- glow                   → KlingService     → kie.ai POST createTask (motion control)
```

---

## 12. ЗАМЕЧАНИЯ

1. **GeminiService** (legacy) — использует `NANOBANANA_API_KEY` для запросов к `api.nanobanana.com/v1/chat/completions` или нативный Google Gemini SDK. **Заменяется** на Nano Banana Pro/2 через KIE.
2. **KieFileUploadService** — использует `KIE_AI_API_KEY || NANOBANANA_API_KEY` для аутентификации при загрузке файлов.
3. **NON_KLING_MODELS** — критический защитный механизм, предотвращающий отправку image-запросов в Kling видео-сервис.
4. **pricing_final.py** — содержит только image-модели. Видео-цены рассчитываются динамически через `preset_manager`.
5. **VeoService** и **GeminiOmniService** — единственные сервисы, которые **НЕ наследуют** `KlingService` и имеют собственные эндпоинты.
6. **Кэш KieFileUploadService** — 48 часов. При перезапуске бота кэш сбрасывается.

### Seedance 2.5 prompt length (2026-09-29)

Seedance 2.5 (`bytedance/seedance-2-5`) accepts up to **30,000 Unicode characters** in the prompt, matching the [KIE input schema](https://docs.kie.ai/market/bytedance/seedance-2-5). The adapter, Telegram validation and public/admin Mini App forms enforce this technical maximum; longer prompts are rejected rather than truncated. Mini App is the entry point for prompts exceeding Telegram's single-message size. This does not change generation pricing or account quotas.

### Seedance 2.5 video editing (2026-10-01)

Telegram's **По референсам → Редактировать видео** and the Mini App multimodal form expose an explicit admin editing option. Provide exactly one source video of **4–30 seconds**, plus optional image/audio references, and describe the edit in the prompt. Output duration and aspect ratio follow the source video. Fixed duration/ratio controls are locked while editing is selected; switching it off restores ordinary reference-generation controls.

The local `seedance25_video_editing` boolean is stored in generation `request_data` and preserved during repeat. It is never sent as a provider API field: the shared adapter sends the documented `duration=-1` and `aspect_ratio=adaptive`. The [KIE contract](https://docs.kie.ai/market/bytedance/seedance-2-5) has no explicit task-intent field; the provider still classifies the prompt. Having a video reference alone does not activate editing, so ordinary reference generation retains its chosen duration and ratio.

Editing retains the existing **admin-only Auto entitlement** and free admin launch. Non-admin editing requests are rejected before charging or creating a provider task. Paid editing requires a separate deterministic pricing design based on trusted source duration; no price, multiplier, refund or automatic paid retry rule changes here. Admin price display remains the existing five-second Auto estimate, not the actual source duration.

Local uploaded source duration is checked server-side; editing rejects sources below four seconds or above thirty. Ordinary video references keep the existing 2–30 second bounds. External URLs and `asset://` inputs have no locally probed metadata, so the provider validates their duration. Failed jobs are not automatically resubmitted; the editing-constraint error includes a localized hint to select the editing option.


### Durable result and Telegram delivery (2026-10-03)

Provider completion and Telegram delivery are separate states. The successful
result URL, generation `completed` state, completion timestamp and delivery
recovery marker are saved atomically before chat capability or delivery-lease
checks. Mini App can display the completed result even if Telegram is unavailable.
A generation-start notification failure changes the user chat capability, not the
terminal delivery state of an unfinished generation; `/start` can safely restore
capability while the provider is still running.

If durable storage fails, a successful provider callback receives a retryable
response rather than a success acknowledgement. Duplicate delivery remains guarded
by the existing lease and terminal delivery markers. Reconciliation of an explicitly
retryable saved result uses that result without asking the provider to generate it
again or treating a later provider-status failure as a refundable generation failure.
Legacy completed tasks without a retry marker and terminal unavailable deliveries
are not automatically replayed. No prices, provider selection, schema, credentials
or historic refund balances change.
