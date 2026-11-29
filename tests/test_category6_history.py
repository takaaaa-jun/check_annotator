import copy
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location('repair', Path(__file__).resolve().parents[1] / 'scripts/repair_category6_history.py')
repair = importlib.util.module_from_spec(spec)
spec.loader.exec_module(repair)


def sample():
    catalog = {'version': 'new', 'sourceCategories': [{'id': 17, 'name': 'hamburger', 'externalIds': [17]}],
               'targetCategories': [{'id': 260, 'name': 'サンドウィッチ', 'managedKey': '5:sandwich'},
                                    {'id': 270, 'name': 'ハンバーガー', 'managedKey': '6:hamburger', 'parentName': 'サンドウィッチ'}],
               'mappings': [{'sourceCategoryId': 17, 'targetCategoryId': 270}]}
    annotation = {'_id': 10, 'image_id': 1, 'category_id': 260, 'bbox': [1, 2, 3, 4], 'deleted': False,
                  'metadata': {'custom': 'keep', 'category_review': {'original_category_id': 17,
                    'original_category_name': 'hamburger', 'target_category_id': 260,
                    'changed_by': 'reviewer', 'changed_at': 'old'}}}
    return catalog, annotation


def test_repair_preserves_geometry_and_original_history_and_is_idempotent():
    catalog, annotation = sample()
    old = copy.deepcopy(annotation)
    plan = repair.correction_plan(catalog, [annotation], 'batch', 'now')
    updated = plan[0]['after']
    assert annotation == old
    assert updated['category_id'] == 270
    assert updated['bbox'] == annotation['bbox']
    assert updated['metadata']['custom'] == 'keep'
    assert updated['metadata']['category_review']['history'] == [old['metadata']['category_review']]
    assert updated['metadata']['category_review']['original_category_id'] == 17
    assert repair.correction_plan(catalog, [updated], 'batch') == []


def test_no_guessing_from_shared_parent_or_inconsistent_provenance():
    catalog, annotation = sample()
    for prior in [None, '[object Object]', {'original_category_id': 17},
                  dict(annotation['metadata']['category_review'], original_category_name='sandwiches'),
                  dict(annotation['metadata']['category_review'], original_external_category_ids=[19]),
                  dict(annotation['metadata']['category_review'], target_category_id=999)]:
        altered = copy.deepcopy(annotation)
        altered['metadata']['category_review'] = prior
        assert repair.correction_plan(catalog, [altered], 'batch') == []


def test_unreviewed_deleted_and_choice_categories_are_not_automatically_changed():
    catalog, annotation = sample()
    for updates in [{'deleted': True}, {'category_id': 17}, {'category_id': 270}]:
        assert repair.correction_plan(catalog, [dict(annotation, **updates)], 'batch') == []
    catalog['mappings'][0]['requiresChoice'] = True
    assert repair.correction_plan(catalog, [annotation], 'batch') == []


def test_refresh_retains_new_geometry_and_custom_metadata_but_refuses_new_category_decisions():
    import pytest
    catalog, previous = sample()
    current = copy.deepcopy(previous)
    current['bbox'] = [10, 20, 30, 40]
    current['metadata']['custom'] = 'new saved value'
    frozen, differences = repair.refresh_frozen_annotations([previous], [current])
    assert frozen == [current]
    assert {row['field'] for row in differences[0]['changes']} == {'bbox', 'metadata'}
    assert repair.correction_plan(catalog, frozen, 'batch')[0]['after']['bbox'] == current['bbox']
    for field, value in [('category_id', 270), ('image_id', 2), ('deleted', True)]:
        with pytest.raises(ValueError):
            repair.refresh_frozen_annotations([previous], [dict(current, **{field: value})])
    current['metadata']['category_review']['changed_by'] = 'a different review'
    with pytest.raises(ValueError, match='provenance'):
        repair.refresh_frozen_annotations([previous], [current])
