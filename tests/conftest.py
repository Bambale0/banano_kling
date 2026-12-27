import os

# This must be set while pytest loads conftest, before test modules import
# bot.config. Unit and integration tests must never read production .env files.
os.environ["BANANO_SKIP_PROJECT_ENV"] = "1"
# Importing bot.main configures logging during test collection. Force this even
# when a production-like shell exported another value, before any bot imports.
os.environ["BANANO_DISABLE_FILE_LOGGING"] = "1"
_PARTNER_POSTGRES_TEST = str(os.getenv("PARTNER_POSTGRES_TEST", "")).strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}

# A developer may run pytest from a production-like shell where values from
# `.env` are already exported. Skipping dotenv loading alone is insufficient in
# that case, so remove every application setting present in the production env
# contract before bot modules are imported. The dedicated partner PostgreSQL
# job is the only exception: it must preserve its explicit ephemeral CI DSN.
for _name in (
    "REPEAT_PERSONALIZATION_PUBLIC_ENABLED", "ALLOW_NSFW", "BANANO_LOG_RETENTION_DAYS", "CRYPTOBOT_API_TOKEN", "DATABASE_URL", "DEBUG",
    "DOWNLOAD_EXTERNAL_IMAGES", "FREEKASSA_API_KEY", "FREEKASSA_CURRENCY",
    "FREEKASSA_MERCHANT_ID", "FREEKASSA_SECRET_WORD", "FREEKASSA_SECRET_WORD_2",
    "FREEKASSA_VERIFY_IP", "FREEKASSA_WEBHOOK_PATH", "INTERNAL_API_ALLOWED_NETWORKS",
    "INTERNAL_API_MAX_CLOCK_SKEW_SECONDS", "INTERNAL_API_SECRET",
    "INTERNAL_API_SERVICE_VERSION", "KIE_AI_API_KEY", "KIE_AI_WEBHOOK_SECRET",
    "LAVA_API_BASE_URL", "LAVA_API_KEY", "LAVA_DEFAULT_EMAIL",
    "LAVA_OFFER_ID_BUSINESS", "LAVA_OFFER_ID_MINI", "LAVA_OFFER_ID_OPTIMAL",
    "LAVA_OFFER_ID_PRO", "LAVA_OFFER_ID_START", "LAVA_OFFER_ID_STUDIO",
    "AI_ASSISTANT_AUDIO_MODEL", "AI_ASSISTANT_AUDIO_TIMEOUT_SECONDS", "AI_ASSISTANT_AUDIO_MAX_ATTEMPTS",
    "TELEGRAM_TRANSIENT_MAX_ATTEMPTS", "TELEGRAM_RETRY_AFTER_MAX_SECONDS", "REDIS_RECOVERY_INTERVAL_SECONDS", "REDIS_OPERATION_TIMEOUT_SECONDS",
    "LAVA_WEBHOOK_ALLOWED_IPS", "LAVA_WEBHOOK_BASIC_CREDENTIALS", "LAVA_WEBHOOK_BASIC_USERNAME", "LAVA_WEBHOOK_BASIC_PASSWORD",
    "LAVA_WEBHOOK_PATH", "LAVA_WEBHOOK_SECRET", "MINI_APP_URL",
    "NEIRONYCH_API_KEY", "NEIRONYCH_API_BASE_URL", "NEIRONYCH_HAPPYWAN_MODEL_ID",
    "NEIRONYCH_MEDIA_MODEL", "NEIRONYCH_MEDIA_FALLBACK_MODEL", "NEIRONYCH_TEXT_MODEL",
    "HAPPYWAN_NEIRONYCH_ENABLED", "NEIRONYCH_HAPPYWAN_SUBMIT_ATTEMPTS",
    "NEIRONYCH_HAPPYWAN_HTTP_TIMEOUT_SECONDS", "NEIRONYCH_HAPPYWAN_DOWNLOAD_TIMEOUT_SECONDS",
    "NANOBANANA2_FALLBACK_API_KEY", "NANOBANANA2_FALLBACK_BASE_URL",
    "NANO_BANANA_PRO_FALLBACK_API_KEY", "NANO_BANANA_PRO_FALLBACK_BASE_URL",
    "PARTNER_MIN_WITHDRAWAL_RUB", "PARTNER_LEVEL1_PERCENT", "PARTNER_LEVEL2_PERCENT",
    "PARTNER_LEVEL1_OVERRIDES_JSON", "PARTNER_REPEAT_REWARD_RUB", "PAYMENT_PROVIDER", "REDIS_PREFIX", "REDIS_URL",
    "REFERRAL_ANTIFRAUD_BLOCK_CODES", "REFERRAL_ANTIFRAUD_BLOCK_REFERRER_IDS",
    "REFERRAL_ANTIFRAUD_BURST_MAX", "REFERRAL_ANTIFRAUD_BURST_WINDOW_SECONDS",
    "REFERRAL_ANTIFRAUD_MAX_PER_DAY", "REFERRAL_ANTIFRAUD_MAX_PER_HOUR",
    "STATIC_BASE_URL", "TELEGRAM_STARS_FLAT_FEE", "TELEGRAM_STARS_PER_RUB",
    "MEDIA_STORAGE_BACKEND", "MEDIA_S3_ENDPOINT", "MEDIA_S3_REGION",
    "MEDIA_S3_BUCKET", "MEDIA_S3_ACCESS_KEY_ID", "MEDIA_S3_SECRET_ACCESS_KEY",
    "MEDIA_S3_KEY_PREFIX", "MEDIA_S3_PUBLIC_BASE_URL",
    "MEDIA_S3_FORCE_PATH_STYLE", "MEDIA_S3_KEEP_LOCAL_CACHE",
    "MEDIA_S3_CACHE_TTL_SECONDS", "MEDIA_S3_CACHE_CLEANUP_INTERVAL_SECONDS",
    "MEDIA_S3_CONNECT_TIMEOUT_SECONDS", "MEDIA_S3_READ_TIMEOUT_SECONDS",
    "MEDIA_S3_MAX_ATTEMPTS",
    "MEDIA_S3_PRESIGN_TTL_SECONDS",
    "WEBHOOK_HOST", "WEBHOOK_PATH", "WEBHOOK_PORT", "YOOKASSA_RETURN_URL",
    "YOOKASSA_SECRET_KEY", "YOOKASSA_SHOP_ID", "YOOKASSA_WEBHOOK_URL",
):
    if _PARTNER_POSTGRES_TEST and _name == "DATABASE_URL":
        continue
    os.environ.pop(_name, None)

