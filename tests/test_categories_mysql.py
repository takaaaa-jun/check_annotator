"""隔離MySQLで実コマンドと配布DDLを検証する。

専用の空DBだけを指定する。CATEGORY_TEST_MYSQL_URL未設定時はスキップ。
例: mysql+pymysql://root@127.0.0.1:13316/check_annotator?charset=utf8mb4
通常の.envやDATABASE_URLは使わない。localhostの標準外ポートに限定する。
"""
from copy import deepcopy
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest
from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, IntegrityError

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("mysql_import_categories", ROOT / "scripts/import_categories.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
BASE_TABLES = ("roles", "users", "groups", "states", "tasks", "comments")


def statements(path):
    sql = re.sub(r"(?m)^\s*--.*$", "", path.read_text(encoding="utf-8"))
    return [part.strip() for part in sql.split(";") if part.strip()]


@pytest.fixture
def mysql():
    configured = os.environ.get("CATEGORY_TEST_MYSQL_URL")
    if not configured:
        pytest.skip("CATEGORY_TEST_MYSQL_URLで隔離MySQLを指定した場合のみ実行")
    if not (ROOT / "data/categories/categories.json").exists():
        pytest.fail("実MySQL検証にはGit対象外のdata/categories/categories.jsonの配置が必要です。")
    url = make_url(configured)
    if (url.drivername != "mysql+pymysql" or url.host != "127.0.0.1"
            or url.port not in (13316, 13317) or url.database != "check_annotator"):
        pytest.fail("テスト接続先は127.0.0.1:13316/13317の専用check_annotator DBに限定")
    engine = create_engine(url)
    with engine.connect() as connection:
        if inspect(connection).get_table_names():
            engine.dispose()
            pytest.fail("専用の空DBが必要です。既存DBは変更しません。")
    try:
        # 実運用と同じ6テーブル・初期値を先に作り、カテゴリ投入で保持されるか確認する。
        with engine.connect() as connection:
            for filename in ("001_create_users.sql", "002_seed_users.sql", "003_create_groups_tasks.sql",
                             "004_create_comments.sql", "005_seed_states.sql"):
                for statement in statements(ROOT / "sql" / filename):
                    connection.exec_driver_sql(statement)
            connection.exec_driver_sql("INSERT INTO `groups` (group_name,user_id,created_at,updated_at) "
                                       "VALUES ('existing-group',1,UTC_TIMESTAMP(),UTC_TIMESTAMP())")
            connection.exec_driver_sql("INSERT INTO tasks (group_id,image_id,state_id,created_at,updated_at) "
                                       "VALUES (1,4001,1,UTC_TIMESTAMP(),UTC_TIMESTAMP())")
            connection.exec_driver_sql("INSERT INTO comments (task_id,user_id,content,created_at,updated_at) "
                                       "VALUES (1,1,'existing comment',UTC_TIMESTAMP(),UTC_TIMESTAMP())")
            connection.commit()
        yield engine, configured
    finally:
        # このfixtureが空の専用DBに作成した既知のテーブルだけを削除する。
        with engine.connect() as connection:
            for table in reversed(module.metadata.sorted_tables):
                table.drop(connection, checkfirst=True)
            for name in reversed(BASE_TABLES):
                connection.exec_driver_sql(f"DROP TABLE IF EXISTS `{name}`")
            connection.commit()
        engine.dispose()


def run_cli(url, *arguments):
    environment = os.environ | {"DATABASE_URL": url, "PYTHONIOENCODING": "utf-8", "APP_DATA_MODE": "database"}
    return subprocess.run([sys.executable, str(ROOT / "scripts/import_categories.py"), *arguments],
                          env=environment, capture_output=True, text=True, encoding="utf-8", timeout=60)


def snapshot(engine, tables):
    with engine.connect() as connection:
        # MySQLではロールバックしても採番済み番号は戻らない。行と構造を比較し、
        # SHOW CREATE TABLEの次回採番値だけは比較から除く。
        return {name: (re.sub(r" AUTO_INCREMENT=\d+", "", connection.exec_driver_sql(f"SHOW CREATE TABLE `{name}`").one()[1]),
                       connection.exec_driver_sql(f"SELECT * FROM `{name}` ORDER BY 1").all()) for name in tables}


@pytest.mark.parametrize("route", ["create-schema", "sql-file"])
def test_mysql_full_import_and_existing_data_preservation(mysql, tmp_path, route):
    engine, url = mysql
    base_before = snapshot(engine, BASE_TABLES)
    data = json.loads((ROOT / "data/categories/categories.json").read_text(encoding="utf-8"))
    if route == "sql-file":
        with engine.connect() as connection:
            for statement in statements(ROOT / "sql/006_create_categories.sql"):
                connection.exec_driver_sql(statement)
            connection.commit()
    result = run_cli(url, "--apply", *( ["--create-schema"] if route == "create-schema" else []))
    assert result.returncode == 0, result.stdout + result.stderr
    categories_before = snapshot(engine, module.metadata.tables)
    assert len(categories_before["source_categories"][1]) == 256
    assert len(categories_before["food_categories"][1]) == 99
    assert len(categories_before["category_replacement_mappings"][1]) == 97
    repeated = run_cli(url, "--apply")
    assert repeated.returncode == 0, repeated.stdout + repeated.stderr
    assert snapshot(engine, module.metadata.tables) == categories_before
    check = run_cli(url, "--check-db")
    assert check.returncode == 0 and "10/10" in check.stdout, check.stdout + check.stderr
    assert snapshot(engine, module.metadata.tables) == categories_before
    refusal = run_cli(url, "--apply", "--create-schema")
    assert refusal.returncode != 0 and "既にあります" in refusal.stderr
    assert snapshot(engine, module.metadata.tables) == categories_before
    # 先に追加した257を含め、後続の競合検出でデータ行が全て戻るか検証。
    conflicting = deepcopy(data)
    conflicting["source_categories"].insert(0, {"id": 257, "name": "new category"})
    conflicting["source_categories"][1]["name"] = "conflicting name"
    conflict_file = tmp_path / "conflict.json"
    conflict_file.write_text(json.dumps(conflicting, ensure_ascii=False), encoding="utf-8")
    conflict = run_cli(url, "--apply", "--data", str(conflict_file))
    assert conflict.returncode != 0 and "競合" in conflict.stderr
    assert snapshot(engine, module.metadata.tables) == categories_before
    assert snapshot(engine, BASE_TABLES) == base_before
    # 未対応の外部ID38の分類を後から追加できることも実コマンドで確認する。
    extended = deepcopy(data)
    added = deepcopy(data["classifications"][0])
    added.update(source_id=38, category2="主菜", category3="焼き物", category4="皿物",
                 category5="ソーセージ", category5_description="")
    extended["classifications"].append(added)
    extension_file = tmp_path / "extension.json"
    extension_file.write_text(json.dumps(extended, ensure_ascii=False), encoding="utf-8")
    extension = run_cli(url, "--apply", "--data", str(extension_file))
    assert extension.returncode == 0, extension.stdout + extension.stderr
    after = snapshot(engine, module.metadata.tables)
    assert len(after["source_categories"][1]) == 256
    assert len(after["food_categories"][1]) == 100
    assert len(after["category_replacement_mappings"][1]) == 98
    assert snapshot(engine, BASE_TABLES) == base_before


def test_mysql_database_constraints(mysql):
    engine, url = mysql
    result = run_cli(url, "--apply", "--create-schema")
    assert result.returncode == 0, result.stdout + result.stderr
    with engine.begin() as connection:
        food = module.food_categories
        row = dict(connection.execute(select(food).where(food.c.category6_id.is_(None))).mappings().first())
        row.pop("food_category_id")
        row.pop("category6_key")
        row["code"] = "duplicate-null-path"
        with connection.begin_nested():
            with pytest.raises(IntegrityError):
                connection.execute(food.insert().values(**row))
        row["category1_id"] = 999999
        with connection.begin_nested():
            with pytest.raises(IntegrityError):
                connection.execute(food.insert().values(**row))
        mapping = module.category_replacement_mappings
        row = dict(connection.execute(select(mapping)).mappings().first())
        row.pop("mapping_id")
        row.pop("active_source_key")
        with connection.begin_nested():
            with pytest.raises(IntegrityError):
                connection.execute(mapping.insert().values(**row))
        row.update(target_level=7, deleted_at=row["created_at"])
        with connection.begin_nested():
            with pytest.raises(DBAPIError) as error:
                connection.execute(mapping.insert().values(**row))
            assert error.value.orig.args[0] == 3819
        # 論理削除した旧対応は履歴として保持し、新しい有効対応を登録できる。
        first = connection.execute(select(mapping)).mappings().first()
        connection.execute(mapping.update().where(mapping.c.mapping_id == first["mapping_id"]).values(
            deleted_at=first["created_at"]))
        module.import_data(connection, json.loads((ROOT / "data/categories/categories.json").read_text(encoding="utf-8")))
        assert connection.execute(text("SELECT COUNT(*) FROM category_replacement_mappings")).scalar_one() == 98


def test_mysql_lock_prevents_concurrent_import(mysql):
    engine, url = mysql
    with engine.connect() as connection:
        assert connection.execute(text("SELECT GET_LOCK('check_annotator.categories', 0)")).scalar_one() == 1
        try:
            blocked = run_cli(url, "--apply", "--create-schema")
            assert blocked.returncode != 0 and "別のカテゴリ投入処理" in blocked.stderr
            assert not (set(inspect(connection).get_table_names()) & set(module.metadata.tables))
        finally:
            connection.execute(text("SELECT RELEASE_LOCK('check_annotator.categories')"))
            connection.commit()
    success = run_cli(url, "--apply", "--create-schema")
    assert success.returncode == 0, success.stdout + success.stderr
    # コマンド終了後は他接続からロックを取得できる。
    with engine.connect() as connection:
        assert connection.execute(text("SELECT GET_LOCK('check_annotator.categories', 0)")).scalar_one() == 1
        connection.execute(text("SELECT RELEASE_LOCK('check_annotator.categories')"))
        connection.commit()


def test_mysql_dashimaki_patch_preserves_existing_data(mysql, tmp_path):
    engine, url = mysql
    base_before = snapshot(engine, BASE_TABLES)
    data = json.loads((ROOT / 'data/categories/categories.json').read_text(encoding='utf-8'))
    data['classifications'] = [row for row in data['classifications'] if row['source_id'] != 67]
    path = tmp_path / 'before-dashimaki.json'
    path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    initial = run_cli(url, '--data', str(path), '--apply', '--create-schema')
    assert initial.returncode == 0, initial.stdout + initial.stderr
    before = snapshot(engine, module.metadata.tables)
    environment = os.environ | {'DATABASE_URL': url, 'PYTHONIOENCODING': 'utf-8'}
    command = [sys.executable, str(ROOT / 'scripts/add_dashimaki_category.py')]
    preview = subprocess.run(command, env=environment, capture_output=True, text=True, encoding='utf-8', timeout=60)
    assert preview.returncode == 0, preview.stdout + preview.stderr
    assert snapshot(engine, module.metadata.tables) == before
    for _ in range(2):
        result = subprocess.run(command + ['--apply'], env=environment, capture_output=True, text=True, encoding='utf-8', timeout=60)
        assert result.returncode == 0, result.stdout + result.stderr
    after = snapshot(engine, module.metadata.tables)
    assert len(after['food_categories'][1]) == 99
    assert len(after['category_replacement_mappings'][1]) == 97
    assert after['source_categories'] == before['source_categories']
    assert snapshot(engine, BASE_TABLES) == base_before


def test_mysql_approved_excel_upgrade_backup_repeat_and_rollback(mysql, tmp_path):
    """新しいローカル定義と古いDBが共存する、学外作業後の再開を実CLIで検証。"""
    import hashlib
    import shutil
    import zipfile
    from xml.sax.saxutils import escape

    engine, url = mysql
    new = json.loads((ROOT / 'data/categories/categories.json').read_text(encoding='utf-8'))
    old = deepcopy(new)
    old.pop('additional_classifications', None)
    old['classifications'] = [r for r in old['classifications'] if r['source_id'] <= 55 or r['source_id'] == 67]
    for row in old['classifications']:
        if row['source_id'] in (5, 6, 16, 17, 19, 33):
            row['target_level'] = 5
        if row['source_id'] == 67:
            row['category5_description'] = ''
    old_path = tmp_path / 'previous.json'
    old_path.write_text(json.dumps(old, ensure_ascii=False), encoding='utf-8')
    seeded = run_cli(url, '--data', str(old_path), '--apply', '--create-schema')
    assert seeded.returncode == 0, seeded.stdout + seeded.stderr
    base_before = snapshot(engine, BASE_TABLES)

    # 既存作業ファイルを触らず、同じCLI一式を一時ワークスペースへ配置。
    stage = tmp_path / 'stage'
    for directory in ('scripts', 'data/categories', 'backend/app/db', 'backend/app/services'):
        (stage / directory).mkdir(parents=True, exist_ok=True)
    for name in ('update_category_data.py', 'import_categories.py', 'export_coco_categories.py'):
        shutil.copy2(ROOT / 'scripts' / name, stage / 'scripts' / name)
    for relative in ('app/database.py', 'app/db/category_schema.py', 'app/services/category_export.py'):
        shutil.copy2(ROOT / 'backend' / relative, stage / 'backend' / relative)
    for name in ('categories.json', 'categories.json.sha256', 'classifications.tsv', 'additional_classifications.tsv', 'source_names.txt'):
        shutil.copy2(ROOT / 'data/categories' / name, stage / 'data/categories' / name)
    input_rows = [r for r in new['classifications'] if r['source_id'] != 96] + new['additional_classifications']
    headers = {'C': 'category1', 'D': 'category2', 'E': 'category3', 'F': 'category4', 'G': 'category5', 'I': 'category6'}
    def xmlrow(number, cells):
        return '<row r="{}">{}</row>'.format(number, ''.join(
            '<c r="{}{}" t="inlineStr"><is><t>{}</t></is></c>'.format(col, number, escape(str(value)))
            for col, value in cells.items()))
    xmlrows = [xmlrow(1, headers)]
    for number, row in enumerate(input_rows, 2):
        cells = {col: row[key] for col, key in headers.items()}
        cells.update(H=row['category5_description'], J=row['category6_description'])
        cells['A' if row['target_level'] == 5 else 'B'] = row['source_id']
        xmlrows.append(xmlrow(number, cells))
    excel = tmp_path / 'categories.xlsx'
    with zipfile.ZipFile(excel, 'w') as archive:
        archive.writestr('xl/worksheets/sheet1.xml', '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>' + ''.join(xmlrows) + '</sheetData></worksheet>')
    environment = os.environ | {'DATABASE_URL': url, 'PYTHONIOENCODING': 'utf-8'}
    command = [sys.executable, str(stage / 'scripts/update_category_data.py'), '--excel', str(excel),
               '--approved-through-100', '--previous-data', str(old_path), '--expected-data', str(ROOT / 'data/categories/categories.json')]
    def run(*arguments):
        return subprocess.run(command + list(arguments), env=environment, capture_output=True, text=True, encoding='utf-8', timeout=60)
    before = snapshot(engine, module.metadata.tables)
    preview = run()
    assert preview.returncode == 0, preview.stdout + preview.stderr
    assert snapshot(engine, module.metadata.tables) == before
    plan_file = tmp_path / 'verification-plan.json'
    checked = run('--check-db', '--plan-output', str(plan_file))
    assert checked.returncode == 0, checked.stdout + checked.stderr
    assert snapshot(engine, module.metadata.tables) == before
    updated = run('--apply', '--apply-db', '--verified-plan', str(plan_file))
    assert updated.returncode == 0, updated.stdout + updated.stderr
    after = snapshot(engine, module.metadata.tables)
    assert snapshot(engine, BASE_TABLES) == base_before
    with engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(module.category_replacement_mappings).where(
            module.category_replacement_mappings.c.deleted_at.is_(None))) == 97
    backups = list((stage / 'backups').iterdir())
    assert len(backups) == 1
    backup = backups[0]
    assert hashlib.sha256((backup / 'database.json').read_bytes()).hexdigest() == (backup / 'database.json.sha256').read_text()
    blueprint = json.loads((backup / 'coco-taxonomy.json').read_text(encoding='utf-8'))
    assert len(blueprint['targetCategories']) == 103
    assert len(blueprint['mappings']) == 97
    checked = run('--check-db', '--plan-output', str(plan_file))
    assert checked.returncode == 0, checked.stdout + checked.stderr
    repeated = run('--apply', '--apply-db', '--verified-plan', str(plan_file))
    assert repeated.returncode == 0, repeated.stdout + repeated.stderr
    assert snapshot(engine, module.metadata.tables) == after
    # 不明な既存DB変更があれば、カテゴリと作業ファイルを変えず停止する。
    with engine.begin() as connection:
        connection.execute(module.masters[5].update().where(module.masters[5].c.name == 'ご飯').values(description='予期しない変更'))
    conflicting = snapshot(engine, module.metadata.tables)
    files_before = {p.name: p.read_bytes() for p in (stage / 'data/categories').iterdir()}
    refused = run('--apply', '--apply-db', '--verified-plan', str(plan_file))
    assert refused.returncode != 0 and '事前検証' in refused.stderr
    assert snapshot(engine, module.metadata.tables) == conflicting
    assert {p.name: p.read_bytes() for p in (stage / 'data/categories').iterdir()} == files_before
