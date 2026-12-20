"""Private resolution of the original author's recipe for repeat publications."""

import json
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

UNAVAILABLE = "Исходная публикация недоступна. Этот повтор сейчас нельзя запустить."
CONSENT_REQUIRED = "Автор не разрешил использовать оригиналы при повторах по цепочке."
FIXED_AUDIO_UNSUPPORTED = "Повтор недоступен: закреплённое аудио автора пока нельзя безопасно передать в обычной публикации."


class CanonicalRepeatError(ValueError):
    """Public-safe error for a canonical recipe that cannot be repeated."""


class CanonicalRepeatMissing(CanonicalRepeatError):
    """A stored ancestor no longer has a row; not a grant or scope failure."""


def downstream_fixed_reference_consent(raw: Any) -> bool:
    """Absent/legacy grants allow direct runs only."""
    try:
        grant = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return False
    return isinstance(grant, dict) and grant.get("allow_downstream") is True


def published(task: Mapping[str, Any]) -> bool:
    return bool(task.get("is_public_feed") or task.get("is_profile_visible"))


def repeat_ancestor_id(task: Mapping[str, Any]) -> int | None:
    ancestor = task.get("source_feed_gen_id")
    if ancestor is None and task.get("action_type") in {"repeat", "remix"}:
        ancestor = task.get("parent_generation_id")
    if ancestor is None:
        return None
    if isinstance(ancestor, bool) or not str(ancestor).isdigit() or int(ancestor) <= 0:
        raise CanonicalRepeatError(UNAVAILABLE)
    return int(ancestor)


async def resolve_canonical_repeat_recipe(
    entry: Mapping[str, Any],
    load_task: Callable[[int], Awaitable[Mapping[str, Any] | None]],
) -> Mapping[str, Any]:
    """Trusted persisted ancestry only; private URLs must stay in the caller's server context."""
    kind = entry.get("type")
    if kind not in {"image", "video"} or not published(entry):
        raise CanonicalRepeatError(UNAVAILABLE)
    current = entry
    seen = set()
    for _ in range(32):
        item_id = current.get("id")
        if type(item_id) is not int or item_id in seen or current.get("type") != kind or current.get("status") != "completed":
            raise CanonicalRepeatError(UNAVAILABLE)
        seen.add(item_id)
        ancestor_id = repeat_ancestor_id(current)
        if ancestor_id is None:
            if not published(current):
                raise CanonicalRepeatError(UNAVAILABLE)
            return current
        next_task = await load_task(ancestor_id)
        if next_task is None:
            raise CanonicalRepeatMissing(UNAVAILABLE)
        if next_task.get("id") != ancestor_id:
            raise CanonicalRepeatError(UNAVAILABLE)
        current = next_task
    raise CanonicalRepeatError(UNAVAILABLE)


def canonical_image_slots(root: Mapping[str, Any]) -> list[str]:
    """Read the recorded order; repeated slots remain distinct."""
    from bot.services.media_input_utils import is_reference_contact_sheet_url

    data = root.get("request_data") or {}
    if not isinstance(data, dict):
        raise CanonicalRepeatError(UNAVAILABLE)
    raw = data.get("source_reference_images")
    if not isinstance(raw, list):
        raw = data.get("reference_images", [])
    if not isinstance(raw, list):
        raise CanonicalRepeatError(UNAVAILABLE)
    return [value.strip() for value in raw if isinstance(value, str) and value.strip()
            and not is_reference_contact_sheet_url(value)]


