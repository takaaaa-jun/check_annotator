"""Admin edits are committed in MySQL. Publication always re-reads the saved state."""
import hashlib
import json
import os
from datetime import UTC, datetime
from uuid import uuid4

import httpx
from sqlalchemy import inspect, select

from app.db.category_schema import (
    masters, food_categories as foods, category_sources, source_categories as sources,
    category_replacement_mappings as mappings,
)
from app.services.category_export import choices, export_blueprint

SOURCE = "original-food-256-v1"


class Conflict(ValueError):
    pass


def active(db, table):
    return db.execute(select(table).where(table.c.deleted_at.is_(None))
                      .order_by(*table.primary_key.columns)).mappings().all()


def read(db, lock=False):
    if not inspect(db.connection()).has_table(choices.name):
        raise ValueError("カテゴリ管理用の sql/007_category_choices.sql を適用してください。")
    query = select(category_sources).where(category_sources.c.code == SOURCE,
                                         category_sources.c.deleted_at.is_(None))
    source = db.execute(query.with_for_update() if lock else query).mappings().one_or_none()
    if not source:
        raise ValueError("元分類が登録されていません。")
    dataset = int(os.getenv("CATEGORY_REVIEW_DATASET_ID") or 0)
    blueprint = export_blueprint(db.connection(), SOURCE, dataset or 1,
                                 os.getenv("CATEGORY_DATASET_NAME") or "food_detection")
    nodes = [dict(level=i, id=r[f"category{i}_id"], key=f"{i}:{r['code']}",
                  name=r["name"], description=r["description"] or "")
             for i, table in masters.items() for r in active(db, table)]
    keys = {(r["level"], r["id"]): r["key"] for r in nodes}
    paths = [dict(id=r["food_category_id"], keys=[
        keys[i, r[f"category{i}_id"]] for i in masters if r[f"category{i}_id"] is not None
    ]) for r in active(db, foods)]
    targets = {m["sourceExternalId"]: m.get("candidateTargetKeys", [m["targetKey"]])
               for m in blueprint["mappings"]}
    source_rows = [dict(id=r["source_category_id"], number=r["external_category_id"],
                        name=r["name"], targets=targets.get(r["external_category_id"], []))
                   for r in active(db, sources) if r["category_source_id"] == source["category_source_id"]]
    state = dict(nodes=nodes, paths=paths, sources=source_rows, dataset=dataset,
                 datasetName=blueprint["datasetName"], configured=bool(dataset and len(os.getenv("CATEGORY_PUBLISH_TOKEN", "")) >= 32))
    state["revision"] = hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()
    return state, blueprint


def resolve_path_keys(db, nodes, steps, stamp, original):
    """Resolve a draft inside the caller's locked transaction. Never commit a partial path."""
    if len(steps) not in (5, 6):
        raise ValueError("カテゴリー1〜5は必須です。")
    keys = []
    for level, step in enumerate(steps, 1):
        key = getattr(step, "key", None)
        if key:
            if nodes.get(key, {}).get("level") != level:
                raise ValueError(f"カテゴリー{level}の選択を確認してください。")
            keys.append(key)
            if not hasattr(step, "name"):
                continue
            if key not in original:
                raise ValueError("この経路に含まれるカテゴリのみ編集できます。")
        name = step.name.strip()
        if not name or any(n["level"] == level and n["key"] != key and n["name"].casefold() == name.casefold()
                           for n in nodes.values()):
            raise ValueError(f"カテゴリー{level}の名称が空欄または登録済みです。")
        if key:
            table = masters[level]
            db.execute(table.update().where(table.c[f"category{level}_id"] == nodes[key]["id"])
                       .values(name=name, description=step.description.strip(), updated_at=stamp["updated_at"]))
            continue
        code = "admin-" + uuid4().hex
        result = db.execute(masters[level].insert().values(
            code=code, name=name, description=step.description.strip(), **stamp))
        key = f"{level}:{code}"
        nodes[key] = dict(key=key, id=result.inserted_primary_key[0], level=level, name=name)
        keys.append(key)
    return keys


