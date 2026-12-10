# TimeTree-Exporter Web Server

Docker化されたTimeTree iCalフィードサーバー。iOSやThunderbirdなどのiCalクライアントからTimeTreeカレンダーを購読できます。

## 構成

- **ポート**: 8087（docker-compose.ymlで設定）
- **認証**: HTTP Basic Authentication（TimeTreeのメールアドレスとパスワード）
- **キャッシュ**: 1時間TTL、コンテナ再起動後も保持

## ファイル構成

### 既存コード（変更なし）
- `timetree_exporter/` - 既存のCLIモジュール
- `pyproject.toml` - そのまま使用

### 新規サーバーファイル
- `server/main.py` - FastAPIアプリケーション（ルートにAPIドキュメント配置）
- `server/routes.py` - APIエンドポイント（iCalフィード配信）
- `server/dependencies.py` - HTTP Basic認証
- `server/cache.py` - ファイルベースキャッシュ管理
- `server/session_store.py` - アカウントごとの永続セッション（パスワードハッシュ付き）管理
- `server/models.py` - Pydanticモデル

### Dockerファイル
- `Dockerfile` - コンテナ定義（Web依存は `pyproject.toml` の `dependencies` に入れて `uv sync --frozen` で導入。`uv run` と lock が食い違うと typing_extensions が降格して anyio が壊れるため、事後の `uv pip install` はしない）
- `docker-compose.yml` - ポート8087、キャッシュボリューム設定
- `.dockerignore` - README.mdを含めるよう調整

## APIエンドポイント

| パス | 説明 | 認証 |
|------|------|------|
| `/` | Swagger UI APIドキュメント | なし |
| `/redoc` | ReDocドキュメント | なし |
| `/health` | ヘルスチェック | なし |
| `/calendars` | カレンダー一覧 | HTTP Basic |
| `/calendar/{code}.ics` | iCalフィード | HTTP Basic |

## iCalクライアント設定

### Thunderbird
1. カレンダー → 新しいカレンダー → ネットワーク上
2. 形式: **iCalendar (ICS)**
3. URL: `http://localhost:8087/calendar/{カレンダーコード}.ics`
4. ユーザー名: TimeTreeのメールアドレス
5. パスワード: TimeTreeのパスワード

### iOS
1. 設定 → カレンダー → アカウント → 追加 → その他 → 購読済みカレンダーを追加
2. URL: `http://server:8087/calendar/{カレンダーコード}.ics`
3. ユーザー名: TimeTreeのメールアドレス
4. パスワード: TimeTreeのパスワード

## 使用コマンド

```bash
# 起動
docker compose up -d

# 停止
docker compose down

# ログ確認
docker compose logs -f

# 再ビルド
docker compose build
```

## 実装上の注意

### 日本語対応
- `Content-Disposition` ヘッダーは RFC 5987 準拠のUTF-8エンコードを使用
- `urllib.parse.quote` でファイル名をエスケープ

### CalDAVメソッド対応
- Thunderbird等のiCalクライアントはPROPFIND等のCalDAVメソッドを使用
- ミドルウェアでCalDAVメソッドをGETに変換して対応

### 認証
- FastAPIの `HTTPBasic` セキュリティスキーム使用
- TimeTree APIの `login()` 関数で認証
- WWW-Authenticateヘッダーにrealm設定
- **TimeTreeは2026-12-10頃からログインにCSRFトークンを要求**。`GET /signin` で
  `_session_id` Cookie と `<meta name="csrf-token">` を取得し、`PUT /api/v1/auth/email/signin`
  に `X-CSRF-Token` と Cookie を付けて送る（無いと `code=-431` / `code=-403`）。
  セッションIDは応答の `_session_id` Cookie（無ければ本文の `session_key`）
- iOSアプリは `https://api.timetreeapp.com/v1/auth/email/signin` + iOS UA という別経路
  （CSRF不要、セッションは本文の `session_key`）
- URLに認証情報を埋め込むクライアント（Appleカレンダー等）は `user%40example.com` のように
  percent-encode されたユーザー名を送るため、`decode_url_credentials()` でデコードしてから
  ログインする（そのまま送るとTimeTreeが `code=-403` を返す）
- ログイン結果はディスクに永続化する（`server/session_store.py`、
  `{TIMETREE_CACHE_DIR}/sessions.json`、Dockerボリューム上）。TimeTreeはサインインのたびに
  「新しい場所からログイン」メールを送るため、**毎回ログインしない**ことが重要
  - アカウント（メールアドレス）ごとに `session_id` と**パスワードのPBKDF2ハッシュ+ソルト**
    だけを保存し、平文パスワードは保存しない
  - リクエストのパスワードのハッシュが保存値と一致すれば `session_id` を再利用
  - 不一致（パスワード変更）・セッション失効・`TIMETREE_SESSION_MAX_AGE`（既定30日）超過の
    ときだけ再ログインし、成功したらハッシュと `session_id` を更新
  - セッション失効はAPIの401/403で検知し、`invalidate()` → 再ログイン → 同じ操作を1回だけ再試行
  - 失敗ログインは短時間キャッシュ（`TIMETREE_FAILED_LOGIN_TTL`、既定60秒）してAPI連打を防ぐ

### キャッシュ
- ファイルベース（`/tmp/timetree_cache`）
- `portalocker` でファイルロック対応
- キャッシュキー: `{email}:{calendar_id}`
