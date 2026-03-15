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
- `server/models.py` - Pydanticモデル

### Dockerファイル
- `Dockerfile` - コンテナ定義（追加依存関係をインラインでインストール）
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

### キャッシュ
- ファイルベース（`/tmp/timetree_cache`）
- `portalocker` でファイルロック対応
- キャッシュキー: `{email}:{calendar_id}`
