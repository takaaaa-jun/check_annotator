# Check Annotator と COCO Annotator の連携仕様

## 1. 結論

Check Annotator（以下 Check）は「誰がどの画像を確認し、どう判断したか」を管理する。COCO Annotator（以下 COCO）は「画像のどこに何を付与したか」を管理する。両者をつなぐのは **画像 ID** である。

タスク一覧の「カテゴリ確認」で置換すると、操作画面は Check でも、書き込み先は COCO の MongoDB になる。逆に、Check で「完了」にしても COCO の注釈は保存されない。**注釈の保存と作業完了は別々に確認する必要がある。**

| 操作 | 呼び出す処理 | 永続化先 |
|---|---|---|
| グループを開く、担当を割り当てる | Check のユーザー・管理 API | MySQL の groups、tasks など |
| 状態を変える、コメント・返信を書く | Check のタスク API | MySQL の tasks、comments |
| 行内でカテゴリを確認 | ブラウザから COCO の category-review API | 参照のみ |
| 確認ダイアログで矩形を1件置換 | 同 API の PUT | MongoDB の注釈、画像 |
| 画像を開いて矩形を描画・保存 | COCO 編集画面の annotator API など | MongoDB の注釈、画像など |
| 分類体系を配布 | Check で JSON 出力 → COCO で検証・適用 | MongoDB のカテゴリ、データセット |

## 2. 調査対象と根拠

SSH 先の Git 管理対象を基準にした静的調査。両方とも調査時に追跡ファイルの変更はなく、調査対象ディレクトリで Git の除外対象を除く未追跡ファイルも検出されなかった。

| 略称 | SSH 先 | HEAD |
|---|---|---|
| Check | `/srv/check_annotator` | `ae097991f45f8ae6372cd8efd2627aea0995100b` |
| COCO | `/srv/coco-annotator` | `d86bf272ea12af942292243a7edb9b492e5ae0fb` |

Check は手元の `9837fd1` と backend・frontend・sql・scripts の Git ツリーが一致。COCO は手元の `72dbbf5` と SSH 先の backend・client の差分が `backend/webserver/util/category_sync.py`、`backend/tests/test_category_sync.py`、`client/src/components/annotator/Category.vue` の3ファイル。同期の候補検証・出力箇所は SSH 先で直接確認した。後者2ファイルの変更内容の詳細は未確認。一致する実装は手元のソースを読んだ。両方の標準・共通・本番 Compose と COCO の deploy も一致。

以下のパスは各リポジトリのルートからの相対パス。画面は実装から読み取った動作を示す。実際のブラウザ、稼働コンテナの版、外部 gateway の実設定、環境変数、DB レコード、画像ファイル、適用済みの分類版は未確認。例示する ID とデータは架空である。

## 3. 接続構成と認証

```mermaid
flowchart LR
    T["Check タスク一覧"] -->|状態・コメント・担当| A["Check API / FastAPI"]
    A --> M[("MySQL")]
    T -->|画像 ID で別タブを開く| E["COCO 編集画面"]
    T -->|行内確認・置換| R["COCO category-review API"]
    E --> S["COCO annotator API"]
    R --> D[("MongoDB")]
    S --> D
    M -->|分類マスタを読み出す| X["export_coco_categories.py"]
    X -->|JSON を受け渡す| Y["sync_categories.py"]
    Y -->|適用時| D
```

図では共通 gateway を省略した。本番 Compose は両アプリを `shared-gateway-net` に接続する。Check 画面の既定パスは `/check_annotator`、COCO は `/coco-annotator/`。アンダースコアとハイフンに注意。COCO の配布用 Nginx 設定では `/coco-annotator/api/…` を `/api/…` に書き換えて backend の 8000 番へ渡し、画面は frontend の 80 番へ渡す。

- Check はログイン時に `access_token` Cookie を設定する。タスク状態の更新には有効な担当者または管理者であることが必要。
- COCO は `coco_annotator_session` を使用し、Compose の Cookie パスは `/coco-annotator/`。カテゴリ確認には COCO 側の画像・データセットへのアクセス権、置換には編集権限も必要。
- Check のブラウザコードが同一オリジンへの相対 URL と `credentials: "same-origin"` を使う。Check の API が COCO に代理ログインする経路はない。Check の管理者権限だけでは COCO の編集権限を判定できない。

