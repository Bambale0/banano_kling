from types import SimpleNamespace

import pytest

from bot.trend_photo_slot_captions import (
    apply_seedance_source_captions,
    apply_typed_captions,
    apply_wan_captions,
)


def test_seedance_source_order_is_not_user_upload_order():
    recipe = SimpleNamespace(user_slots=[SimpleNamespace(media_type='image', source_position=3, position=1),
                                         SimpleNamespace(media_type='image', source_position=1, position=2)])
    settings = {'reference_count': 2, 'reference_labels': ['Лицо', 'Фото'],
                'reference_slots': [{'media_type': 'image', 'position': 1, 'label': 'Лицо'},
                                    {'media_type': 'image', 'position': 2, 'label': 'Фото'}]}
    apply_seedance_source_captions(settings, recipe, {'image:3': 'Ваше лицо', 'image:1': 'Ваше лицо с макияжем'})
    assert settings['reference_labels'] == ['Ваше лицо', 'Ваше лицо с макияжем']
    with pytest.raises(ValueError):
        apply_seedance_source_captions(settings, recipe, {'image:2': 'Fixed'})


def test_count_only_photo_trend_keeps_all_positions():
    settings = {'kind': 'image', 'reference_count': 3, 'reference_labels': ['Первое', 'Второе', 'Третье']}
    edited = apply_typed_captions(settings, {'image:3': 'Лицо'}, allow_count_only=True)
    assert edited['reference_labels'] == ['Первое', 'Второе', 'Лицо']
    assert settings['reference_labels'][-1] == 'Третье'


@pytest.mark.parametrize('raw', [{'image:0': 'x' * 81}, {'image:0': 'a\nb'}, {'image:0': 3}, {'image:1': 'Hidden'}, {'video:0': 'No'}])
def test_invalid_wan_labels_never_change_bindings(raw):
    slots = [{'key': 'image:0', 'kind': 'image', 'index': 0, 'binding': 'upload'},
             {'key': 'image:1', 'kind': 'image', 'index': 1, 'binding': 'fixed'}]
    with pytest.raises(ValueError):
        apply_wan_captions(slots, raw)
