"""COCO同期の事前検証・同一状態に限定した反映・反映後照合。既定は読み取りのみ。"""
import argparse
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys

from bson import json_util
from pymongo import MongoClient
from pymongo.uri_parser import parse_uri


def digest(value):
    return hashlib.sha256(json_util.dumps(value, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()


def load_helper(backend):
    path = backend / 'webserver/util/category_sync.py'
    spec = importlib.util.spec_from_file_location('verified_category_sync', str(path))
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    return helper


def code_digest(path):
    return hashlib.sha256(path.read_text(encoding='utf-8').encode('utf-8')).hexdigest()


def verify_code(backend, manifest):
    files = manifest.get('files')
    if not isinstance(files, dict) or not files or 'webserver/util/category_sync.py' not in files:
        raise ValueError('承認済みCOCOコードのチェックサム一覧が必要です。')
    for relative, expected in files.items():
        path = Path(relative)
        if path.is_absolute() or '..' in path.parts or not (backend / path).is_file():
            raise ValueError('COCOコード一覧のパスが不正です。')
        if code_digest(backend / path) != expected:
            raise ValueError('検証済みCOCOコードと一致しません: ' + relative)


def state(db, dataset_id):
    dataset = db.dataset_model.find_one({'_id': dataset_id})
    if not dataset:
        raise ValueError('対象データセットがありません。')
    if dataset.get('category_sync_lock'):
        raise ValueError('カテゴリ同期ロックが残っています。')
    images = list(db.image_model.find({'dataset_id': dataset_id}).sort('_id'))
    if any(image.get('annotating') for image in images if not image.get('deleted')):
        raise ValueError('編集中の画像があります。編集画面を閉じてください。')
    annotation_hash, count = hashlib.sha256(), 0
    for row in db.annotation_model.find({'$or': [{'dataset_id': dataset_id},
                                               {'image_id': {'$in': [i['_id'] for i in images]}}]}).sort('_id'):
        annotation_hash.update((digest(row) + '\n').encode('ascii'))
        count += 1
    return {'dataset': dataset, 'categories': list(db.category_model.find().sort('_id')),
            'imagesHash': digest(images), 'annotationsHash': annotation_hash.hexdigest(), 'annotationsCount': count}


def make_report(db, helper, data, previous, bindings=None):
    before = state(db, data['datasetId'])
    plan = helper.synchronize(db, data, None, bindings, previous_data=previous)
    active = before['dataset'].get('category_review_catalog')
    if active:
        baseline = previous if active.get('version') == previous['version'] else data
        resolved = helper.plan_sync(db, baseline, bindings, previous if baseline is data else None)
        if resolved['missing'] or resolved['descriptionUpdates']:
            raise ValueError('現在の対応表と実カテゴリの状態が一致しません。')
        expected = expected_catalog(resolved, baseline)
        # 旧カタログには親名称・説明フィールドがない。既存フィールドは完全照合する。
        by_id = {row['id']: row for row in active.get('targetCategories', [])}
        for row in expected['targetCategories']:
            for key in ('parentName', 'description'):
                if key not in by_id.get(row['id'], {}):
                    row.pop(key)
        if (active != expected or before['dataset'].get('category_review_taxonomy_revision') != helper.fingerprint(active)):
            raise ValueError('現在の対応表・対応先・版が期待する変更前状態と一致しません。')
    if state(db, data['datasetId']) != before:
        raise ValueError('事前検証中にDBが変わりました。書き込みを停止して再検証してください。')
    report = {'kind': 'coco-release-verification-v1', 'status': 'passed', 'desiredHash': digest(data),
              'previousHash': digest(previous), 'bindingsHash': digest(bindings), 'beforeHash': digest(before),
              'before': before, 'plan': plan, 'parentCategory5Selectable': True}
    report['reportHash'] = digest(report)
    return report


def expected_catalog(plan, data):
    targets = []
    for key, target in sorted(plan['targets'].items()):
        parent = plan['targets'][target['parentKey']]['name'] if target.get('parentKey') else ''
        targets.append({'id': plan['targetIds'][key], 'name': target['name'], 'aliases': [],
                        'description': target['description'], 'parentName': parent, 'managedKey': key})
    mappings = [{'sourceCategoryId': row['sourceCategoryId'], 'targetCategoryId': plan['targetIds'][row['targetKeys'][0]],
                 'candidateTargetCategoryIds': [plan['targetIds'][key] for key in row['targetKeys']],
                 'requiresChoice': row['requiresChoice']} for row in plan['resolvedMappings']]
    return {'version': data['version'], 'datasetId': data['datasetId'], 'sourceCategories': plan['sources'],
            'targetCategories': targets, 'mappings': mappings, 'managedTaxonomy': data['taxonomy']}


def verify_report(report, data, previous, bindings=None):
    unsigned = {key: value for key, value in report.items() if key != 'reportHash'}
    if (report.get('kind') != 'coco-release-verification-v1' or report.get('status') != 'passed'
            or report.get('reportHash') != digest(unsigned) or report.get('desiredHash') != digest(data)
            or report.get('previousHash') != digest(previous) or report.get('bindingsHash') != digest(bindings)):
        raise ValueError('検証結果または同期データが変更されています。事前検証をやり直してください。')


def verify_after(db, helper, data, previous, report, bindings=None):
    verify_report(report, data, previous, bindings)
    actual = state(db, data['datasetId'])
    before = report['before']
    if any(actual[key] != before[key] for key in ('imagesHash', 'annotationsHash', 'annotationsCount')):
        raise ValueError('既存の画像またはアノテーションが変更されています。サービス再開前に確認してください。')
    plan = helper.plan_sync(db, data, bindings, previous)
    if plan['missing'] or plan['descriptionUpdates']:
        raise ValueError('カテゴリ追加または説明更新が未完了です。')
    categories = {row['_id']: row for row in actual['categories']}
    for old in before['categories']:
        current = copy.deepcopy(categories.get(old['_id']))
        prior = copy.deepcopy(old)
        if current is None:
            raise ValueError('既存カテゴリのIDが失われています。')
        # 同期が変更してよいのは、管理対象の説明文だけ。
        for row in (current, prior):
            marker = (row.get('metadata') or {}).get('check_annotator')
            if isinstance(marker, dict) and marker.get('taxonomy') == data['taxonomy']:
                marker.pop('description', None)
        if current != prior:
            raise ValueError('既存カテゴリのID・名称・状態などが予期せず変更されています。')
    expected_targets = []
    for key, target in sorted(plan['targets'].items()):
        identifier = plan['targetIds'][key]
        parent = plan['targets'][target['parentKey']]['name'] if target.get('parentKey') else ''
        marker = categories[identifier].get('metadata', {}).get('check_annotator', {})
        if marker.get('description') != target['description'] or marker.get('parentName', '') != parent:
            raise ValueError('カテゴリー5の親注釈・説明が一致しません。')
        expected_targets.append({'id': identifier, 'name': target['name'], 'aliases': [],
                                 'description': target['description'], 'parentName': parent, 'managedKey': key})
    expected_mappings = [{'sourceCategoryId': row['sourceCategoryId'], 'targetCategoryId': plan['targetIds'][row['targetKeys'][0]],
                          'candidateTargetCategoryIds': [plan['targetIds'][key] for key in row['targetKeys']],
                          'requiresChoice': row['requiresChoice']} for row in plan['resolvedMappings']]
    expected_catalog = {'version': data['version'], 'datasetId': data['datasetId'], 'sourceCategories': plan['sources'],
                        'targetCategories': expected_targets, 'mappings': expected_mappings, 'managedTaxonomy': data['taxonomy']}
    dataset = actual['dataset']
    if (dataset.get('category_review_catalog') != expected_catalog
            or dataset.get('category_review_taxonomy_revision') != helper.fingerprint(expected_catalog)
            or set(dataset.get('categories', [])) != set(plan['targetIds'].values())):
        raise ValueError('有効カテゴリ・置換対応・親注釈・カタログバージョンが期待値と一致しません。')
    return {'status': 'passed', 'targets': len(expected_targets), 'mappings': len(expected_mappings),
            'annotationsPreserved': actual['annotationsCount'], 'parentCategory5Selectable': True}


def apply_verified(db, helper, data, previous, report, create, bindings=None):
    verify_report(report, data, previous, bindings)
    if digest(state(db, data['datasetId'])) != report['beforeHash']:
        raise ValueError('事前検証後にDB状態が変わりました。反映せず停止します。')
    helper.synchronize(db, data, create, bindings, apply=True, previous_data=previous)
    return verify_after(db, helper, data, previous, report, bindings)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--phase', choices=('before', 'apply', 'after'), default='before')
    parser.add_argument('--backend', type=Path, required=True, help='更新済みCOCOのbackendディレクトリ')
    parser.add_argument('--data', type=Path, required=True)
    parser.add_argument('--previous-data', type=Path, required=True)
    parser.add_argument('--source-bindings', type=Path)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--code-manifest', type=Path, required=True, help='ローカル検証済みバックエンドコードのSHA-256一覧')
    args = parser.parse_args()
    data = json.loads(args.data.read_text(encoding='utf-8'))
    previous = json.loads(args.previous_data.read_text(encoding='utf-8'))
    bindings = json.loads(args.source_bindings.read_text(encoding='utf-8')) if args.source_bindings else None
    manifest = json.loads(args.code_manifest.read_text(encoding='utf-8'))
    verify_code(args.backend, manifest)
    uri = os.environ.get('MONGODB_HOST', '')
    name = parse_uri(uri).get('database') if uri else None
    if not name:
        raise ValueError('MONGODB_HOSTにDB名まで含む接続先を指定してください。')
    parsed = parse_uri(uri)
    identity = digest({key: parsed.get(key) for key in ('nodelist', 'database', 'username')})
    helper = load_helper(args.backend)
    client = MongoClient(uri, serverSelectionTimeoutMS=5000)
    try:
        db = client[name]
        if args.phase == 'before':
            report = make_report(db, helper, data, previous, bindings)
            report['manifestHash'] = digest(manifest)
            report['databaseIdentityHash'] = identity
            report['helperHash'] = code_digest(args.backend / 'webserver/util/category_sync.py')
            report.pop('reportHash')
            report['reportHash'] = digest(report)
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json_util.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
            print(json.dumps({'status': 'passed', 'phase': 'before', 'writes': False, 'plan': report['plan']}, ensure_ascii=False))
            return
        report = json_util.loads(args.report.read_text(encoding='utf-8'))
        if report.get('databaseIdentityHash') != identity:
            raise ValueError('検証時とMongoDB接続先が異なります。対象サーバーで事前検証をやり直してください。')
        if report.get('manifestHash') != digest(manifest):
            raise ValueError('検証後にCOCOコード一覧が変更されています。')
        if report.get('helperHash') != code_digest(args.backend / 'webserver/util/category_sync.py'):
            raise ValueError('検証後にCOCO同期コードが変更されています。')
        if args.phase == 'after':
            result = verify_after(db, helper, data, previous, report, bindings)
        else:
            # 既存CLIと同じ実モデルで作成し、URIを明示して設定ファイルの別DBを使わせない。
            import collections
            import collections.abc
            for alias in ('Mapping', 'MutableMapping', 'Sequence', 'Hashable', 'Iterable'):
                if not hasattr(collections, alias):
                    setattr(collections, alias, getattr(collections.abc, alias))
            sys.path.insert(0, str(args.backend.resolve()))
            from database import CategoryModel, connect_mongo
            connect_mongo(name, host=uri)
            def create(category_name, marker):
                field = CategoryModel._fields['id']
                highest = db.category_model.find_one(sort=[('_id', -1)])
                sequence = field.get_sequence_name() if hasattr(field, 'get_sequence_name') else field.sequence_name or CategoryModel._get_collection_name()
                db[field.collection_name].update_one({'_id': '{}.{}'.format(sequence, field.name)},
                    {'$max': {'next': highest['_id'] if highest else 0}}, upsert=True)
                return CategoryModel.create_managed(category_name, marker).id
            result = apply_verified(db, helper, data, previous, report, create, bindings)
        print(json.dumps(result, ensure_ascii=False))
    finally:
        client.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        # 接続文字列やドライバーの例外詳細は表示しない。
        print(str(error) if isinstance(error, ValueError) else type(error).__name__, file=sys.stderr)
        sys.exit(1)
