import hashlib
import json
from sqlalchemy import select, inspect, Table, Column, Integer, JSON, MetaData
from app.db.category_schema import (category_sources, source_categories, masters,
    food_categories, category_replacement_mappings)

choices = Table('category_mapping_choices', MetaData(), Column('mapping_id', Integer, primary_key=True), Column('target_keys', JSON, nullable=False))

def export_blueprint(connection, source_code, dataset_id, dataset_name='food_detection', *, include_parent_notes=True,
                     include_explicit_choices=True):
    if type(dataset_id) is not int or dataset_id <= 0:
        raise ValueError('dataset-idは正の整数が必要です。')
    source = connection.execute(select(category_sources).where(
        category_sources.c.code == source_code, category_sources.c.deleted_at.is_(None))).mappings().one()
    sources = list(connection.execute(select(source_categories).where(
        source_categories.c.category_source_id == source['category_source_id'],
        source_categories.c.deleted_at.is_(None)).order_by(source_categories.c.external_category_id)).mappings())
    source_by_id = {row['source_category_id']: row for row in sources}
    foods = list(connection.execute(select(food_categories).where(food_categories.c.deleted_at.is_(None))).mappings())
    master_rows = {i: {row[f'category{i}_id']: row for row in connection.execute(
        select(masters[i]).where(masters[i].c.deleted_at.is_(None))).mappings()} for i in range(1, 7)}
    targets, food_by_id = {}, {}
    for food in foods:
        for i in range(1, 7):
            identifier = food[f'category{i}_id']
            if identifier is None and i == 6:
                continue
            if identifier not in master_rows[i]:
                raise ValueError('有効な分類が削除済みマスタを参照しています。')
            if i < 5:
                continue
            row = master_rows[i][identifier]
            key = f"{i}:{row['code']}"
            parent = f"5:{master_rows[5][food['category5_id']]['code']}" if i == 6 else None
            target = {'key': key, 'name': row['name'], 'description': row['description'] or '', 'parentKey': parent}
            if i == 6 and include_parent_notes:
                note = '上位カテゴリー5：' + master_rows[5][food['category5_id']]['name']
                target['description'] = '\n'.join(filter(None, (target['description'], note)))
            if key in targets and targets[key] != target:
                raise ValueError('同一category6に複数の親があります。COCO向け分類を確定してください。')
            targets[key] = target
        food_by_id[food['food_category_id']] = food
    mappings = []
    overrides = {}
    if include_explicit_choices and inspect(connection).has_table(choices.name):
        overrides = dict(connection.execute(select(choices)).all())
    explicit = set()
    for row in connection.execute(select(category_replacement_mappings).where(
            category_replacement_mappings.c.deleted_at.is_(None),
            category_replacement_mappings.c.source_category_id.in_(list(source_by_id)))).mappings():
        food = food_by_id.get(row['food_category_id'])
        level = row['target_level']
        if food is None or level not in (5, 6) or food[f'category{level}_id'] is None:
            raise ValueError('置換対応の分類または対象階層が無効です。')
        target = master_rows[level][food[f'category{level}_id']]
        mappings.append({'sourceExternalId': source_by_id[row['source_category_id']]['external_category_id'],
                         'targetKey': f"{level}:{target['code']}"})
        keys = overrides.get(row['mapping_id'])
        if keys is not None:
            if (not keys or keys[0] != mappings[-1]['targetKey'] or len(set(keys)) != len(keys)
                    or not set(keys).issubset(targets)):
                raise ValueError('保存済みの候補と分類経路が一致しません。')
            explicit.add(mappings[-1]['sourceExternalId'])
            if len(keys) > 1:
                mappings[-1].update(candidateTargetKeys=keys, requiresChoice=True)
    # A split dish has a category6 primary in SQL, plus an explicit child choice
    # for each box. Keep legacy category5 exports unchanged until SQL is migrated.
    if include_explicit_choices and source_code == 'original-food-256-v1':
        for mapping in mappings:
            if mapping['sourceExternalId'] != 96 or 96 in explicit:
                continue
            primary = targets[mapping['targetKey']]
            if primary['parentKey'] is None:
                if primary['name'] != 'つけ麺':
                    raise ValueError('96番の分類グループがつけ麺と一致しません。')
                continue
            parent = targets[primary['parentKey']]
            if primary['name'] != '中華麺' or parent['name'] != 'つけ麺':
                raise ValueError('96番の分類グループがつけ麺と一致しません。')
            children = {row['name']: row['key'] for row in targets.values()
                        if row['parentKey'] == parent['key']}
            if set(children) != {'中華麺', 'つけ汁'}:
                raise ValueError('96番には中華麺とつけ汁の2候補が必要です。')
            mapping.update(targetKey=children['中華麺'],
                           candidateTargetKeys=[children['中華麺'], children['つけ汁']], requiresChoice=True)
    if not targets or not mappings:
        raise ValueError('新カテゴリまたは置換対応が空です。')
    data = {'schemaVersion': 1, 'taxonomy': 'check-annotator', 'datasetId': dataset_id, 'datasetName': dataset_name,
            'source': {'code': source['code'], 'version': source['version']},
            'sourceCategories': [{'externalId': row['external_category_id'], 'name': row['name']} for row in sources],
            'targetCategories': sorted(targets.values(), key=lambda row: row['key']),
            'mappings': sorted(mappings, key=lambda row: row['sourceExternalId'])}
    data['version'] = hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True,
                                               separators=(',', ':')).encode('utf-8')).hexdigest()
    return data