os.environ["BOT_TOKEN"] = "test:fake-bot-token"
os.environ["ADMIN_IDS"] = "999999999"

# Paid live tests are a separate, explicitly enabled suite. Excluding the
# directory during normal collection also prevents module-level provider setup
# from affecting the isolated unit-test process.
collect_ignore_glob = (
    []
    if str(os.getenv("BANANO_LIVE_SMOKE", "")).strip().lower() in {"1", "true", "yes", "on"}
    else ["live/test_*.py"]
)

import pytest


@pytest.fixture(autouse=True)
def configured_kling4_tariff_for_kling_suites(request, monkeypatch):
    """Give successful Kling 4 suites an explicit synthetic retail tariff."""
    if not request.node.path.name.startswith("test_kling4"):
        return

    from copy import deepcopy

    from bot.services.preset_manager import preset_manager

    price_config = deepcopy(preset_manager.get_price_config())
    price_config.setdefault("costs_reference", {}).setdefault("video_models", {})[
        "kling_4"
    ] = {
        "billing_rates": {
            category: {"720p": 1.0, "1080p": 2.0}
            for category in ("reference", "keyframe", "video")
        }
    }
    monkeypatch.setattr(preset_manager, "get_price_config", lambda: price_config)


@pytest.fixture(autouse=True)
def mock_external_feed_downloads(monkeypatch):
    """Keep feed database tests deterministic and free of network side effects."""
    from bot.services import feed_persist

    async def fake_download(_url: str, max_size_bytes: int = 50 * 1024 * 1024):
        del max_size_bytes
        return "https://test.example.com/uploads/feed/test-result.png"

    monkeypatch.setattr(feed_persist, "download_to_local", fake_download)


@pytest.fixture
def temp_db_path(tmp_path):
    """Temporary database path"""
    return tmp_path / "test.db"


@pytest.fixture(autouse=True)
async def isolated_database(tmp_path, monkeypatch):
    """Use SQLite by default; dedicated partner CI may opt into ephemeral PostgreSQL."""
    if _PARTNER_POSTGRES_TEST:
        from bot import db as db_backend

        assert db_backend.is_postgres()
        # Production PostgreSQL already has the legacy base schema. The focused
        # partner test bootstraps that minimal schema directly before exercising
        # the normal postgres_aiosqlite runtime adapter.
        yield
        return

    db_path = tmp_path / "test.db"
    sqlite_url = f"sqlite:///{db_path}"
    monkeypatch.setenv("DATABASE_URL", sqlite_url)
    monkeypatch.setenv("DATABASE_PATH", str(db_path))

    from bot import database
    from bot import db as db_backend

    monkeypatch.setattr(db_backend, "DATABASE_URL", sqlite_url)
    monkeypatch.setattr(db_backend, "DATABASE_PATH", str(db_path))
    monkeypatch.setattr(database, "DATABASE_PATH", str(db_path))
    await database.init_db()
    yield


@pytest.fixture
def mock_env(monkeypatch):
    """Mock common environment variables"""
    monkeypatch.setenv("BOT_TOKEN", "test_bot_token")
    monkeypatch.setenv("ADMIN_IDS", "123456,789012")
    monkeypatch.setenv("WEBHOOK_HOST", "https://test.example.com")
    monkeypatch.setenv("WEBHOOK_PATH", "/webhook")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///:memory:")
    monkeypatch.setenv("PAYMENT_PROVIDER", "yookassa")