参照先は両リポジトリの `compose.yaml`、Check の `frontend/src/lib/api/client.ts`、`backend/app/api/routers/auth.py`、COCO の `deploy/coco-annotator.conf`、`backend/config/config.py`。

## 4. 画面から追う操作

### 4.1 Check の画面

以下の URL は `/check_annotator` 配下。

| パス | 操作と連携 |
|---|---|
| `/login` | Check にログイン |
| `/mypage/{user_id}/groups` | ユーザーのグループ一覧を取得 |
| `/mypage/{user_id}/groups/{group_id}` | タスクごとに画像 ID、状態、コメント、COCO 編集リンク、カテゴリ確認を扱う |
| `/categories` | 単独のカテゴリ確認。初期状態はテストモード。実データに切り替えると画像 ID を指定可能 |
| `/admin`、`/replies` | Check 内の管理、返信確認。COCO の権限管理とは独立 |

行内の「カテゴリ確認」は対象行の下に `CategoryWorkbench` を展開し、`imageId={task.image_id}` と `embedded` を渡す。行内は実データ固定。単独ページのテスト操作は画面内に限定される。実データ取得に失敗しても仮データには切り替わらない。

### 4.2 画像を開いて COCO で編集

タスク一覧のリンクは次の形で、名前付きタブ `coco-annotator` を再利用する。

```text
/coco-annotator/?image=4001#/annotate/4001
```

COCO の `Annotator.vue` が `GET /coco-annotator/api/annotator/data/4001` で画像、データセット、カテゴリと注釈、権限、設定を読み込む。既存注釈のカテゴリも表示対象に含める。保存時は `POST /coco-annotator/api/annotator/data` に `image`、`dataset`、`categories` などを送る。応答の画像リビジョンを次の保存に利用する。

Check の `adapter.ts` には `dataset_id`、`category_id`、`tool=bbox` を渡す `editorUrl()` もある。COCO には受け取ったカテゴリを選択して描画開始を促す処理がある。ただし、Check でこの関数を呼ぶ箇所はテストのみ。通常のタスク行から送るのは画像 ID だけで、候補を選んだだけで矩形は作成されない。

### 4.3 行内で確認・置換

実データ画面は、画像本体を別経路の `GET /coco-annotator/api/image/{imageId}` で取得する。画像の幅・高さを SVG の座標系に使い、注釈の bbox と番号を重ねる。一覧で番号を押すと対象の枠が青、他の枠が橙になる。画像だけ表示されない場合は、確認 API の JSON と画像取得の応答を分けて確認する。画像取得の実装は COCO の `backend/webserver/api/images.py` にある。

```mermaid
sequenceDiagram
    participant U as 確認者
    participant B as Check 画面
    participant C as COCO API
    participant D as MongoDB
    U->>B: カテゴリ確認
    par 対応表
        B->>C: GET /catalog
    and 画像
        B->>C: GET /images/4001
    end
    C->>D: 権限・分類・保存済み注釈を照会
    C-->>B: 対応表と画像情報を個別に返す
    U->>B: 候補選択・1件の置換を確認
    B->>C: PUT /annotations/701/category
    C->>D: 画像ロック・版照合・条件付き更新
    C-->>B: 更新後の矩形または競合応答
```

- 対応表と画像は並行取得する。画像だけ取得できれば警告付きで参照可能。両方取得できても datasetId が違えば中止する。
- 実データ表示中は画面復帰、表示状態の変化、5秒間隔、手動の再読み込みで保存結果を確認する。確認ダイアログ中は自動更新を控える。変更通知は前回との比較で追加とカテゴリ変更を検出する。削除、座標だけの変更、未保存の編集は通知対象外。
- 選択候補は矩形の版と対応表の版に結び付く。確定時に1件だけ送信し、成功時は戻り値で該当行を差し替える。409 では確認と画像表示を解除する。

根拠は Check の `frontend/app/`、`frontend/src/features/tasks/task-table.tsx`、`frontend/src/features/categories/{category-workbench.tsx,adapter.ts,changes.ts,catalog.ts}`、COCO の `client/src/views/Annotator.vue`、`client/src/libs/category-review.js`、`backend/webserver/api/annotator.py`。

## 5. API とデータ構造

### 5.1 Check 内部の API

以下は `/check_annotator/api` 配下。JSON は主に snake_case。

