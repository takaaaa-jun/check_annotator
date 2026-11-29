"""既存COCOバックエンドと隔離MongoDBを使う、100番までの移行確認。"""
import copy
import importlib.util
import json
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_through_100_upgrade_keeps_ids_boxes_and_parent_notes():
    if not os.environ.get('COCO_CATEGORY_TEST_DB') or not os.environ.get('COCO_CATEGORY_TEST_BACKEND'):
        pytest.skip('隔離MongoDBと更新済みCOCOバックエンドを指定した場合のみ実行')
    if os.environ['COCO_CATEGORY_TEST_DB'] != 'mongodb://127.0.0.1:27028/category_sync_tests':
        pytest.fail('ローカル専用MongoDB以外は使用しません。')
    backend = Path(os.environ['COCO_CATEGORY_TEST_BACKEND'])
    spec = importlib.util.spec_from_file_location('release_coco_tests', backend / 'tests/test_category_sync.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.SyncApiTests.setUpClass()
    case = module.SyncApiTests('test_preview_is_read_only')
    case.setUp()
    try:
        for collection in case.db.list_collection_names():
            case.db[collection].drop()
        release = ROOT / 'imports/categories/through-100-20261129'
        old = json.loads((release / 'previous-taxonomy.json').read_text(encoding='utf-8'))
        new = json.loads((release / 'taxonomy.json').read_text(encoding='utf-8'))
        case.seed(old)
        previous = module.helper.synchronize(case.db, old, case.create, apply=True)
        old_targets = {row['managedKey']: row for row in previous['targetCategories']}
        # 旧カテゴリー5を付けた保存済みボックスも同期だけでは書き換えない。
        sandwich = next(row for row in previous['targetCategories'] if row['name'] == 'サンドウィッチ')
        case.db.annotation_model.update_one({'_id': 90001}, {'$set': {'category_id': sandwich['id']}})
        before = list(case.db.annotation_model.find().sort('_id'))
        category_before = list(case.db.category_model.find().sort('_id'))
        preview = module.helper.synchronize(case.db, new, case.create, previous_data=old)
        assert preview['replacementChoices'] == 97
        assert preview['targetCategories'] == 103
        assert list(case.db.category_model.find().sort('_id')) == category_before
        catalog = module.helper.synchronize(case.db, new, case.create, apply=True, previous_data=old)
        assert list(case.db.annotation_model.find().sort('_id')) == before
        for row in catalog['targetCategories']:
            if row['managedKey'] in old_targets:
                assert row['id'] == old_targets[row['managedKey']]['id']
            target = next(r for r in new['targetCategories'] if r['key'] == row['managedKey'])
            assert row['description'] == target['description']
            if target['parentKey']:
                assert row['parentName'] == next(r['name'] for r in new['targetCategories'] if r['key'] == target['parentKey'])
        assert module.helper.synchronize(case.db, new, case.create, apply=True, previous_data=old) == catalog
        case.data = new
        case.activate()
        response = case.client.get('/api/category-review/catalog', headers=case.headers)
        assert response.status_code == 200
        editor_response = case.client.get('/api/annotator/data/4001', headers=case.headers)
        assert editor_response.status_code == 200
        editor = editor_response.get_json()
        by_key = {r['managedKey']: r for r in catalog['targetCategories']}
        for target in new['targetCategories']:
            actual = case.db.category_model.find_one({'_id': by_key[target['key']]['id']})
            assert actual['name'] == target['name']
            assert actual['metadata']['check_annotator']['description'] == target['description']
            if target['parentKey']:
                parent = next(r for r in new['targetCategories'] if r['key'] == target['parentKey'])
                assert actual['supercategory'] == parent['name']
                assert actual['metadata']['check_annotator']['description'].endswith('上位カテゴリー5：' + parent['name'])
                displayed = next(r for r in editor['categories'] if r['id'] == actual['_id'])
                assert displayed['metadata']['check_annotator']['description'] == target['description']
        children = {r['name']: r for r in new['targetCategories'] if r['name'] in ('つけ麺', '中華麺', 'つけ汁')}
        assert children['中華麺']['parentKey'] == children['つけ汁']['parentKey'] == children['つけ麺']['key']
        for sid in (5, 6, 16, 17, 19, 33):
            mapping = next(r for r in new['mappings'] if r['sourceExternalId'] == sid)
            assert mapping['targetKey'].startswith('6:')
        # 元ID17のボックス1件をカテゴリー6へ置換し、座標と他ボックスを保持。
        case.db.annotation_model.update_one({'_id': 90001}, {'$set': {'category_id': 17, 'metadata': {'custom': 'keep'}}})
        unchanged = case.db.annotation_model.find_one({'_id': 90002})
        geometry = copy.deepcopy(case.db.annotation_model.find_one({'_id': 90001})['bbox'])
        payload = case.payload()
        hamburger = next(r for r in catalog['targetCategories'] if r['name'] == 'ハンバーガー')
        assert payload['targetCategoryId'] == hamburger['id']
        assert case.put(payload).status_code == 200
        changed = case.db.annotation_model.find_one({'_id': 90001})
        assert changed['category_id'] == hamburger['id']
        assert changed['bbox'] == geometry
        assert changed['metadata']['custom'] == 'keep'
        assert case.db.annotation_model.find_one({'_id': 90002}) == unchanged
    finally:
        case.tearDown()
        from mongoengine import disconnect
        disconnect()