def save(db, state, edit):
    now = datetime.now(UTC).replace(tzinfo=None)
    stamp = dict(updated_at=now, created_at=now)
    nodes = {r["key"]: r for r in state["nodes"]}
    paths = {r["id"]: r["keys"] for r in state["paths"]}
    # Materialize legacy implicit choices before edits to labels change their meaning.
    existing = {r["source_category_id"]: r for r in active(db, mappings)}
    explicit = set(db.scalars(select(choices.c.mapping_id)))
    for row in state["sources"]:
        if row["number"] == 96 and row["targets"]:
            mid = existing[row["id"]]["mapping_id"]
            if mid not in explicit:
                db.execute(choices.insert().values(mapping_id=mid, target_keys=row["targets"]))

    if edit.kind == "node":
        name = edit.name.strip()
        if not name or any(r["level"] == edit.level and r["key"] != edit.key
                           and r["name"].casefold() == name.casefold() for r in nodes.values()):
            raise ValueError("同じ階層の重複や空欄を避けて名称を入力してください。")
        table = masters[edit.level]
        values = dict(name=name, description=edit.description.strip())
        if edit.key:
            if edit.key not in nodes or nodes[edit.key]["level"] != edit.level:
                raise ValueError("対象の階層が一致しません。")
            db.execute(table.update().where(table.c.code == edit.key.split(":", 1)[1])
                       .values(**values, updated_at=now))
        else:
            db.execute(table.insert().values(code="admin-" + uuid4().hex, **values, **stamp))
    elif edit.kind in ("path", "create_path", "update_path"):
        keys = edit.keys
        if edit.kind != "path":
            if keys or (edit.kind == "create_path" and edit.id is not None) or (
                    edit.kind == "update_path" and edit.id not in paths):
                raise ValueError("変更対象の経路を確認してください。")
            keys = resolve_path_keys(db, nodes, edit.steps, stamp, paths.get(edit.id, []))
        if len(keys) not in (5, 6) or any(nodes.get(key, {}).get("level") != i
                                          for i, key in enumerate(keys, 1)):
            raise ValueError("第1〜5階層は必須です。階層を順番に選んでください。")
        if any(v == keys and k != edit.id for k, v in paths.items()):
            raise ValueError("この分類経路は登録済みです。")
        if len(keys) == 6 and any(pid != edit.id and len(p) == 6 and p[5] == keys[5] and p[4] != keys[4]
                                  for pid, p in paths.items()):
            raise ValueError("カテゴリー6に別の親が登録されています。")
        values = {f"category{i}_id": nodes[key]["id"] for i, key in enumerate(keys, 1)}
        values.setdefault("category6_id", None)
        if edit.id:
            if edit.id not in paths or (edit.kind == "path" and paths[edit.id][4:] != keys[4:]):
                raise ValueError("登録済み経路の第5・6階層を変える場合は経路を追加し、元カテゴリの対応を変更してください。")
            # COCO cannot remove a published key. Keep mappings on the same
            # target even if another path now represents that target.
            for level, old in enumerate(paths[edit.id][4:], 5):
                if old in keys:
                    continue
                other = next((pid for pid, p in paths.items() if pid != edit.id and old in p), None)
                if other is None:
                    raise ValueError(f"カテゴリー{level}の最後の経路です。名称を変更するか、複製してください。")
                db.execute(mappings.update().where(mappings.c.food_category_id == edit.id,
                                                   mappings.c.target_level == level,
                                                   mappings.c.deleted_at.is_(None))
                           .values(food_category_id=other, updated_at=now))
            db.execute(foods.update().where(foods.c.food_category_id == edit.id).values(**values, updated_at=now))
        else:
            db.execute(foods.insert().values(code="admin-" + uuid4().hex, **values, **stamp))
    else:
        if not any(r["id"] == edit.id for r in state["sources"]):
            raise ValueError("元カテゴリが見つかりません。")
        valid = {key: pid for pid, path in paths.items() for key in path[4:]}
        if len(set(edit.keys)) != len(edit.keys) or not set(edit.keys).issubset(valid):
            raise ValueError("候補には経路に含まれる第5・6階層を重複なく指定してください。")
        if edit.id in existing:
            db.execute(mappings.update().where(mappings.c.mapping_id == existing[edit.id]["mapping_id"])
                       .values(deleted_at=now, updated_at=now))
        if edit.keys:
            key = edit.keys[0]
            mid = db.execute(mappings.insert().values(source_category_id=edit.id, food_category_id=valid[key],
                             target_level=nodes[key]["level"], **stamp)).inserted_primary_key[0]
            db.execute(choices.insert().values(mapping_id=mid, target_keys=edit.keys))
    return read(db)[0]


def publish(state, blueprint, confirmation):
    if not state["configured"]:
        raise ValueError("COCO連携用のデータセットIDと共通トークンを設定してください。")
    try:
        with httpx.Client(timeout=45, trust_env=False) as client:
            result = client.post("http://coco-annotator-backend:8000/api/category-review/admin-publish",
                                 headers={"Authorization": "Bearer " + os.environ["CATEGORY_PUBLISH_TOKEN"]},
                                 json={"blueprint": blueprint, "confirmation": confirmation})
        if result.status_code == 409:
            raise Conflict(result.json()["message"])
        if result.status_code in (401, 403):
            raise ValueError("COCO連携用トークンの設定を確認してください。")
        result.raise_for_status()
        return result.json()
    except (httpx.HTTPError, json.JSONDecodeError) as exc:
        raise Conflict("COCOの応答を確認できません。反映状況を再確認してください。") from exc