| メソッドとパス | 入出力 |
|---|---|
| GET `/users/{user_id}/groups` | 担当グループ一覧 |
| GET `/users/{user_id}/groups/{group_id}/tasks` | `group`、`tasks[]`、`pagination`。各タスクは task_id、image_id、state_id、state_name、updated_at |
| PATCH `/tasks/{task_id}/state` | `{"state_id":2}` → タスク・グループ・画像 ID、更新後の状態と時刻 |
| GET / POST `/tasks/{task_id}/comments` | ページ単位の取得、または `{"content":"確認しました","parent_id":null}`。返信では親コメント ID を渡す |

根拠は `frontend/src/lib/api/{users,tasks}.ts`、`backend/app/schemas/task.py`、`backend/app/services/task_state_service.py`。

### 5.2 COCO のカテゴリ確認 API

共通パスは `/coco-annotator/api/category-review`。以下は同じ1件を追うための簡略例。版の文字列は短縮表示で、実際の PUT では GET が返した値をそのまま使う。

**GET /catalog** は実際の COCO カテゴリ ID に解決済みの対応表を返す。

```json
{
  "datasetId": 2,
  "version": "catalogHash:contentHash",
  "sourceCategories": [{"id": 41, "name": "つけ麺", "aliases": [], "externalIds": [96]}],
  "targetCategories": [
    {"id": 501, "name": "中華麺", "aliases": []},
    {"id": 502, "name": "つけ汁", "aliases": []}
  ],
  "mappings": [{
    "sourceCategoryId": 41, "targetCategoryId": 501,
    "candidateTargetCategoryIds": [501, 502], "requiresChoice": true
  }]
}
```

**GET /images/4001** は画像情報と保存済みの注釈を返す。画像バイナリは含まない。

```json
{
  "datasetId": 2, "imageId": 4001, "fileName": "example.jpg",
  "width": 1280, "height": 720,
  "categories": [{"id": 41, "name": "つけ麺", "aliases": []}],
  "boxes": [{
    "id": 701, "imageId": 4001, "categoryId": 41, "originalCategoryId": 41,
    "bbox": [100, 80, 220, 160], "isBox": true, "revision": "beforeHash"
  }]
}
```

`bbox` は左上 x、左上 y、幅、高さ。削除済みを除き、有限な数値4個と正の幅・高さを持つ注釈を返す。ポリゴン等も外接矩形を持てば一覧に入り得る。置換にはさらに `isbbox == true` が必要。

**PUT /annotations/701/category** で「つけ汁」を選んだ例。JSON と `X-Category-Review: 1` を送り、Origin があればホストも検査する。

```json
{
  "datasetId": 2, "imageId": 4001, "annotationId": 701,
  "expectedCategoryId": 41, "expectedRevision": "beforeHash",
  "targetCategoryId": 502, "catalogVersion": "catalogHash:contentHash",
  "choiceConfirmed": true
}
```

成功応答は画像全体ではなく更新後の1件。

```json
{
  "id": 701, "imageId": 4001, "categoryId": 502, "originalCategoryId": 41,
  "bbox": [100, 80, 220, 160], "isBox": true, "revision": "afterHash"
}
```

URL と本文の注釈 ID、画像の所属、対応表の版、現在のカテゴリと注釈の版、許可された候補を照合する。複数候補では `choiceConfirmed: true` が必要。現在 ID が元 ID から変わっている場合、この API での再置換は拒否される。

根拠は Check の `frontend/src/features/categories/types.ts` と `adapter.ts`、COCO の `backend/webserver/api/category_review.py` と `backend/webserver/util/category_review.py`。

## 6. データベースの関係

### 6.1 MySQL の業務テーブル

```mermaid
erDiagram
    roles ||--o{ users : role_id
    users o|--o{ groups : user_id
    groups o|--o{ tasks : group_id
    states ||--o{ tasks : state_id
    tasks ||--o{ comments : task_id
    users ||--o{ comments : user_id
    comments o|--o{ comments : parent_id
```

担当者は `tasks.group_id → groups.user_id → users.user_id` と辿る。タスクのグループ、グループの担当者は NULL を許す。状態の初期データは 1「未着手」、2「完了」、3「付与予定ラベル」、4「コメント」。コメント本文は `comments.content`、返信先は `parent_id`。コメントはタスク単位で、個別の矩形を外部キーで参照しない。

**tasks.image_id に UNIQUE 制約はない。** 同じ画像を複数タスクが参照できる。その場合、COCO の保存結果は共通だが、状態やコメントは task_id ごとに独立する。tasks は dataset_id を持たず、COCO 側の画像存在やデータセット所属を MySQL の外部キーでは保証できない。