def canonical_image_slot_modes(
    root: Mapping[str, Any],
    *,
    retained_grant: list[str],
    prior_inherited: bool,
) -> tuple[list[str], set[str]]:
    """Return the ordered canonical slots and the currently approved fixed originals."""
    from bot.services.media_input_utils import resolve_reference_source

    slots = canonical_image_slots(root)
    if (retained_grant or prior_inherited) and not downstream_fixed_reference_consent(
        root.get("feed_repeat_reference_selection")
    ):
        raise CanonicalRepeatError(CONSENT_REQUIRED)
    try:
        fixed = {resolve_reference_source(value, slots) for value in retained_grant}
    except ValueError as exc:
        raise CanonicalRepeatError(UNAVAILABLE) from exc
    if None in fixed or (prior_inherited and not fixed):
        raise CanonicalRepeatError(CONSENT_REQUIRED)
    return slots, {value for value in fixed if value is not None}


def assemble_canonical_image_slots(
    root: Mapping[str, Any], submitted: list[str], *, retained_grant: list[str], prior_inherited: bool,
) -> tuple[list[str], list[str]]:
    """Apply explicitly fixed originals; all other source positions need fresh inputs."""
    from bot.services.media_input_utils import reference_source_identity

    slots, fixed = canonical_image_slot_modes(root, retained_grant=retained_grant, prior_inherited=prior_inherited)
    # A URL supplied by the visitor is never allowed to recover a root original.
    originals = {reference_source_identity(value) for value in slots}
    uploads = [value for value in submitted if reference_source_identity(value) not in originals]
    required = sum(value not in fixed for value in slots)
    if len(uploads) != required:
        raise CanonicalRepeatError(f"Для повтора добавьте свои фото: {required}. Порядок задаёт исходная работа.")
    replacements = iter(uploads)
    return (
        [value if value in fixed else next(replacements) for value in slots],
        [value for value in slots if value in fixed],
    )


def _reject_unsupported_fixed_audio(task: Mapping[str, Any]) -> None:
    from bot.video_repeat_reference_contract import (
        AUDIO_KEYS,
        AUDIO_LIST_KEYS,
        source_request,
    )

    data = source_request(dict(task))
    raw = task.get("feed_repeat_reference_selection")
    try:
        grant = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        grant = None
    explicit = isinstance(grant, dict) and any(grant.get(key) for key in ("audio", "audios"))
    inherited = any(data.get(key) for key in ("private_repeat_reference_audios", "_private_repeat_reference_audios"))
    curated = (
        (task.get("action_type") == "trend" or data.get("trend_id"))
        and any(data.get(key) for key in AUDIO_KEYS + AUDIO_LIST_KEYS)
    )
    if explicit or inherited or curated:
        raise CanonicalRepeatError(FIXED_AUDIO_UNSUPPORTED)


async def resolve_video_chain_source(
    entry: Mapping[str, Any],
    load_task: Callable[[int], Awaitable[Mapping[str, Any] | None]],
) -> dict[str, Any]:
    """Enforce root-authored video usage consent before the existing typed slot compiler."""
    from bot.video_repeat_reference_contract import (
        VideoRepeatContractError,
        effective_video_repeat_grant,
        source_request,
    )

    _reject_unsupported_fixed_audio(entry)
    if repeat_ancestor_id(entry) is None:
        return dict(entry)
    root = await resolve_canonical_repeat_recipe(entry, load_task)
    _reject_unsupported_fixed_audio(root)
    try:
        grant = effective_video_repeat_grant(dict(root))
    except VideoRepeatContractError as exc:
        raise CanonicalRepeatError(UNAVAILABLE) from exc
    fixed = bool(grant and (grant.get("images") or grant.get("videos")))
    prior = source_request(dict(entry))
    prior_fixed = isinstance(prior, dict) and any(
        prior.get(name) for name in (
            "private_repeat_reference_images", "private_repeat_reference_videos",
            "private_repeat_reference_audios", "canonical_fixed_video_slots",
        )
    )
    if (fixed or prior_fixed) and not downstream_fixed_reference_consent(
        root.get("feed_repeat_reference_selection")
    ):
        raise CanonicalRepeatError(CONSENT_REQUIRED)
    if prior_fixed and not fixed:
        raise CanonicalRepeatError(CONSENT_REQUIRED)
    return dict(root)
