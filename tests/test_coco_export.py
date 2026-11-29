import importlib.util
import json
from pathlib import Path
import sys

import pytest
from sqlalchemy import create_engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


exporter = load('coco_exporter', ROOT / 'scripts/export_coco_categories.py')
importer = load('coco_importer', ROOT / 'scripts/import_categories.py')


@pytest.fixture
def catalog_db():
    path = ROOT / 'data/categories/categories.json'
    if not path.exists():
        pytest.skip('External category data not installed')
    data = json.loads(path.read_text(encoding='utf-8'))
    engine = create_engine('sqlite://')
    importer.metadata.create_all(engine)
    with engine.begin() as connection:
        importer.import_data(connection, data)
    yield engine
    engine.dispose()


def test_export_uses_target_level_and_not_internal_ids(catalog_db):
    with catalog_db.connect() as connection:
        data = exporter.export_blueprint(connection, 'original-food-256-v1', 2)
    assert len(data['sourceCategories']) == 256
    assert len(data['mappings']) == 97
    targets = {row['key']: row for row in data['targetCategories']}
    names = {row['sourceExternalId']: targets[row['targetKey']]['name'] for row in data['mappings']}
    assert names[5] == '豚カツ丼'
    assert names[6] == 'ビーフカレー'
    assert names[8] == 'チキンピラフ'
    assert names[16] == 'チップサンドウィッチ'
    assert names[17] == 'ハンバーガー'
    assert names[19] == '食パンのサンドウィッチ'
    assert names[20] == 'うどん'
    assert names[21] == '天ぷらうどん'
    assert names[40] == 'オムレツ'
    assert names[67] == 'だし巻き卵'
    assert 38 not in names
    assert names[33] == '焼きナス'
    assert names[43] == 'シチュー'
    assert names[54] == 'てんぷら'
    assert names[55] == '唐揚げ'
    assert names[96] == 'つけ麺'
    assert names[100] == 'ゴーヤチャンプル'
    assert len(targets) == 103
    by_name = {row['name']: row for row in targets.values()}
    assert by_name['中華麺']['parentKey'] == by_name['つけ汁']['parentKey'] == by_name['つけ麺']['key']
    for target in targets.values():
        if target['parentKey']:
            assert target['description'].endswith('上位カテゴリー5：' + targets[target['parentKey']]['name'])
    assert len({row['key'] for row in data['targetCategories']}) == len(targets)
    assert all('id' not in row for row in data['targetCategories'])


def test_export_deterministic_and_description_changes_version(catalog_db):
    with catalog_db.begin() as connection:
        first = exporter.export_blueprint(connection, 'original-food-256-v1', 2)
        assert first == exporter.export_blueprint(connection, 'original-food-256-v1', 2)
        master = importer.masters[5]
        connection.execute(master.update().where(master.c.name == 'ご飯').values(description='new description'))
        changed = exporter.export_blueprint(connection, 'original-food-256-v1', 2)
        assert first['version'] != changed['version']


def test_export_refuses_deleted_target(catalog_db):
    from datetime import datetime
    with catalog_db.begin() as connection:
        master = importer.masters[5]
        connection.execute(master.update().where(master.c.name == 'ご飯').values(deleted_at=datetime.now()))
        with pytest.raises(ValueError, match='削除済み'):
            exporter.export_blueprint(connection, 'original-food-256-v1', 2)
