"""Curated photo alternatives for typed Seedance trend slots.

Only an exact catalog URL from the chosen slot may bypass visitor ownership.
The identity slot remains a visitor upload, and provider order is unchanged.
"""
from collections.abc import Mapping, Sequence
from typing import Any

from bot.repeat_personalization import _image_choices, normalize_repeat_fields
from bot.services.media_input_utils import missing_local_upload_sources


def attach_image_choices(settings: dict[str, Any], recipe: Any, raw_fields: Any) -> None:
    if raw_fields in (None, []):
        return
    if not isinstance(raw_fields, list):
        raise TypeError("Некорректные варианты фото")
    fields = normalize_repeat_fields(raw_fields, prompt=recipe.prompt)
    by_source = {
        slot.source_position: slot.position
        for slot in recipe.user_slots
        if slot.media_type == "image" and slot.position != 1
    }
    slots = {slot["position"]: slot for slot in settings["reference_slots"] if slot["media_type"] == "image"}
    for field in fields:
        source_position = field.get("image_slot_index")
        choices = field.get("image_choices")
        if not choices or source_position not in by_source:
            raise ValueError("Выберите заменяемое фото одежды, а не фото лица")
        if missing_local_upload_sources([option["image_url"] for option in choices]):
            raise ValueError("Изображение варианта недоступно. Загрузите его заново.")
        slot = slots[by_source[source_position]]
        slot.update(label=field["label"], image_choices=choices, allow_custom_image=field["allow_custom_image"])


def public_slot_choices(slot: Mapping[str, Any]) -> dict[str, Any]:
    if slot.get("media_type") != "image" or slot.get("position") == 1 or not slot.get("image_choices"):
        return {}
    options = _image_choices(slot)
    return {"image_choices": options, "allow_custom_image": slot.get("allow_custom_image") is True}


def catalog_choice_urls(settings: Mapping[str, Any], inputs: Sequence[Mapping[str, Any]]) -> set[str]:
    catalog: dict[tuple[str, int], tuple[set[str], bool]] = {}
    all_urls: set[str] = set()
    for slot in settings.get("reference_slots") or []:
        if not isinstance(slot, Mapping):
            raise ValueError("Некорректный слот референса")  # noqa: TRY004 - trend validation error contract
        options = public_slot_choices(slot)
        if options:
            urls = {option["image_url"] for option in options["image_choices"]}
            catalog[("image", slot["position"])] = (urls, options["allow_custom_image"])
            all_urls.update(urls)
    authorized: set[str] = set()
    for item in inputs:
        url = item["url"]
        allowed, custom = catalog.get((item["media_type"], item["position"]), (set(), True))
        if url in allowed:
            authorized.add(url)
        elif url in all_urls or not custom:
            raise ValueError("Выберите вариант изображения для указанного слота")
    return authorized
