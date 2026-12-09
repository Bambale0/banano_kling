"""Single-attempt KIE HappyWan submission of frozen server-validated input."""
from __future__ import annotations

from copy import deepcopy

from bot.services.happywan_contract import MODELS


async def submit_happywan(model, prepared_input, *, callback_url=None, persist_input=None):
    if model not in MODELS:
        raise ValueError("Unknown HappyWan provider model")

    from bot.services.kie_market_service import KIE_MARKET_API_BASE, kie_market_service
    from bot.services.media_input_utils import is_local_upload_source

    if not kie_market_service.api_key:
        return {"success": False, "error": "api_error", "message": "Provider is not configured"}
    wire = deepcopy(prepared_input)
    from bot.services.happywan_repeat_choices import (
        all_choices_still_published,
        choice_identity,
        published_path,
    )

    staged = {}
    catalog_choices = set()

    async def stage_image(source):
        identity = choice_identity(source)
        if identity:
            catalog_choices.add(identity)
        if not identity and not is_local_upload_source(source):
            return source
        if source not in staged:
            from bot.services.kie_file_upload_service import kie_file_upload_service

            if identity:
                private_path = await published_path(*identity)
                if not private_path:
                    raise ValueError("Selected photo option is no longer published")
                uploaded = await kie_file_upload_service.upload_private_or_local_image_path(str(private_path))
            else:
                uploaded = await kie_file_upload_service.upload_local_image_source(
                    source, prefer_stable_public_url=False, fallback_to_source=False,
                )
            if not isinstance(uploaded, str) or not uploaded.startswith("https://") or uploaded == source:
                raise ValueError("Reference staging failed before submission")
            staged[source] = uploaded
        return staged[source]

    try:
        for field in ("first_frame_url", "last_frame_url"):
            if wire.get(field):
                wire[field] = await stage_image(wire[field])
        if wire.get("reference_image_urls"):
            wire["reference_image_urls"] = [await stage_image(url) for url in wire["reference_image_urls"]]
    except ValueError:
        return {"success": False, "error": "api_error", "message": "Reference staging failed"}
    if persist_input is not None:
        await persist_input(wire)
    payload = {"model": model, "input": wire}
    if callback_url:
        payload["callBackUrl"] = callback_url
    # Staging and persistence can await remote work. Reconfirm after both;
    # withdrawn choices cannot reach the single paid provider request.
    if not await all_choices_still_published(catalog_choices):
        return {"success": False, "error": "api_error", "message": "Reference permission was withdrawn"}
    # The durable lifecycle owns ambiguous outcomes. Never retry this POST.
    return await kie_market_service._post_json(f"{KIE_MARKET_API_BASE}/api/v1/jobs/createTask", payload)
