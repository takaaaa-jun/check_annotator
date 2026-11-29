"""Excelカテゴリを既存分類へ統合する。既定は検証のみ、適用前にファイル/DBを保存。"""
import argparse
import csv
from datetime import datetime, UTC
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
sys.path.insert(0, str(ROOT / 'scripts'))
from sqlalchemy import select, text
from app.db.category_schema import metadata, masters, food_categories, category_sources, source_categories, category_replacement_mappings
spec = importlib.util.spec_from_file_location('category_import', ROOT / 'scripts/import_categories.py')
importer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(importer)


def read_excel(path):
    ns = {'m': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
    with zipfile.ZipFile(path) as archive:
        shared = []
        if 'xl/sharedStrings.xml' in archive.namelist():
            shared = [''.join(t.text or '' for t in item.findall('m:t', ns) + item.findall('m:r/m:t', ns))
                      for item in ET.fromstring(archive.read('xl/sharedStrings.xml')).findall('m:si', ns)]
        rows = []
        for row in ET.fromstring(archive.read('xl/worksheets/sheet1.xml')).findall('.//m:sheetData/m:row', ns):
            cells = {}
            for cell in row:
                column = ''.join(c for c in cell.attrib['r'] if c.isalpha())
                if cell.get('t') == 's':
                    value = shared[int(cell.findtext('m:v', '', ns))]
                elif cell.get('t') == 'inlineStr':
                    value = ''.join(t.text or '' for t in cell.findall('m:is/m:t', ns) + cell.findall('m:is/m:r/m:t', ns))
                else:
                    value = cell.findtext('m:v', '', ns)
                cells[column] = value.strip()
            if row.attrib['r'] == '1':
                if [cells.get(c) for c in ('C', 'D', 'E', 'F', 'G', 'I')] != [f'category{i}' for i in range(1, 7)]:
                    raise ValueError('Excel列が想定と異なります。')
                continue
            if not cells.get('A') and not cells.get('B'):
                continue
            if bool(cells.get('A')) == bool(cells.get('B')):
                raise ValueError('元IDはA/Bの一方だけに指定してください。')
            item = {'source_id': int(cells.get('A') or cells['B']), 'target_level': 5 if cells.get('A') else 6}
            item.update({f'category{i}': cells.get(c, '') for i, c in enumerate(('C','D','E','F','G','I'), 1)})
            item.update(category5_description=cells.get('H', ''), category6_description=cells.get('J', ''))
            rows.append(item)
    # 同一category5は説明を共有する。利用者の54番の汎用説明を35番にも採用。
    general = next((r for r in rows if r['source_id'] == 54 and r['category5'] == 'てんぷら'), None)
    if general:
        for row in rows:
            if row['category5'] == 'てんぷら':
                row['category5_description'] = general['category5_description']
    return rows


def approved_through_100(rows):
    """2026-11-29に承認された対応階層・説明・つけ麺の分離を適用。"""
    rows = [dict(row) for row in rows if row['source_id'] <= 100]
    additional = []
    noodles = [row for row in rows if row['source_id'] == 96]
    if len(noodles) != 2 or {row['category6'] for row in noodles} != {'中華麺', 'つけ汁'}:
        raise ValueError('承認済みのつけ麺2行と一致しません。')
    if any(row['target_level'] != 5 for row in noodles) or any(
            any(row[key] != noodles[0][key] for key in row if key not in ('category6', 'category6_description'))
            for row in noodles):
        raise ValueError('つけ麺の親分類が一致しません。')
    additional = [dict(row) for row in noodles]
    rows = [row for row in rows if row['source_id'] != 96]
    # 96 is now reviewed per box: primary category6 plus an explicit broth choice.
    rows.append(dict(next(row for row in noodles if row['category6'] == '中華麺'), target_level=6))
    for row in rows + additional:
        if row['source_id'] in (5, 6, 16, 17, 19, 33):
            if not row['category6']:
                raise ValueError('承認済みのカテゴリー6がありません。')
            row['target_level'] = 6
        if row['source_id'] == 75:
            row['category5_description'] = '肉と野菜を砂糖と醤油で味付けして煮た料理'
        if row['category5'] == 'てんぷら':
            row['category5_description'] = '食材に小麦粉と卵で溶いた衣をつけて油で揚げた料理'
        if row['source_id'] == 69:
            row['category5_description'] = ''
    return rows, additional


def merge_bundle(old, rows, additional=None):
    data = json.loads(json.dumps(old))
    ids = [r['source_id'] for r in rows]
    if len(set(ids)) != len(ids):
        raise ValueError('Excelの元IDが重複しています。')
    # Excelにない既存カテゴリ（67番だし巻き卵等）は保持。
    data['classifications'] = rows + [r for r in old['classifications'] if r['source_id'] not in ids]
    if additional is not None:
        data['additional_classifications'] = additional + [r for r in old.get('additional_classifications', []) if r['source_id'] not in ids]
    importer.validate(data)
    return data


def backup_files(directory, excel, previous_data=None):
    directory.mkdir(parents=True, exist_ok=False)
    for name in ('classifications.tsv', 'categories.json', 'categories.json.sha256', 'source_names.txt'):
        shutil.copy2(ROOT / 'data/categories' / name, directory / name)
    extra = ROOT / 'data/categories/additional_classifications.tsv'
    if extra.exists():
        shutil.copy2(extra, directory / extra.name)
    shutil.copy2(excel, directory / excel.name)
    if previous_data:
        shutil.copy2(previous_data, directory / 'previous-data.json')
    (directory / 'sha256.json').write_text(json.dumps({p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in directory.iterdir() if p.is_file()}, indent=2), encoding='utf-8')


def write_bundle(data):
    directory = ROOT / 'data/categories'
    with (directory / 'classifications.tsv').open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(data['classifications'][0]), delimiter='\t', lineterminator='\n')
        writer.writeheader()
        writer.writerows(data['classifications'])
    if 'additional_classifications' in data:
        with (directory / 'additional_classifications.tsv').open('w', encoding='utf-8', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=list(data['classifications'][0]), delimiter='\t', lineterminator='\n')
            writer.writeheader()
            writer.writerows(data['additional_classifications'])
    output = directory / 'categories.json'
    output.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')
    (directory / 'categories.json.sha256').write_text(hashlib.sha256(output.read_bytes()).hexdigest() + '  categories.json\n', encoding='ascii', newline='\n')


