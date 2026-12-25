"""Model-neutral upload admission and model-specific quote regression."""
import wave
from io import BytesIO
from types import SimpleNamespace

import pytest

from bot import database, wan3_prime_api
from bot.services.happywan_billing import measured_seconds
from bot.services.wan3_prime_lifecycle import Wan3PrimeActor
from bot.services.wan3_prime_media import (
    MediaInfo,
    Wan3PrimeValidationError,
    _check_duration,
)
from bot.services.wan3_prime_storage import wan3_prime_probe, wan3_prime_storage


def silent_wav(seconds):
    output = BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        stream.writeframes(b"\0\0" * (8000 * seconds))
    return output.getvalue()


@pytest.mark.asyncio
@pytest.mark.parametrize("seconds", [20, 45])
async def test_shared_chunk_upload_accepts_happywan_audio(seconds):
    user = await database.get_or_create_user(919192)
    actor = Wan3PrimeActor(user.id, user.telegram_id)
    raw = silent_wav(seconds)
    upload = await wan3_prime_storage.init_upload(
        actor, kind="audio", filename="fixture.wav", size=len(raw), content_type="audio/wav")
    await wan3_prime_storage.save_chunk(actor, upload_id=upload["upload_id"], index=0, total=1, chunk=raw)
    result = await wan3_prime_storage.complete_upload(actor, upload_id=upload["upload_id"])
    assert result["ok"] and result["kind"] == "audio"
    assert result["size"] == len(raw)

    from bot.services.happywan_preview import validate_preview_recipe

    config = {"costs_reference": {"video_models": {"happywan": {
        "billing_rates": {quality: {"output": "1.5"} for quality in ("480P", "720P", "1080P")},
        "public_enabled": True,
    }}}}
    probe = wan3_prime_probe.for_actor(actor)
    recipe = await validate_preview_recipe(
        {"model": "happywan", "scenario": "reference", "prompt": "Synthetic fixture",
         "reference_audio_urls": [result["url"]]}, probe=probe, price_config=config)
    assert recipe.input_audio_seconds == seconds
    assert recipe.prepared_input["reference_audio_urls"] == [result["url"]]


@pytest.mark.asyncio
async def test_telegram_accepts_20_second_audio():
    user = await database.get_or_create_user(919193)
    raw = silent_wav(20)

    async def download(_file_id, *, destination, **_kwargs):
        destination.write(raw)

    result = await wan3_prime_api.store_telegram_wan3_prime_media(
        telegram_id=user.telegram_id, bot=SimpleNamespace(download=download),
        file_id="fixture", filename="fixture.wav", kind="audio", declared_size=len(raw))
    assert result["ok"] and result["size"] == len(raw)


def test_quote_retains_model_specific_duration_limits():
    info = MediaInfo(kind="audio", duration_seconds=20)
    with pytest.raises(Wan3PrimeValidationError, match="1-15"):
        _check_duration(info, kind="audio")
    assert measured_seconds([20, 25]) == 45
    with pytest.raises(ValueError):
        measured_seconds([20, 26])
    with pytest.raises(ValueError):
        measured_seconds([1])


def test_voice_conversion_accepts_20_second_audio(tmp_path):
    from bot.services.wan3_prime_files import convert_voice_to_mp3
    source = tmp_path / "source.wav"
    destination = tmp_path / "converted.mp3"
    source.write_bytes(silent_wav(20))
    convert_voice_to_mp3(source, destination)
    assert destination.stat().st_size > 0


@pytest.mark.asyncio
async def test_shared_audio_still_rejects_more_than_45_seconds(tmp_path):
    user = await database.get_or_create_user(919194)
    actor = Wan3PrimeActor(user.id, user.telegram_id)
    path = tmp_path / "too-long.wav"
    path.write_bytes(silent_wav(46))
    with pytest.raises(Wan3PrimeValidationError, match="duration"):
        await wan3_prime_storage.save_owned_file(actor, kind="audio", filename=path.name, path=path)