### 6.2 MySQL の分類テーブル

| テーブル | 役割 |
|---|---|
| `category1_master` ～ `category6_master` | 各階層のコード・名称・説明。階層ごとに code が一意 |
| `food_categories` | 各階層の ID を束ねた分類経路。第6階層は省略可能 |
| `category_sources` → `source_categories` | 元の分類体系と版、元カテゴリ。分類体系と external_category_id の組が一意 |
| `category_replacement_mappings` | source_category_id から food_category_id と target_level を指定。有効な代表対応は元カテゴリごとに1件 |

根拠は Check の `sql/001_create_users.sql`、`sql/003_create_groups_tasks.sql`、`sql/004_create_comments.sql`、`sql/005_seed_states.sql`、`sql/006_create_categories.sql`、`backend/app/models/`。

### 6.3 MongoDB と画像ファイル

| モデル | 主なフィールドと役割 |
|---|---|
| DatasetModel | `_id`、有効なカテゴリ ID 群 `categories`、対応表 `category_review_catalog`、分類版 `category_review_taxonomy_revision`、同期ロック |
| ImageModel | `_id`、`dataset_id`、`file_name`、幅・高さ、使用中の `category_ids`、画像の版と書き込みロック |
| AnnotationModel | `_id`、`image_id`、`category_id`、`bbox`、`isbbox`、`segmentation`、`metadata`、`deleted` |
| CategoryModel | `_id`、`name`、表示属性、削除状態。実際に注釈から参照されるカテゴリ |

Compose 上の画像はホストの `./datasets` を `/datasets` にマウントする。MongoDB は名前付きボリューム `coco-annotator_mongodb_data` を `/data/db` にマウントする。リポジトリ直下の db ディレクトリだけでは稼働 DB を特定できない。

| 例 | ID の意味と参照先 |
|---|---|
| 4001 | MySQL tasks.image_id → COCO ImageModel._id → AnnotationModel.image_id |
| 2 | ImageModel.dataset_id → DatasetModel._id。対応表の datasetId と比較 |
| 701 | AnnotationModel._id → 画面の boxes[].id → PUT の annotationId |
| 96 | 元分類の external_category_id。COCO の元カテゴリは対応表の externalIds で探す |
| 41 → 502 | COCO 内の実カテゴリ ID。置換前後の AnnotationModel.category_id |

根拠は COCO の `backend/database/{datasets,images,annotations,categories}.py`、`compose.yaml`。

## 7. 分類マスタを COCO に渡す処理

1. Check の `scripts/export_coco_categories.py` が MySQL から有効な分類を読み出す。第5・第6階層から `5:<code>`、`6:<code>` の管理キーを作り、第6階層に親の `parentKey` を持たせる。
2. JSON の `sourceCategories[].externalId`、`targetCategories[].key`、`mappings[].sourceExternalId` と `targetKey` で対応付ける。ほかに schemaVersion、taxonomy、datasetId、datasetName、source、内容から計算した version を含む。
3. COCO の `backend/scripts/sync_categories.py` が JSON を読む。既定はプレビューで、適用は `--apply` 指定時。明示的な元 ID 対応には `--source-bindings`、旧版の照合には `--previous-data` を使う。画面表示のたびに MySQL を読み直す仕組みではない。
4. `backend/webserver/util/category_sync.py` が元 ID と名称を照合する。明示指定がなく ID が一致しない場合は、名称や空白正規化後の名称で一意に解決できるか調べる。複数の外部 ID が同じ実カテゴリに対応する場合は externalIds にまとめる。
5. 適用時はデータセットをロックし、管理カテゴリを検証・作成する。キーを COCO 実 ID に変換し、候補配列を `candidateTargetCategoryIds` として保存する。データセットの有効カテゴリ、対応表、分類版を更新する。**既存の全矩形を自動置換する処理は含まれない。**

### 元カテゴリ 96 の例

第6階層への移行後、Check は代表の「中華麺」に加え「つけ汁」を `candidateTargetKeys` に出力し、`requiresChoice=true` とする。COCO は候補を実 ID に解決する。確認者は矩形ごとにいずれかを選ぶ。代表値による自動確定や同じ場所への二重登録は行わない。旧構成で第5階層「つけ麺」に対応する場合は別の出力になる。実 DB がどの段階かはこの調査では判定していない。

