# Check Annotator

画像ごとのアノテーション進捗、担当グループ、コメントと返信を管理する。画像の編集とカテゴリの反映は COCO Annotator と連携する。

## 目的別の手順

| 作業 | 参照先 |
| --- | --- |
| ローカルで起動する | [環境構築](docs/環境構築.md) |
| 担当を割り当て、コメントに返信する | [管理者画面と返信確認](docs/管理者画面と返信確認.md) |
| 画像のカテゴリを確認・置換する | [カテゴリ連携](docs/カテゴリ/カテゴリ連携.md) |
| カテゴリを編集して COCO に反映する | [カテゴリ管理画面](docs/カテゴリ/カテゴリ管理画面.md) |
| DB を初期構築する | [DB初期化](docs/DB初期化.md)・[カテゴリDB導入](docs/カテゴリ/カテゴリDB導入.md) |
| 実装を確認する | [仕様書](docs/仕様書/)・[CheckとCOCOの連携](docs/仕様書/CheckとCOCOの連携.md) |

## ディレクトリ構成

| 場所 | 用途 |
| --- | --- |
| `backend/`、`frontend/` | Check の API と画面 |
| `scripts/`、`sql/` | データ管理と DB 定義 |
| `tests/`、`docs/` | テストと手順書 |
| `data/` | ローカルデータと取り込み用ファイル |
| `backups/` | 復旧用データと過去の作業記録（Git 管理外） |

カテゴリ移行テストの `tests/fixtures/previous-taxonomy.json` と `tests/fixtures/taxonomy.json` は Git 管理外。必要な場合は保管済みの `backups/imports/categories/through-100-20261129/` または同名の配布 ZIP からこの2ファイルをコピーする。旧配布物と検証記録は `backups/imports/` に保管する。

## 開発とサーバー反映

Check、COCO、Gateway は各リポジトリ直下の `compose.yaml` をローカルとサーバーで共用する。接続先と認証情報は各 PC の `.env` に置き、Git に含めない。

### ローカルで開発する

[ローカル複製環境](docs/環境構築.md)を準備済みの PC では、変更したアプリのディレクトリで実行する。

```sh
docker compose config --quiet
docker compose up -d --build
docker compose ps
```

[Check](http://localhost/check_annotator/login) と [COCO](http://localhost/coco-annotator/) で動作確認後、対象の変更をコミットして `git push` する。初回の構成切り替えは COCO、Check、Gateway の順で実施する。

ローカルの Check は `COMPOSE_PROFILES=mysql` と `DB_HOST=mysql` を使い、既存の外部ボリュームを参照する。DB はホストに公開しない。サーバー用の設定例でローカルの `.env` を上書きしない。

過去の調査・移行記録は `backups/docs/`、作業者別の出力は `backups/outputs/` に保存する。旧検証用 DB とログは `backups/legacy-validation/validation-records.zip` にまとめた。いずれも Git 管理外。

## テスト

| 実行場所 | コマンド |
| --- | --- |
| `frontend/` | `npm ci` の後に `npm test` と `npm run typecheck` |
| `backend/` | `python -m pytest tests -q` |
| リポジトリ直下 | `python -m pytest tests -q` |

フロントエンドは Next.js と TypeScript、バックエンドは FastAPI と MySQL を使う。Python の依存関係は `backend/requirements.txt` を参照。外部 DB を使う移行テストは専用の検証環境を指定した場合のみ実行する。

## サーバーの環境設定

`.env.example` を `.env` へコピーし、接続先に合わせて次の値を設定する。

- `DB_HOST`: データベースサーバーのIPアドレスまたはホスト名
- `DB_PORT`: MySQLのポート番号
- `DB_NAME`: 使用するデータベース名
- `DB_USER`: データベースユーザー名
- `DB_PASSWORD`: データベースパスワード
- `DB_SSL_CA`: SSL接続で必要な場合のCA証明書パス
- `DB_CONNECT_TIMEOUT`: MySQL接続のタイムアウト秒数（既定値: 5）
- `DB_POOL_RECYCLE`: 接続プールを再作成するまでの秒数（既定値: 1800）
- `AUTH_SECRET_KEY`: JWT署名用の十分に長いランダム文字列
- `CORS_ORIGINS`: フロントエンドのURL。複数の場合はカンマ区切り

接続先を変更するときは `.env` の値を置き換え、Docker Composeのサービスを再作成する。`.env` は認証情報を含むためGitへコミットしない。

バックエンドの稼働だけを確認する場合は `GET /health`、データベースへの疎通まで確認する場合は `GET /health/database` を使用する。Docker Composeのヘルスチェックは後者を使用するため、MySQLへ接続できないバックエンドは正常状態にならない。

## サーバーで反映する

料理カテゴリの10テーブル追加と、元カテゴリ256件・分類41件の投入は、[カテゴリDB導入手順](docs/カテゴリ/カテゴリDB導入.md)を参照する。追加DDLはGitで配布し、Git管理対象外のJSON・チェックサムはSCPで別送する。既存DBの全体初期化は不要。

新規MySQLの6テーブルと初期データの作成には、[DB初期化手順](docs/DB初期化.md)を使用する。
初期化専用パスワードとDB名の二重確認後、SQL適用・スキーマ検証・DBヘルスチェックを実行する。
既存テーブルがあるDBは上書きせず停止する。

初回はリポジトリをcloneし、`.env.example`を参考にサーバー専用の`.env`を作成する。共有ネットワーク`shared-gateway-net`とgatewayを用意する。更新時は作業中の変更を確認してから、アプリのディレクトリで以下を実行する。

```sh
git pull --ff-only
docker compose config --quiet
docker compose up -d --build
docker compose ps
```

サーバーの `.env` では `COMPOSE_FILE` を指定しない。設定検証に成功してから起動する。サーバーのfrontend・backendはホストへ直接ポート公開せず、gateway経由でアクセスする。

この手順はアプリの反映であり、DBの作成・スキーマ変更は別途管理する。コード更新だけならgatewayの再読み込みは不要。gatewayの設定も変更した場合は、gatewayディレクトリで`nginx -t`を実行し、成功後に再読み込みする。

Copyright &copy; 2026 Jun Takahashi, Yamazaki Lab, University of Niigata. All rights reserved.
