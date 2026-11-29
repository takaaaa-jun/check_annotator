import copy
import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import create_engine

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('verified_updater', ROOT / 'scripts/update_category_data.py')
updater = importlib.util.module_from_spec(spec)
spec.loader.exec_module(updater)


def example():
    def row(sid, name, child=''):
        return dict(source_id=sid, target_level=5, category1='root', category2='主菜', category3='料理',
                    category4='皿物', category5=name, category6=child, category5_description='', category6_description='')
    old = dict(format_version=1, source=dict(code='gate-test', name='検証用', version='1'),
               source_categories=[dict(id=i, name=str(i)) for i in (1, 17, 100)],
               classifications=[row(1, 'ご飯'), row(17, 'サンドウィッチ', 'ハンバーガー')])
    new = copy.deepcopy(old)
    new['classifications'][1]['target_level'] = 6
    new['classifications'].append(row(100, 'ゴーヤチャンプル'))
    return old, new


def test_rehearsal_is_read_only_and_plan_is_bound_to_database_and_data():
    old, new = example()
    engine = create_engine('sqlite://')
    updater.metadata.create_all(engine)
    with engine.begin() as connection:
        updater.importer.import_data(connection, old)
        before = updater.category_snapshot(connection)
        plan = updater.build_verification_plan(before, old, new)
        assert updater.category_snapshot(connection) == before
        assert plan['beforeMappings'] == 2 and plan['afterMappings'] == 3
        assert len(plan['mappingChanges']) == 2
        updater.verify_plan(plan, before, old, new)
        tampered = copy.deepcopy(plan)
        tampered['afterTargets'] += 1
        with pytest.raises(ValueError, match='事前検証'):
            updater.verify_plan(tampered, before, old, new)
        changed = copy.deepcopy(before)
        changed['category5_master'][0]['deleted_at'] = 'changed'
        with pytest.raises(ValueError, match='事前検証'):
            updater.verify_plan(plan, changed, old, new)
        changed_data = copy.deepcopy(new)
        changed_data['classifications'][0]['category5_description'] = '変更'
        with pytest.raises(ValueError, match='事前検証'):
            updater.verify_plan(plan, before, old, changed_data)
        updater.migrate(connection, old, new)
        updater.verify_result(connection, new)
        after = updater.category_snapshot(connection)
        repeated_plan = updater.build_verification_plan(after, old, new)
        assert repeated_plan['mappingChanges'] == []
    engine.dispose()


def test_unknown_before_state_and_wrong_post_state_are_rejected():
    old, new = example()
    engine = create_engine('sqlite://')
    updater.metadata.create_all(engine)
    with engine.begin() as connection:
        updater.importer.import_data(connection, old)
        connection.execute(updater.masters[5].update().where(updater.masters[5].c.name == 'ご飯').values(description='未知の変更'))
        before = updater.category_snapshot(connection)
        with pytest.raises(ValueError, match='現DB'):
            updater.build_verification_plan(before, old, new)
        assert updater.category_snapshot(connection) == before
        with pytest.raises(ValueError, match='期待する定義'):
            updater.verify_result(connection, new)
    engine.dispose()


def test_apply_db_requires_a_successful_verification_plan(monkeypatch):
    monkeypatch.setattr('sys.argv', ['update_category_data.py', '--excel', 'not-read.xlsx', '--apply', '--apply-db'])
    with pytest.raises(SystemExit) as error:
        updater.main()
    assert error.value.code == 2
