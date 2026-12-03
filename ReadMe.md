# C4 / V-Model Local-LLM Pipeline

要件定義ファイル（`input/req.yaml`）を起点に、ローカル LLM（Ollama）と決定論的な機械検証・レビューを組み合わせて、**上流設計（C4 モデル）からテスト・本実装・Docker 起動可能なアプリケーションまでを工程に沿って順次自動生成するパイプライン**です。あわせて、確定した YAML 仕様書（SSOT）から LLM を介さず人間向けの章別 Markdown ドキュメントを自動生成する仕組みも備えています。

## 設計思想

ローカル LLM（12B クラス）単体に自由な自律開発を任せると、仕様のブレ・未使用 import・テストと実装の不整合・コンテキスト溢れで破綻しやすくなります。本プロジェクトでは以下のアプローチで再現性と完走率を高めています。

- **モーダルな V 字モデル実行:** 同時並行ではなく、C1 → C2 → C3 → C4 → スタブ → テスト → 本実装 → 検証の順で成果物を確定させながら進行します。
- **決定論的ゲートによる差し戻し:** 各ステージで「生成 → 機械検証（YAML スキーマ / Ruff / mypy / AST 検査 / pytest）→ レビュー」のループを回し、基準を満たすまで次工程へ進みません。
- **コンテキストスライスとルール分離:** 各モジュール・役割に必要な仕様と実装規約（`config/impl_rules.yaml`、`config/linters.yaml`、`config/allowed_libraries.yaml`）だけを動的にスライス注入し、推論ノイズとトークン消費を抑えます。
- **隔離サンドボックス実行:** Docker Sandbox（`vmodel-sbx`）内の隔離環境（`/tmp/venv`）でコード検証とテストを実行し、外部ネットワークはホスト側 Ollama（`localhost:11434`）のみ許可します。
- **決定論的ドキュメント生成:** `input/req.yaml` と `output/specs/` を単一情報源（SSOT）とし、LLM を使わずに章別 Markdown（`INDEX.md`・C1/C2・C3/動的シーケンス図・C4 コンテナ詳細・テスト計画/トレーサビリティ）をオフライン隔離コンテナ（`--network none`・`--rm`）で生成します。

---

## パイプライン全体フロー

```mermaid
flowchart TD
    REQ[input/req.yaml] --> C1[01_c1: システムコンテキスト]
    C1 --> C2[02_c2: コンテナ構成]
    C2 --> C3[03_c3: DB / データモデル / Backend / API契約 / 動的図]
    C3 --> C4M[04_c4_1〜2: ファイル配置マップ・モジュール仕様]
    C4M --> STUB[04_c4_3: プロジェクト骨格・スタブ自動生成]
    STUB --> TEST[05_test: テスト計画・conftest・単体/結合テスト]
    TEST --> IMPL[06_impl_code: 依存順の本実装]
    IMPL --> VERIFY[07_verify: 最終検証]
    VERIFY --> DIST[output/dist/: Docker Compose 起動可能な成果物]
    REQ -.-> DOCGEN[doc_gen / gen_docs.bat]
    C4M -.-> DOCGEN
    TEST -.-> DOCGEN
    DOCGEN --> DOCS[output/docs/: 章別 Markdown 設計書]
```

各生成ステージの内部ループ：

1. **生成（`architect`）:** スライスされた仕様・依存先コード・テストから成果物を生成（思考過多で本文が空になった場合は清書パスで抽出）。
2. **機械検証・静的分析:** YAML 構造チェック、Ruff（`E, F, N, B`）、mypy、AST ベースのテスト規約チェック、import 疎通、pytest を実行。
3. **レビュー（`reviewer`）:** 仕様整合性・規約遵守を判定し、NG 時は `status.yaml` に指摘を記録して差し戻し（最大リトライ回数は `MAX_RETRY` で制御）。

---

## ディレクトリ構成

```text
.
├── input/                  # 入力要件定義（req.yaml）
├── config/                 # プロンプト・規約・ステージ定義（差し替え可能な資産）
│   ├── guide.md            # 共通ガイドライン
│   ├── roles.yaml          # ロール定義（architect / reviewer）
│   ├── allowed_libraries.yaml  # 許可外部ライブラリ・シンボル一覧
│   ├── linters.yaml        # 言語別 Linter・命名規約
│   ├── impl_rules.yaml     # 言語別・役割別の本実装規約
│   └── stages/             # 01_c1 〜 07_verify のステージ定義 YAML
├── pipeline/               # オーケストレーション・スライサ・検証スクリプト群
│   ├── main.py             # エントリーポイント・実行モード制御
│   ├── pipeline.py         # ステージ実行・リトライ制御
│   ├── context_slicer.py   # C4 仕様向けコンテキストスライサ
│   ├── impl_context_slicer.py  # 本実装向けルール・依存スライサ
│   ├── test_context_slicer.py  # テスト工程向けスライサ
│   ├── stub_generator.py   # スタブ・Docker 骨格生成および復元
│   ├── static_analyzer.py  # 仕様・コード静的分析
│   ├── test_verifier.py    # AST 検査・Valid Red 検証
│   ├── run_in_sbx.sh       # サンドボックス内実行スクリプト
│   └── pyproject.toml      # パイプライン実行依存パッケージ
├── doc_gen/                # YAML 仕様書 -> Markdown 決定論的生成パッケージ
│   ├── Dockerfile          # 変換実行用コンテナ定義（PyYAML）
│   ├── cli.py              # CLI エントリーポイント
│   ├── loader.py           # 仕様書・ステータス・図の読み取り専用ローダ
│   └── renderers/          # 章別 Markdown / Mermaid レンダラ群
├── run.bat                 # 対話式ランチャー（同期・実行・成果物回収・任意で doc 生成）
├── gen_docs.bat            # ドキュメント単独生成ランチャー（使い捨てコンテナ実行）
├── sync.bat                # サンドボックス同期スクリプト
├── clean.bat               # クリーンアップスクリプト
├── .env.example            # 環境変数テンプレート
└── output/                 # 実行生成物・ログ（.gitignore 対象）
    ├── specs/              # C1〜C4 仕様書・ステータス・試行ログ
    ├── dist/               # 生成されたアプリ本体・テスト・docker-compose.yml
    ├── docs/               # 生成された章別 Markdown 設計書（INDEX.md 起点）
    └── logs/               # pipeline_run.log / runtime_error.log
```

