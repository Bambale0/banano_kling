"""Presentation-only captions for existing, authoritative trend photo slots."""
from copy import deepcopy
from typing import Any

MAX_PHOTO_CAPTION = 80


def normalize_captions(raw: Any, keys: set[str]) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict) or set(raw) - keys:
        raise ValueError('Укажите подписи только для заменяемых фото.')
    result = {}
    for key, value in raw.items():
        if not isinstance(value, str) or len(value.strip()) > MAX_PHOTO_CAPTION or any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError('Подпись фото должна содержать не более 80 символов в одной строке.')
        result[key] = value.strip()
    return result


def wan_targets(slots: list[dict]) -> list[dict]:
    return [
        {'key': slot['key'], 'label': slot.get('label', ''),
         'placeholder': ('Первый кадр' if slot.get('role') == 'first_frame' else 'Последний кадр' if slot.get('role') == 'last_frame' else f"Фото {slot['index'] + 1}")}
        for slot in slots
        if slot.get('binding') == 'upload' and slot.get('kind') == 'image'
        and isinstance(slot.get('key'), str) and type(slot.get('index')) is int
    ]


def apply_wan_captions(slots: list[dict], raw: Any) -> list[dict]:
    captions = normalize_captions(raw, {target['key'] for target in wan_targets(slots)})
    result = deepcopy(slots)
    for slot in result:
        if slot['key'] in captions:
            if captions[slot['key']]:
                slot['label'] = captions[slot['key']]
            else:
                slot.pop('label', None)
    return result


def typed_targets(settings: dict, *, allow_count_only: bool = False) -> list[dict]:
    slots = settings.get('reference_slots')
    if isinstance(slots, list) and slots:
        return [{'key': f"image:{slot['position']}", 'label': slot.get('label', ''),
                 'placeholder': f"Фото {slot['position']}"}
                for slot in slots if isinstance(slot, dict) and slot.get('media_type') == 'image'
                and type(slot.get('position')) is int and slot['position'] > 0
                and slot.get('role') in {None, 'user_upload'}]
    count = settings.get('reference_count')
    if allow_count_only and type(count) is int and 1 <= count <= 12:
        labels = settings.get('reference_labels')
        labels = labels if isinstance(labels, list) else []
        return [{'key': f'image:{position}', 'label': labels[position - 1] if position <= len(labels) else '',
                 'placeholder': f'Фото {position}'} for position in range(1, count + 1)]
    return []


def apply_typed_captions(settings: dict, raw: Any, *, allow_count_only: bool = False) -> dict:
    targets = typed_targets(settings, allow_count_only=allow_count_only)
    labels = normalize_captions(raw, {slot['key'] for slot in targets})
    updated = deepcopy(settings)
    if not labels:
        return updated
    slots = updated.get('reference_slots')
    if isinstance(slots, list) and slots:
        for slot in slots:
            key = f"image:{slot.get('position')}"
            if slot.get('media_type') == 'image' and slot.get('role') in {None, 'user_upload'} and key in labels:
                slot['label'] = labels[key] or f"Фото {slot['position']}"
        updated['reference_labels'] = [slot.get('label', '') for slot in slots]
    else:
        updated['reference_labels'] = [labels.get(target['key'], target['label']) or target['placeholder'] for target in targets]
    return updated


def apply_seedance_source_captions(settings: dict, recipe: Any, raw: Any) -> None:
    """The compiler can move identity photo to position 1; map original slots explicitly."""
    slots = {f'image:{slot.source_position}': f'image:{slot.position}' for slot in recipe.user_slots if slot.media_type == 'image'}
    labels = normalize_captions(raw, set(slots))
    if labels:
        settings.update(apply_typed_captions(settings, {slots[key]: label for key, label in labels.items()}))