def migrate(connection, old, new):
    """単一トランザクション内。変更前の対応を論理削除し、履歴と旧分類を保持。"""
    now = datetime.now(UTC).replace(tzinfo=None)
    original = {r['source_id']: r for r in old['classifications']}
    desired = {r['source_id']: r for r in new['classifications']}
    source = connection.execute(select(category_sources).where(category_sources.c.code == new['source']['code'])).mappings().one()
    foods = {r['food_category_id']: r for r in connection.execute(select(food_categories)).mappings()}
    master_rows = {i: {r[f'category{i}_id']: r for r in connection.execute(select(masters[i])).mappings()} for i in range(1, 7)}
    sources = {r['source_category_id']: r for r in connection.execute(select(source_categories).where(
        source_categories.c.category_source_id == source['category_source_id'])).mappings()}
    retired_foods = set()
    for mapping in connection.execute(select(category_replacement_mappings).where(category_replacement_mappings.c.deleted_at.is_(None))).mappings():
        if mapping['source_category_id'] not in sources:
            continue
        sid = sources[mapping['source_category_id']]['external_category_id']
        if sid not in desired:
            continue
        food = foods[mapping['food_category_id']]
        actual = {f'category{i}': master_rows[i][food[f'category{i}_id']]['name'] if food[f'category{i}_id'] else '' for i in range(1, 7)}
        actual['target_level'] = mapping['target_level']
        target = desired[sid]
        if all(actual[k] == target[k] for k in actual):
            continue
        if sid not in original or any(actual[k] != original[sid][k] for k in actual):
            raise ValueError(f'元ID{sid}のDBが変更前/変更後データと一致しません。')
        connection.execute(category_replacement_mappings.update().where(category_replacement_mappings.c.mapping_id == mapping['mapping_id']).values(deleted_at=now, updated_at=now))
        retired_foods.add(food['food_category_id'])
    for i in (5, 6):
        old_descriptions = {r[f'category{i}']: r[f'category{i}_description'] or None for r in old['classifications'] if r[f'category{i}']}
        descriptions = {r[f'category{i}']: r[f'category{i}_description'] or None for r in new['classifications'] if r[f'category{i}']}
        for row in master_rows[i].values():
            if row['name'] not in descriptions or row['description'] == descriptions[row['name']]:
                continue
            if row['description'] != old_descriptions.get(row['name']):
                raise ValueError(f'category{i}の説明が変更前と一致しません。')
            connection.execute(masters[i].update().where(masters[i].c[f'category{i}_id'] == row[f'category{i}_id']).values(description=descriptions[row['name']], updated_at=now))
    importer.import_data(connection, new)
    for identifier in retired_foods:
        used = connection.execute(select(category_replacement_mappings.c.mapping_id).where(
            category_replacement_mappings.c.food_category_id == identifier, category_replacement_mappings.c.deleted_at.is_(None))).first()
        if used is None:
            connection.execute(food_categories.update().where(food_categories.c.food_category_id == identifier).values(deleted_at=now, updated_at=now))


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                                    default=lambda v: v.isoformat()).encode('utf-8')).hexdigest()