---

## 前提環境

### ソフトウェア要件
- **OS:** Windows（`*.bat` ランチャー想定）
- **コンテナ実行環境:** Docker Desktop（WSL2 バックエンド） / Docker Sandbox（`sbx` CLI）
- **ローカル LLM:** Ollama（ホスト側 `http://localhost:11434` で稼働）

### ハードウェア目安
- **GPU VRAM:** 12GB 以上（12B クラス量子化モデル + `num_ctx: 16384` を GPU オフロードする目安）
- **システムメモリ（RAM）:** 32GB 以上推奨（Docker / WSL2 + Ollama 同時稼働のため）

### 動作確認済み環境
- **OS:** Windows 11 Pro（WSL2）
- **CPU:** Intel Core i7-12700
- **GPU:** NVIDIA GeForce RTX 3080 Ti（VRAM 12GB / 電力制限 250W 運用）
- **RAM:** 32GB
- **モデル / パラメータ:** Ollama + Gemma 4 12B（`num_ctx: 16384`, `num_predict: 8192`）

---

## クイックスタート

### 1. 環境変数の準備

`.env.example` を `.env` にコピーし、接続先やリトライ回数を設定します。

```bat
copy .env.example .env
```

### 2. 要件定義の配置

`input/req.yaml` に作成したいアプリケーションの機能要件・非機能要件を記述します。

### 3. パイプラインの実行

```bat
run.bat
```

起動すると実行モードの選択メニューが表示されます。パイプライン正常完了後に続けてドキュメントを生成するか（`[y/N]`、または `run.bat --docs` で指定）も選択できます。

| 番号 | モード | 用途・挙動 |
| :--- | :--- | :--- |
| `[1]` (Enter) | `resume` | PASS 済みステージをスキップし、停止箇所から再開します。 |
| `[2]` | `back` | 直前に完了した 1 つ前のステージからやり直します。 |
| `[3]` | `restart` | 成果物をクリーンし、`01_c1` から全工程をやり直します。 |
| `[4]` | `from_stub` | ホスト側 `output/specs` の C1〜C4-2 仕様を固定し、スタブ生成（`04_c4_3`）とテストから作り直します。 |
| `[5]` | `from_impl` | 仕様書とテストを固定し、`app/*.py` のみスタブへ戻して本実装（`06_impl_code`）からやり直します。 |

> **仕様書差し替え・比較検証のヒント:**
> 確定した `output/specs` を別ディレクトリ（例: `snapshots/`）へ退避しておき、`output/` へ戻してモード `[4]` や `[5]` を実行することで、上流仕様を固定したままプロンプトや検証ルール変更の効果を比較できます。

### 4. 設計ドキュメント（Markdown）の生成

既存の `input/req.yaml` と `output/specs/` からドキュメントだけを単独生成・再生成したい場合は `gen_docs.bat` を実行します。

```bat
gen_docs.bat
```

使い捨てコンテナ（`--rm`・`--network none`）で `output/docs/` に章別 Markdown が出力されるため、VS Code で `output/docs/INDEX.md` を開いて確認できます。

### 5. 生成されたアプリケーションの起動確認

全ステージ完了後、回収された `output/dist/<project_name>` で Docker Compose を起動します。

```bat
cd output/dist/<project_name>
docker compose up --build
```

終了時は以下を実行します。

```bat
docker compose down -v
```

---

## 実証済みの生成例

- **メモ管理 API（FastAPI + SQLite + Docker Compose）**
  - 要件定義（`FR-01`〜`FR-03`: 作成・作成日時降順一覧・削除、422/404 共通エラーレスポンス）から、C1〜C4 仕様書・9 モジュールの本実装・単体テスト・API 結合テスト・Dockerfile / Compose 定義までをローカル LLM 単体で完走し、`docker compose up --build` による実動作を確認済み。

---

## 今後の課題・拡張予定

- **思考トークンの冗長化抑制と実行時間の短縮:** 清書フォールバックの発生率低減および全体所要時間の最適化
- **DAG 化による並列実行:** 依存関係グラフに基づく独立モジュールの並列生成・検証
- **フロントエンドコンテナ対応:** TypeScript（Vue / React）コンテナ生成および Linter 検証への拡張