既存履歴から修正対象を抽出する Check の `scripts/repair_category6_history.py` は別処理であり、通常の同期や画面表示では実行されない。

### 対応表の読み込み

COCO の `load_catalog()` は `CATEGORY_REVIEW_DATASET_ID` があれば指定データセット内の対応表を優先する。未指定時は `CATEGORY_REVIEW_CATALOG` のファイルを使う経路がある。管理済みデータセットへの旧ファイルの流用は拒否される。API が返す version は保存版にコロンと内容ハッシュの先頭16文字を付加したもの。出力 JSON の version だけを PUT に使うと一致しない。

## 8. 同時編集、履歴、障害時の確認

| 保護対象 | 仕組み | 検出する変更 |
|---|---|---|
| 注釈1件 | `expectedRevision` と `expectedCategoryId` | 注釈全体のハッシュとカテゴリの不一致。座標だけの変更も検出 |
| 対応表 | `catalogVersion` | 確認後の候補・分類内容の更新 |
| 画像 | `category_review_lock` と `category_review_revision` | 同じ画像への置換・編集保存の重複、古い画面からの保存 |
| データセット | `category_sync_lock` と `category_review_taxonomy_revision` | 同期中の操作、旧分類で開いた編集画面の保存 |

画像ロックは取得者のトークンで解放し、期限は10分。編集画面を開いているだけでは置換を禁止しない。編集保存は画像の版を比較し、書き込みに先立って版を進める。置換も画像の版を進め、読み出した注釈を条件に `update_one` で `category_id` と `metadata` のみを更新する。続いてサムネイル再生成フラグと画像のカテゴリ一覧を更新する。

単一注釈の条件付き更新と画像側の更新は別の書き込みであり、全体が一括でロールバックされる保証はない。競合や通信断の後は保存済みの値を再取得してから判断する。

置換の記録先は `metadata.category_review`。元 ID・名称、直前と変更先の ID、版、実行した COCO ユーザー名、日時、利用可能なら元の外部 ID 群を保存する。通常の編集保存では `editor_metadata()` がこの領域を保持する。過去の全操作のログではない。旧データが文字列 `[object Object]` になっている場合は、失われた元 ID を推測せず現在値を使う。

| 症状 | 確認順 |
|---|---|
| タスクは見えるが COCO が 401 / 403 | COCO のログイン、対象データセットの参照・編集権限、PUT のヘッダーと Origin |
| 画像が 404 | tasks.image_id と COCO の画像 ID、削除状態、利用者から見える範囲 |
| 画像は見えるが置換できない | catalog の取得結果、datasetId、isBox、元 ID と現在 ID、候補選択。503 なら対応表の設定と同期状況 |
| PUT が 400 | URL と JSON の ID、対象形状、候補 ID、choiceConfirmed の有無 |
| 保存や置換が 409 | 未保存の作業を確認し、他の保存や同期の終了を待つ。再取得した版と現在値を確認してから再操作 |
| 完了なのに注釈が変わらない | Check の PATCH と COCO の POST / PUT の成否を別々に調べる |

根拠は COCO の `backend/webserver/util/review_lock.py`、`backend/webserver/util/category_review.py`、`backend/webserver/api/{category_review,annotator}.py`。

## 9. 次の変更で確認する場所

| 変更内容 | 最初に読むファイル | 確認する影響 |
|---|---|---|
| タスク行や表示項目 | Check `frontend/src/features/tasks/task-table.tsx` | task_id と image_id の使い分け、同一画像の複数タスク |
| 置換候補や確認操作 | Check `frontend/src/features/categories/`、COCO `backend/webserver/api/category_review.py` | 単独・行内の両画面、確認必須、権限、競合 |
| 分類の追加・変更 | Check `sql/006_create_categories.sql`、`scripts/export_coco_categories.py`、COCO `backend/webserver/util/category_sync.py` | 管理キー、外部 ID、既存注釈の保持、旧版との照合 |
| 描画と編集保存 | COCO `client/src/views/Annotator.vue`、`backend/webserver/api/annotator.py` | 置換履歴、画像版、分類版、他の矩形の保持 |

実環境で確認する際は、対象タスク1件について task_id、image_id、datasetId、annotationId を順番に照合する。まず GET で対応表と画像の値を確認し、書き込みの検証は対象と範囲が決まってから行う。