def category_snapshot(connection, *, lock=False):
    result = {}
    for table in metadata.sorted_tables:
        query = select(table).order_by(*table.primary_key.columns)
        if lock:
            query = query.with_for_update()
        result[table.name] = [dict(row) for row in connection.execute(query).mappings()]
    return result


def expected_blueprint(data):
    from sqlalchemy import create_engine
    from export_coco_categories import export_blueprint
    engine = create_engine('sqlite://')
    try:
        metadata.create_all(engine)
        with engine.begin() as connection:
            importer.import_data(connection, data)
            return export_blueprint(connection, data['source']['code'], 2)
    finally:
        engine.dispose()


def verify_result(connection, data):
    from export_coco_categories import export_blueprint
    actual = export_blueprint(connection, data['source']['code'], 2)
    if actual != expected_blueprint(data):
        raise ValueError('DBの名称・説明・親子関係・対応先・有効状態が期待する定義と一致しません。')
    return actual


def build_verification_plan(snapshot, old, new):
    """元DBには書かず、取得した全カテゴリ状態をメモリDBで移行して照合する。"""
    from sqlalchemy import create_engine
    from export_coco_categories import export_blueprint
    engine = create_engine('sqlite://')
    try:
        metadata.create_all(engine)
        with engine.begin() as connection:
            connection.exec_driver_sql('PRAGMA foreign_keys=ON')
            for table in metadata.sorted_tables:
                rows = [{c.name: row[c.name] for c in table.columns if not c.computed}
                        for row in snapshot[table.name]]
                if rows:
                    connection.execute(table.insert(), rows)
            before = export_blueprint(connection, new['source']['code'], 2)
            if before not in (expected_blueprint(old), expected_blueprint(new)):
                raise ValueError('現DBが指定した変更前・変更後の定義と一致しません。差分を確認してから再検証してください。')
            migrate(connection, old, new)
            after = verify_result(connection, new)
            migrated = category_snapshot(connection)
            migrate(connection, old, new)
            if category_snapshot(connection) != migrated:
                raise ValueError('移行を再実行するとDB状態が変わります。')
        old_mappings = {r['sourceExternalId']: r['targetKey'] for r in before['mappings']}
        changes = [{'sourceId': r['sourceExternalId'], 'before': old_mappings.get(r['sourceExternalId']), 'after': r['targetKey']}
                   for r in after['mappings'] if old_mappings.get(r['sourceExternalId']) != r['targetKey']]
        old_targets = {r['key']: r for r in before['targetCategories']}
        target_changes = [{'key': r['key'], 'before': old_targets.get(r['key']), 'after': r}
                          for r in after['targetCategories'] if old_targets.get(r['key']) != r]
        report = {'kind': 'category-db-verification-v1', 'status': 'passed',
                  'checkedAt': datetime.now(UTC).isoformat(), 'rehearsalEngine': 'SQLite in memory',
                  'snapshotHash': fingerprint(snapshot), 'previousDataHash': fingerprint(old),
                  'desiredDataHash': fingerprint(new), 'expectedTaxonomyHash': fingerprint(after),
                  'beforeMappings': len(before['mappings']), 'afterMappings': len(after['mappings']),
                  'afterTargets': len(after['targetCategories']), 'mappingChanges': changes,
                  'targetChanges': target_changes, 'parentCategory5Selectable': True,
                  'retiredTargets': [row for key, row in old_targets.items() if key not in {r['key'] for r in after['targetCategories']}],
                  'checks': ['変更前状態の完全一致', 'コピーでの移行', '移行結果の完全一致', '再実行で変更なし']}
        report['planHash'] = fingerprint(report)
        return report
    finally:
        engine.dispose()


