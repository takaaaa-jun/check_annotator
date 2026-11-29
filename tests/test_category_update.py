import importlib.util
from copy import deepcopy
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select, func

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('category_update', ROOT / 'scripts/update_category_data.py')
updater = importlib.util.module_from_spec(spec)
spec.loader.exec_module(updater)


def test_migration_preserves_history_and_is_repeatable():
    # Git対象外の実データがない環境でも、移行と履歴保持を検証する。
    def classification(identifier, name, description=''):
        return dict(source_id=identifier, target_level=5, category1='root', category2='主菜',
                    category3='焼き物', category4='皿物', category5=name,
                    category5_description=description, category6='', category6_description='')

    old = dict(format_version=1,
               source=dict(code='original-food-256-v1', name='テスト元カテゴリ', version='1'),
               source_categories=[dict(id=1, name='rice'), dict(id=33, name='grilled eggplant'),
                                  dict(id=43, name='stew'), dict(id=67, name='omelet')],
               classifications=[classification(1, 'ご飯', '変更前の説明'),
                                classification(33, '焼きナス'), classification(67, 'だし巻き卵')])
    new = deepcopy(old)
    row = next(r for r in new['classifications'] if r['source_id'] == 33)
    row['category5'] = '移行テスト野菜'
    rice = next(r for r in new['classifications'] if r['source_id'] == 1)
    rice['category5_description'] = '変更後の説明'
    added = deepcopy(rice)
    added.update(source_id=43, category5='移行テストシチュー', category5_description='')
    new['classifications'].append(added)
    engine = create_engine('sqlite://')
    updater.metadata.create_all(engine)
    with engine.begin() as c:
        updater.importer.import_data(c, old)
        updater.migrate(c, old, new)
        counts = {t.name: c.scalar(select(func.count()).select_from(t)) for t in updater.metadata.sorted_tables}
        updater.migrate(c, old, new)
        assert counts == {t.name: c.scalar(select(func.count()).select_from(t)) for t in updater.metadata.sorted_tables}
        mappings = updater.category_replacement_mappings
        assert c.scalar(select(func.count()).select_from(mappings).where(mappings.c.deleted_at.is_not(None))) == 1
        assert c.scalar(select(func.count()).select_from(mappings).where(mappings.c.deleted_at.is_(None))) == len(new['classifications'])
        assert c.scalar(select(func.count()).select_from(updater.food_categories).where(updater.food_categories.c.deleted_at.is_not(None))) == 1
    # 想定外のDB差分では、途中変更もロールバックする。
    conflicting = deepcopy(new)
    next(r for r in conflicting['classifications'] if r['source_id'] == 33)['category5'] = '想定外'
    with pytest.raises(ValueError, match='一致しません'):
        with engine.begin() as c:
            updater.migrate(c, old, conflicting)
    with engine.connect() as c:
        assert counts == {t.name: c.scalar(select(func.count()).select_from(t)) for t in updater.metadata.sorted_tables}
    engine.dispose()


def test_approved_100_keeps_noodle_children_without_duplicate_mapping():
    def row(sid, name, child='', description=''):
        return dict(source_id=sid, target_level=5, category1='root', category2='主菜',
                    category3='料理', category4='皿物', category5=name, category6=child,
                    category5_description=description, category6_description='')

    original = [row(sid, '親' + str(sid), '子' + str(sid)) for sid in (5, 6, 16, 17, 19, 33)]
    original += [row(35, 'てんぷら', '野菜を使ったてんぷら', '古い説明'),
                 row(54, 'てんぷら', description='古い説明'), row(69, '納豆'),
                 row(75, '筑前煮', description='佐藤'),
                 row(96, 'つけ麺', '中華麺'), row(96, 'つけ麺', 'つけ汁')]
    rows, extra = updater.approved_through_100(original)
    assert len(rows) == len({r['source_id'] for r in rows})
    assert {r['category6'] for r in extra} == {'中華麺', 'つけ汁'}
    noodle = next(r for r in rows if r['source_id'] == 96)
    assert noodle['category6'] == '中華麺' and noodle['target_level'] == 6
    assert all(r['target_level'] == 6 for r in rows if r['source_id'] in (5, 6, 16, 17, 19, 33))
    assert next(r for r in rows if r['source_id'] == 75)['category5_description'] == '肉と野菜を砂糖と醤油で味付けして煮た料理'
    assert all(r['category5_description'] == '食材に小麦粉と卵で溶いた衣をつけて油で揚げた料理' for r in rows if r['source_id'] in (35, 54))
    assert next(r for r in rows if r['source_id'] == 69)['category5_description'] == ''
    data = dict(format_version=1, source=dict(code='original-food-256-v1', name='テスト', version='1'),
                source_categories=[dict(id=r['source_id'], name=str(r['source_id'])) for r in rows],
                classifications=rows, additional_classifications=extra)
    engine = create_engine('sqlite://')
    updater.metadata.create_all(engine)
    with engine.begin() as connection:
        updater.importer.import_data(connection, data)
        updater.importer.import_data(connection, data)
        assert connection.scalar(select(func.count()).select_from(updater.category_replacement_mappings)) == len(rows)
        assert connection.scalar(select(func.count()).select_from(updater.food_categories)) == len(rows) + 1
        import sys
        sys.path.insert(0, str(ROOT / 'scripts'))
        from export_coco_categories import export_blueprint
        blueprint = export_blueprint(connection, 'original-food-256-v1', 2)
        by_name = {r['name']: r for r in blueprint['targetCategories']}
        assert '上位カテゴリー5：つけ麺' in by_name['中華麺']['description']
        assert by_name['中華麺']['parentKey'] == by_name['つけ汁']['parentKey'] == by_name['つけ麺']['key']
        assert len(blueprint['mappings']) == len(rows)
        mapping = next(r for r in blueprint['mappings'] if r['sourceExternalId'] == 96)
        assert mapping['requiresChoice'] is True
        targets = {r['key']: r['name'] for r in blueprint['targetCategories']}
        assert {targets[key] for key in mapping['candidateTargetKeys']} == {'中華麺', 'つけ汁'}
    engine.dispose()
    with pytest.raises(ValueError, match='つけ麺2行'):
        updater.approved_through_100(original[:-1])


def test_rebuild_preserves_additional_noodle_classifications(tmp_path, monkeypatch):
    import json
    import shutil
    directory = ROOT / 'data/categories'
    if not (directory / 'additional_classifications.tsv').exists():
        pytest.skip('100番までの外部カテゴリ定義を配置した場合のみ検証')
    expected = json.loads((directory / 'categories.json').read_text(encoding='utf-8'))
    target = tmp_path / 'data/categories'
    target.mkdir(parents=True)
    (tmp_path / 'sql').mkdir()
    for name in ('source_names.txt', 'classifications.tsv', 'additional_classifications.tsv'):
        shutil.copy2(directory / name, target / name)
    monkeypatch.setattr(updater.importer, 'ROOT', tmp_path)
    rebuilt = updater.importer.build_bundle()
    assert json.loads(rebuilt.read_text(encoding='utf-8')) == expected
