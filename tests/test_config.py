"""Unit tests for bot/config.py"""

from pathlib import Path

from bot import env
from bot.config import Config


def test_project_env_loading_can_be_disabled(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv(env.SKIP_PROJECT_ENV_VAR, "1")

    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("production env loader must not run during tests")

    monkeypatch.setattr(env, "load_dotenv", fail_if_called)
    monkeypatch.setattr(env, "dotenv_values", fail_if_called)

    env.load_project_env(tmp_path)


def test_explicit_miniapp_url_survives_env_loading(monkeypatch, tmp_path):
    monkeypatch.setenv(env.SKIP_PROJECT_ENV_VAR, "1")
    monkeypatch.setenv("MINI_APP_URL", "https://configured.example/mini-app/")
    env.load_project_env(tmp_path)
    assert env.os.environ["MINI_APP_URL"] == "https://configured.example/mini-app/"


def test_unconfigured_miniapp_uses_new_public_domain(monkeypatch, tmp_path):
    monkeypatch.setenv(env.SKIP_PROJECT_ENV_VAR, "1")
    monkeypatch.delenv("MINI_APP_URL", raising=False)
    env.load_project_env(tmp_path)
    assert env.os.environ["MINI_APP_URL"] == "https://neuromixbot.com/mini-app/"


def test_miniapp_url_from_env_file_is_respected(monkeypatch, tmp_path):
    monkeypatch.delenv(env.SKIP_PROJECT_ENV_VAR, raising=False)
    monkeypatch.delenv("MINI_APP_URL", raising=False)
    (tmp_path / ".env").write_text("MINI_APP_URL=https://configured.example/mini-app/\n")
    env.load_project_env(tmp_path)
    assert env.os.environ["MINI_APP_URL"] == "https://configured.example/mini-app/"


class TestConfig:
    def test_media_storage_defaults_to_local(self):
        cfg = Config()
        assert cfg.MEDIA_STORAGE_BACKEND == "local"
        assert cfg.MEDIA_S3_KEEP_LOCAL_CACHE is False

    def test_s3_secret_is_not_exposed_in_repr(self):
        cfg = Config()
        cfg.MEDIA_S3_SECRET_ACCESS_KEY = "never-print-this"
        assert "never-print-this" not in repr(cfg)

    def test_admin_ids(self):
        cfg = Config()
        cfg.ADMIN_IDS_STR = "123,456"
        assert cfg.admin_ids == [123, 456]

    def test_admin_ids_invalid(self):
        cfg = Config()
        cfg.ADMIN_IDS_STR = "invalid"
        assert cfg.admin_ids == []

    def test_admin_ids_empty(self):
        cfg = Config()
        cfg.ADMIN_IDS_STR = ""
        assert cfg.admin_ids == []

    def test_is_admin_true(self):
        cfg = Config()
        cfg.ADMIN_IDS_STR = "123456"
        assert cfg.is_admin(123456) is True

    def test_is_admin_false(self):
        cfg = Config()
        cfg.ADMIN_IDS_STR = "123456"
        assert cfg.is_admin(789012) is False

    def test_webhook_url(self):
        cfg = Config()
        cfg.WEBHOOK_HOST = "https://test.com"
        cfg.WEBHOOK_PATH = "/webhook"
        assert cfg.webhook_url == "https://test.com/webhook"

    def test_webhook_url_trailing_slash(self):
        cfg = Config()
        cfg.WEBHOOK_HOST = "https://test.com/"
        cfg.WEBHOOK_PATH = "/webhook"
        assert cfg.webhook_url == "https://test.com/webhook"

    def test_webhook_path_no_leading_slash(self):
        cfg = Config()
        cfg.WEBHOOK_HOST = "https://test.com"
        cfg.WEBHOOK_PATH = "webhook"
        assert cfg.webhook_url == "https://test.com/webhook"

    def test_webhook_bind_host_default_is_localhost(self):
        cfg = Config()
        assert cfg.WEBHOOK_BIND_HOST == "127.0.0.1"

    def test_payment_provider_robokassa(self):
        cfg = Config()
        cfg.PAYMENT_PROVIDER = "robokassa"
        assert cfg.payment_provider == "robokassa"

    def test_payment_provider_freekassa(self):
        cfg = Config()
        cfg.PAYMENT_PROVIDER = "freekassa"
        assert cfg.payment_provider == "freekassa"

    def test_payment_provider_fallback(self):
        cfg = Config()
        cfg.PAYMENT_PROVIDER = "invalid"
        cfg.LAVA_API_KEY = ""
        assert cfg.payment_provider == "cryptobot"

    def test_payment_provider_fallback_prefers_lava(self):
        cfg = Config()
        cfg.PAYMENT_PROVIDER = "invalid"
        cfg.LAVA_API_KEY = "lava-key"
        assert cfg.payment_provider == "lava"

    def test_has_robokassa_true(self):
        cfg = Config()
        cfg.ROBOKASSA_MERCHANT_LOGIN = "shop"
        cfg.ROBOKASSA_PASSWORD1 = "pass1"
        cfg.ROBOKASSA_PASSWORD2 = "pass2"
        assert cfg.has_robokassa is True

    def test_has_robokassa_false(self):
        cfg = Config()
        cfg.ROBOKASSA_MERCHANT_LOGIN = "shop"
        cfg.ROBOKASSA_PASSWORD1 = "pass1"
        cfg.ROBOKASSA_PASSWORD2 = ""
        assert cfg.has_robokassa is False

    def test_robokassa_notification_url(self):
        cfg = Config()
        cfg.WEBHOOK_HOST = "https://payments.example"
        cfg.ROBOKASSA_WEBHOOK_PATH = "robokassa/result"
        assert cfg.robokassa_notification_url == "https://payments.example/robokassa/result"

    def test_has_freekassa_true(self):
        cfg = Config()
        cfg.FREEKASSA_MERCHANT_ID = "shop123"
        cfg.FREEKASSA_SECRET_WORD = "secret1"
        cfg.FREEKASSA_SECRET_WORD_2 = "secret2"
        assert cfg.has_freekassa is True

    def test_has_freekassa_false(self):
        cfg = Config()
        cfg.FREEKASSA_MERCHANT_ID = "shop123"
        cfg.FREEKASSA_SECRET_WORD = "secret1"
        cfg.FREEKASSA_SECRET_WORD_2 = ""
        assert cfg.has_freekassa is False

    def test_freekassa_notification_url(self):
        cfg = Config()
        cfg.WEBHOOK_HOST = "https://payments.example"
        cfg.FREEKASSA_WEBHOOK_PATH = "freekassa/webhook"
        assert (
            cfg.freekassa_notification_url
            == "https://payments.example/freekassa/webhook"
        )

    def test_legacy_yookassa_alias_points_to_freekassa(self):
        cfg = Config()
        cfg.WEBHOOK_HOST = "https://payments.example"
        cfg.FREEKASSA_WEBHOOK_PATH = "/freekassa/webhook"
        cfg.FREEKASSA_RETURN_URL = "https://payments.example/mini-app/"
        assert cfg.yookassa_notification_url == cfg.freekassa_notification_url
        assert cfg.YOOKASSA_RETURN_URL == cfg.FREEKASSA_RETURN_URL

    def test_static_base_url_default(self):
        cfg = Config()
        cfg.STATIC_BASE_URL = ""
        cfg.WEBHOOK_HOST = ""
        assert cfg.static_base_url == "https://dev.chillcreative.ru"

    def test_static_base_url_webhook(self):
        cfg = Config()
        cfg.STATIC_BASE_URL = ""
        cfg.WEBHOOK_HOST = "https://custom.com"
        assert cfg.static_base_url == "https://custom.com"

    def test_static_base_url_prefers_explicit_media_origin(self):
        cfg = Config()
        cfg.STATIC_BASE_URL = "https://tanyapp.xn--e1aikcel5c5a.online/"
        cfg.WEBHOOK_HOST = "https://tanyapi.chillcreative.ru"
        assert cfg.static_base_url == "https://tanyapp.xn--e1aikcel5c5a.online"

    def test_media_input_utils_accepts_canonical_and_legacy_origins(self, monkeypatch):
        from bot.config import config
        from bot.services import media_input_utils

        monkeypatch.setattr(config, "STATIC_BASE_URL", "https://tanyapp.xn--e1aikcel5c5a.online")
        assert media_input_utils.is_local_upload_source(
            "https://tanyapp.xn--e1aikcel5c5a.online/uploads/refs/image/123/example.png"
        )
        assert media_input_utils.is_local_upload_source(
            "https://tanyapi.chillcreative.ru/uploads/refs/image/123/example.png"
        )

    def test_local_upload_urls_are_canonicalized_to_media_origin(self, monkeypatch):
        from bot.config import config
        from bot.services import media_input_utils

        monkeypatch.setattr(config, "STATIC_BASE_URL", "https://tanyapp.xn--e1aikcel5c5a.online")
        legacy = (
            "https://tanyapi.chillcreative.ru/uploads/refs/video/123/example.mp4"
            "?download=1#frame"
        )
        assert media_input_utils.canonicalize_local_upload_url(legacy) == (
            "https://tanyapp.xn--e1aikcel5c5a.online/uploads/refs/video/123/example.mp4"
            "?download=1#frame"
        )
        assert media_input_utils.canonicalize_local_upload_url(
            "https://external.example/uploads/example.mp4"
        ) == "https://external.example/uploads/example.mp4"

    def test_alternate_frontend_uploads_use_configured_media_origin(self, monkeypatch):
        from bot.config import config
        from bot.services.media_input_utils import canonicalize_local_upload_url

        monkeypatch.setattr(config, "STATIC_BASE_URL", "https://media.example.test")
        for host in (
            "cdn.chillcreative.ru",
            "tanyapp.chillcreative.ru",
            "tanyapp.xn--e1aikcel5c5a.online",
        ):
            assert canonicalize_local_upload_url(
                f"https://{host}/uploads/refs/example.png?download=1#frame"
            ) == "https://media.example.test/uploads/refs/example.png?download=1#frame"
        for value in (
            "https://cdn.chillcreative.ru.evil.example/uploads/example.png",
            "https://external.example/uploads/example.png",
            "https://cdn.chillcreative.ru/not-uploads/example.png",
        ):
            assert canonicalize_local_upload_url(value) == value

    def test_legacy_media_origin_uses_canonical_url_and_local_storage(self, monkeypatch, tmp_path):
        from pathlib import Path

        from bot.config import config
        from bot.services import media_input_utils

        monkeypatch.setattr(config, "STATIC_BASE_URL", "https://tanyapp.xn--e1aikcel5c5a.online")
        monkeypatch.chdir(tmp_path)
        local = tmp_path / "static/uploads/refs/legacy.png"
        local.parent.mkdir(parents=True)
        local.write_bytes(b"synthetic-image-fixture")
        legacy = "https://media.chillcreative.ru/uploads/refs/legacy.png?download=1#frame"
        assert media_input_utils.canonicalize_local_upload_url(legacy) == (
            "https://tanyapp.xn--e1aikcel5c5a.online/uploads/refs/legacy.png?download=1#frame"
        )
        assert media_input_utils.is_local_upload_source(legacy)
        assert Path(media_input_utils.resolve_local_upload_path(legacy)).resolve() == local
        external = "https://media.chillcreative.ru.evil.example/uploads/refs/legacy.png"
        assert media_input_utils.canonicalize_local_upload_url(external) == external
        assert not media_input_utils.is_local_upload_source(external)

    def test_regular_banana_models_are_forced_to_kie(self):
        from bot.config import config
        from bot.services import nano_banana_2_service, nano_banana_pro_service

        assert config.NANOBANANA2_FALLBACK_API_KEY == ""
        assert config.NANOBANANA2_FALLBACK_BASE_URL == ""
        assert config.NANO_BANANA_PRO_FALLBACK_API_KEY == ""
        assert config.NANO_BANANA_PRO_FALLBACK_BASE_URL == ""

        assert nano_banana_2_service.primary_provider.base_url == "https://api.kie.ai"
        assert nano_banana_2_service.fallback_provider is None
        assert nano_banana_pro_service.primary_provider.base_url == "https://api.kie.ai"
        assert nano_banana_pro_service.fallback_provider is None


def test_notification_campaign_runtime_config_defaults_overrides_and_invalid_values(monkeypatch):
    names = (
        "NOTIFICATION_INTERACTIVE_BACKLOG_LIMIT",
        "NOTIFICATION_CAMPAIGN_REFRESH_SECONDS",
        "NOTIFICATION_CAMPAIGN_BREATHER_SECONDS",
    )
    for name in names:
        monkeypatch.delenv(name, raising=False)
    cfg = Config()
    assert (cfg.NOTIFICATION_INTERACTIVE_BACKLOG_LIMIT,
            cfg.NOTIFICATION_CAMPAIGN_REFRESH_SECONDS,
            cfg.NOTIFICATION_CAMPAIGN_BREATHER_SECONDS) == (4, 30.0, 0.25)
    for name, value in zip(names, ("2", "45", "0.5")):
        monkeypatch.setenv(name, value)
    cfg = Config()
    assert (cfg.NOTIFICATION_INTERACTIVE_BACKLOG_LIMIT,
            cfg.NOTIFICATION_CAMPAIGN_REFRESH_SECONDS,
            cfg.NOTIFICATION_CAMPAIGN_BREATHER_SECONDS) == (2, 45.0, 0.5)
    for name, value in zip(names, ("0", "nan", "-1")):
        monkeypatch.setenv(name, value)
    cfg = Config()
    assert (cfg.NOTIFICATION_INTERACTIVE_BACKLOG_LIMIT,
            cfg.NOTIFICATION_CAMPAIGN_REFRESH_SECONDS,
            cfg.NOTIFICATION_CAMPAIGN_BREATHER_SECONDS) == (4, 30.0, 0.25)