def verify_plan(report, snapshot, old, new):
    unsigned = {k: v for k, v in report.items() if k != 'planHash'}
    if (report.get('kind') != 'category-db-verification-v1' or report.get('status') != 'passed'
            or report.get('planHash') != fingerprint(unsigned)
            or report.get('snapshotHash') != fingerprint(snapshot)
            or report.get('previousDataHash') != fingerprint(old)
            or report.get('desiredDataHash') != fingerprint(new)
            or report.get('expectedTaxonomyHash') != fingerprint(expected_blueprint(new))):
        raise ValueError('検証後にDB・定義・検証結果が変更されています。事前検証をやり直してください。')


def database_engine():
    from app.database import build_database_url, build_engine_options
    from sqlalchemy import create_engine
    from sqlalchemy.engine import make_url
    url = make_url(build_database_url())
    if url.drivername != 'mysql+pymysql' or url.database != 'check_annotator':
        raise ValueError('接続先はmysql+pymysql / check_annotatorに限定します。')
    return create_engine(url, **build_engine_options(str(url)))


def database_identity(engine):
    url = engine.url
    return fingerprint({key: getattr(url, key) for key in ('drivername', 'host', 'port', 'database', 'username')})


def migration_code_identity():
    files = ('scripts/update_category_data.py', 'scripts/import_categories.py', 'scripts/export_coco_categories.py',
             'backend/app/db/category_schema.py')
    return fingerprint({name: hashlib.sha256((ROOT / name).read_text(encoding='utf-8').encode('utf-8')).hexdigest() for name in files})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--excel', type=Path, required=True)
    parser.add_argument('--apply', action='store_true', help='ローカル定義をバックアップ後に更新')
    parser.add_argument('--approved-through-100', action='store_true', help='2026-11-29承認の100番までの修正を適用')
    parser.add_argument('--previous-data', type=Path, help='DB移行の比較元JSON（ローカル定義を先に更新した場合）')
    parser.add_argument('--apply-db', action='store_true', help='カテゴリ10テーブルをバックアップ後にDB更新（--apply必須）')
    parser.add_argument('--check-db', action='store_true', help='DBを参照し、コピー上で移行を検証する（元DBには書かない）')
    parser.add_argument('--plan-output', type=Path, help='事前検証結果JSONの保存先（--check-db専用）')
    parser.add_argument('--verified-plan', type=Path, help='反映に必須の事前検証結果JSON')
    parser.add_argument('--expected-data', type=Path, help='ローカル検証済み配布用JSON。DB検証・反映に必須')
    args = parser.parse_args()
    if args.apply_db and not args.apply:
        parser.error('--apply-dbには--applyが必要です。')
    if args.check_db and (args.apply or args.apply_db or args.verified_plan):
        parser.error('--check-dbは反映オプションと併用できません。')
    if bool(args.plan_output) != bool(args.check_db):
        parser.error('--check-dbと--plan-outputは一緒に指定してください。')
    if args.apply_db and not args.verified_plan:
        parser.error('--apply-dbには--check-dbで作成した--verified-planが必要です。')
    if (args.check_db or args.apply_db) and not args.expected_data:
        parser.error('DB検証・反映には検証済み配布用JSONの--expected-dataが必要です。')
    if args.verified_plan and not args.apply_db:
        parser.error('--verified-planは--apply-dbと一緒に指定してください。')
    old = json.loads((ROOT / 'data/categories/categories.json').read_text(encoding='utf-8'))
    previous_db = json.loads(args.previous_data.read_text(encoding='utf-8')) if args.previous_data else old
    importer.validate(previous_db)
    rows = read_excel(args.excel)
    additional = None
    if args.approved_through_100:
        rows, additional = approved_through_100(rows)
    data = merge_bundle(old, rows, additional)
    if args.expected_data:
        expected = json.loads(args.expected_data.read_text(encoding='utf-8'))
        importer.validate(expected)
        if fingerprint(data) != fingerprint(expected):
            raise ValueError('Excelから生成した定義が検証済み配布用JSONと一致しません。')
    print(json.dumps(importer.validate(data), ensure_ascii=False))
    if args.check_db:
        engine = database_engine()
        try:
            with engine.connect().execution_options(isolation_level='REPEATABLE READ') as connection:
                with connection.begin():
                    importer.verify_schema(connection)
                    report = build_verification_plan(category_snapshot(connection), previous_db, data)
            report['databaseIdentityHash'] = database_identity(engine)
            report['migrationCodeHash'] = migration_code_identity()
            report.pop('planHash')
            report['planHash'] = fingerprint(report)
            args.plan_output.parent.mkdir(parents=True, exist_ok=True)
            args.plan_output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            print('事前検証成功。元DB・カテゴリ定義は未変更。結果:', args.plan_output)
        finally:
            engine.dispose()
        return
    if not args.apply:
        print('検証のみ。ファイル・DBは変更していません。')
        return
    directory = ROOT / 'backups' / ('categories-' + datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ'))
    backup_files(directory, args.excel, args.previous_data)
    print('Backup:', directory)
    if args.apply_db:
        report = json.loads(args.verified_plan.read_text(encoding='utf-8'))
        engine = database_engine()
        try:
            if report.get('databaseIdentityHash') != database_identity(engine):
                raise ValueError('検証時とDB接続先が異なります。対象サーバーで事前検証をやり直してください。')
            if report.get('migrationCodeHash') != migration_code_identity():
                raise ValueError('検証後に移行コードが変更されています。事前検証をやり直してください。')
            with engine.connect() as connection:
                if connection.execute(text("SELECT GET_LOCK('check_annotator.categories', 0)")).scalar_one() != 1:
                    raise ValueError('カテゴリ更新ロックを取得できません。')
                connection.commit()
                try:
                    with connection.begin():
                        importer.verify_schema(connection)
                        snapshot = category_snapshot(connection, lock=True)
                        verify_plan(report, snapshot, previous_db, data)
                        backup = directory / 'database.json'
                        backup.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2, default=lambda v: v.isoformat()), encoding='utf-8')
                        (directory / 'database.json.sha256').write_text(hashlib.sha256(backup.read_bytes()).hexdigest(), encoding='ascii')
                        from export_coco_categories import export_blueprint
                        previous = export_blueprint(connection, data['source']['code'], 2)
                        (directory / 'previous-coco-taxonomy-with-parent-notes.json').write_text(json.dumps(previous, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
                        # 注釈導入前の稼働COCOと照合するための旧形式も別途保存。
                        previous = export_blueprint(connection, data['source']['code'], 2, include_parent_notes=False)
                        (directory / 'previous-coco-taxonomy.json').write_text(json.dumps(previous, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
                        migrate(connection, previous_db, data)
                        from export_coco_categories import export_blueprint
                        blueprint = verify_result(connection, data)
                        (directory / 'coco-taxonomy.json').write_text(json.dumps(blueprint, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
                        print('COCO export:', len(blueprint['targetCategories']), 'targets,', len(blueprint['mappings']), 'mappings')
                finally:
                    connection.rollback()
                    connection.execute(text("SELECT RELEASE_LOCK('check_annotator.categories')"))
                    connection.commit()
        finally:
            engine.dispose()
    write_bundle(data)
    print('適用完了。COCOへの同期は別途必要です。')


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(importer.error_message(error), file=sys.stderr)
        sys.exit(1)
