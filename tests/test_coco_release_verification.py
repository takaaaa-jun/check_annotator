import copy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

import pytest

pytest.importorskip('pymongo')

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('verified_coco', ROOT / 'scripts/verify_coco_release.py')
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


@pytest.fixture
def release_db():
    configured = os.environ.get('COCO_CATEGORY_GATE_BACKEND')
    if not configured:
        pytest.skip('ローカルMongoDBと更新済みCOCOの検証を明示した場合のみ実行')
    from pymongo import MongoClient
    client = MongoClient('mongodb://127.0.0.1:27028', serverSelectionTimeoutMS=2000)
    name = 'category_release_gate_' + uuid.uuid4().hex
    db = client[name]
    backend = Path(configured)
    helper = gate.load_helper(backend)
    release = ROOT / 'imports/categories/through-100-20261129'
    old = json.loads((release / 'previous-taxonomy.json').read_text(encoding='utf-8'))
    new = json.loads((release / 'taxonomy.json').read_text(encoding='utf-8'))
    db.category_model.insert_many([dict(_id=r['externalId'], name=r['name'], creator='legacy-' + str(r['externalId']),
                                       deleted=False, metadata={}) for r in old['sourceCategories']])
    db.dataset_model.insert_one(dict(_id=2, name=old['datasetName'], categories=[r['externalId'] for r in old['sourceCategories']], deleted=False))
    db.image_model.insert_one(dict(_id=4001, dataset_id=2, annotating=[], deleted=False))
    db.annotation_model.insert_one(dict(_id=1, image_id=4001, dataset_id=2, category_id=17, bbox=[1, 2, 3, 4], deleted=False))
    def create(name, marker):
        highest = db.category_model.find_one(sort=[('_id', -1)])['_id']
        db.category_model.insert_one(dict(_id=highest + 1, name=name, creator='check-annotator:' + marker['key'],
                                         supercategory=marker.get('parentName', ''), metadata={'check_annotator': marker}, deleted=False))
        return highest + 1
    helper.synchronize(db, old, create, apply=True)
    try:
        yield db, helper, old, new, create, backend, 'mongodb://127.0.0.1:27028/' + name
    finally:
        client.drop_database(name)
        client.close()


def test_gate_preserves_annotations_and_detects_state_drift(release_db):
    db, helper, old, new, create, _, _ = release_db
    before = gate.state(db, 2)
    catalog = copy.deepcopy(before['dataset']['category_review_catalog'])
    tampered = copy.deepcopy(catalog)
    tampered['mappings'][0]['targetCategoryId'] = tampered['mappings'][1]['targetCategoryId']
    db.dataset_model.update_one({'_id': 2}, {'$set': {'category_review_catalog': tampered, 'category_review_taxonomy_revision': helper.fingerprint(tampered)}})
    with pytest.raises(ValueError, match='現在の対応表'):
        gate.make_report(db, helper, new, old)
    db.dataset_model.update_one({'_id': 2}, {'$set': {'category_review_catalog': catalog, 'category_review_taxonomy_revision': helper.fingerprint(catalog)}})
    report = gate.make_report(db, helper, new, old)
    assert gate.state(db, 2) == before
    db.annotation_model.update_one({'_id': 1}, {'$set': {'bbox': [3, 4, 5, 6]}})
    with pytest.raises(ValueError, match='DB状態が変わりました'):
        gate.apply_verified(db, helper, new, old, report, create)
    report = gate.make_report(db, helper, new, old)
    result = gate.apply_verified(db, helper, new, old, report, create)
    assert result['targets'] == 103 and result['parentCategory5Selectable']
    assert gate.verify_after(db, helper, new, old, report)['status'] == 'passed'
    parent = next(r for r in new['targetCategories'] if r['name'] == 'サンドウィッチ')
    parent_id = helper.plan_sync(db, new, previous_data=old)['targetIds'][parent['key']]
    db.dataset_model.update_one({'_id': 2}, {'$pull': {'categories': parent_id}})
    with pytest.raises(ValueError):
        gate.verify_after(db, helper, new, old, report)
    db.dataset_model.update_one({'_id': 2}, {'$addToSet': {'categories': parent_id}})
    db.annotation_model.update_one({'_id': 1}, {'$set': {'category_id': 100}})
    with pytest.raises(ValueError, match='アノテーション'):
        gate.verify_after(db, helper, new, old, report)


def test_real_cli_requires_report_and_verifies_applied_catalog(release_db, tmp_path):
    db, _, old, new, _, backend, uri = release_db
    old_path, new_path, report_path = (tmp_path / n for n in ('old.json', 'new.json', 'report.json'))
    old_path.write_text(json.dumps(old, ensure_ascii=False), encoding='utf-8')
    new_path.write_text(json.dumps(new, ensure_ascii=False), encoding='utf-8')
    manifest = tmp_path / 'code.json'
    manifest.write_text(json.dumps({'files': {'webserver/util/category_sync.py': gate.code_digest(backend / 'webserver/util/category_sync.py'),
                                             'database/categories.py': gate.code_digest(backend / 'database/categories.py')}}), encoding='utf-8')
    command = [sys.executable, str(ROOT / 'scripts/verify_coco_release.py'), '--backend', str(backend),
               '--data', str(new_path), '--previous-data', str(old_path), '--report', str(report_path), '--code-manifest', str(manifest)]
    environment = os.environ | {'MONGODB_HOST': uri, 'PYTHONIOENCODING': 'utf-8'}
    def run(phase):
        return subprocess.run(command + ['--phase', phase], env=environment, capture_output=True, text=True, encoding='utf-8', timeout=60)
    before = gate.state(db, 2)
    preview = run('before')
    assert preview.returncode == 0, preview.stdout + preview.stderr
    assert gate.state(db, 2) == before
    updated = run('apply')
    assert updated.returncode == 0, updated.stdout + updated.stderr
    verified = run('after')
    assert verified.returncode == 0, verified.stdout + verified.stderr
    wrong_target = subprocess.run(command + ['--phase', 'after'], env=environment | {'MONGODB_HOST': uri.replace('127.0.0.1', 'localhost')},
                                  capture_output=True, text=True, encoding='utf-8', timeout=60)
    assert wrong_target.returncode != 0 and '接続先が異なります' in wrong_target.stderr
    assert gate.state(db, 2)['annotationsHash'] == before['annotationsHash']
    stale = run('apply')
    assert stale.returncode != 0 and 'DB状態が変わりました' in stale.stderr
