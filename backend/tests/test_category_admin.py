from datetime import datetime

import pytest
from app.db.category_schema import (
    metadata, masters, category_sources, source_categories, food_categories, category_replacement_mappings,
)
from app.services.category_export import choices

URL = "/api/admin/categories"
HEADERS = {"X-Category-Admin": "1"}


def login(client, name="admin-user"):
    assert client.post("/api/auth/login", json={"user_name": name, "password": "test1"}).status_code == 200


@pytest.fixture
def catalog(db_session):
    engine = db_session.get_bind()
    metadata.create_all(engine)
    choices.create(engine)
    now = datetime(2026, 1, 1)
    stamp = dict(created_at=now, updated_at=now)
    for i, table in masters.items():
        db_session.execute(table.insert().values(code="a", name=f"階層{i}", **stamp))
    db_session.execute(category_sources.insert().values(code="original-food-256-v1", name="旧", version="1", **stamp))
    db_session.execute(source_categories.insert().values(category_source_id=1, external_category_id=10, name="旧A", **stamp))
    db_session.execute(food_categories.insert().values(code="f", **{f"category{i}_id": 1 for i in masters}, **stamp))
    db_session.execute(category_replacement_mappings.insert().values(source_category_id=1, food_category_id=1,
                                                                   target_level=5, **stamp))
    db_session.commit()
    yield
    choices.drop(engine)
    metadata.drop_all(engine)


def test_create_path_is_atomic(client, catalog):
    login(client)
    original = client.get(URL).json()

    def post(state, steps):
        return client.post(URL, headers=HEADERS, json=dict(
            revision=state["revision"], kind="create_path", steps=steps))

    prefix = [dict(key=k) for k in original["paths"][0]["keys"][:3]]
    steps = prefix + [dict(name="新しい分類"), dict(name="新しい親", description="説明")]
    for invalid in [steps[:4], steps + [dict(key="6:a")], steps + [dict(name="階層6")],
                    steps + [dict(key="5:a")]]:
        assert post(original, invalid).status_code == 400
        assert client.get(URL).json() == original
    saved = post(original, steps).json()
    assert len(saved["nodes"]) == len(original["nodes"]) + 2
    assert len(saved["paths"][-1]["keys"]) == 5
    assert post(original, steps).status_code == 409
    existing = [dict(key=k) for k in saved["paths"][-1]["keys"]]
    assert post(saved, existing).status_code == 400
    final = post(saved, existing + [dict(name="新しい子")]).json()
    assert final["paths"][-1]["keys"] == saved["paths"][-1]["keys"] + [final["nodes"][-1]["key"]]
    assert final["sources"] == original["sources"]


def test_update_path_keeps_identity_and_mapped_target(client, catalog):
    login(client)
    data = client.get(URL).json()
    steps = [dict(key=k) for k in data["paths"][0]["keys"]]

    def update(payload):
        return client.post(URL, headers=HEADERS, json=dict(
            revision=data["revision"], kind="update_path", id=1, steps=payload))

    renamed = dict(key="6:a", name="新しい名称", description="新しい説明")
    assert update(steps[:4] + [dict(name="新親"), renamed]).status_code == 400
    assert client.get(URL).json() == data
    data = update([dict(name="新しい上位")] + steps[1:5] + [renamed]).json()
    assert len(data["paths"]) == 1
    assert data["paths"][0]["id"] == 1
    assert data["paths"][0]["keys"][0] != "1:a"
    assert data["nodes"][-1]["name"] == "新しい名称"
    assert data["nodes"][-1]["description"] == "新しい説明"
    data = client.post(URL, headers=HEADERS, json=dict(
        revision=data["revision"], kind="create_path", steps=steps[:5])).json()
    changed = update(steps[:4] + [dict(name="新親"), steps[5]]).json()
    assert changed["paths"][0]["keys"][4] != "5:a"
    assert changed["sources"] == data["sources"]
    assert changed["sources"][0]["targets"] == ["5:a"]


def test_admin_only(client):
    assert client.get(URL).status_code == 401
    login(client, "takahashi")
    assert client.get(URL).status_code == 403
    assert client.post(URL, headers=HEADERS, json={"revision": "x", "kind": "preview"}).status_code == 403


def test_edit_and_publish(client, catalog, monkeypatch):
    login(client)
    data = client.get(URL).json()
    original = data["revision"]

    def post(kind, **args):
        return client.post(URL, headers=HEADERS, json=dict(kind=kind, revision=data["revision"], **args))

    assert post("node", level=5, name="階層5").status_code == 400
    data = post("node", level=1, name="上位", key="1:a").json()
    assert data["nodes"][0]["name"] == "上位"
    assert client.post(URL, headers=HEADERS, json=dict(kind="preview", revision=original)).status_code == 409
    data = post("node", level=6, name="新規").json()
    key = data["nodes"][-1]["key"]
    assert post("mapping", id=1, keys=[key]).status_code == 400
    data = post("path", keys=data["paths"][0]["keys"][:5] + [key]).json()
    assert len(data["paths"]) == 2
    data = post("mapping", id=1, keys=[key, "5:a"]).json()
    assert data["sources"][0]["targets"] == [key, "5:a"]
    assert post("publish").status_code == 409
    called = []

    def publish(state, blueprint, confirmation):
        assert blueprint["mappings"][0]["candidateTargetKeys"] == [key, "5:a"]
        called.append(confirmation)
        return {"applied": True} if confirmation else {"confirmation": "token", "changes": []}

    monkeypatch.setattr("app.api.routers.category_admin.publish", publish)
    assert post("preview", confirmation="unexpected").json()["confirmation"] == "token"
    assert post("publish", confirmation="token").json()["applied"]
    assert called == ["", "token"]
