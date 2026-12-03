from __future__ import annotations

from doc_gen.loader import SpecBundle
from doc_gen.renderers.markdown import Raw, diagram_block, esc, kv_table, nav, table
from doc_gen.renderers.sequence import build_sequence_diagram


def _render_databases(bundle: SpecBundle) -> list[str]:
    if not bundle.c3_databases:
        return []
    lines = ["## データベース設計（C3 Database）\n"]
    for slug, db in bundle.c3_databases.items():
        lines.append(f"### `{slug}` ({db.get('container_ref', '-')})\n")
        if slug in bundle.c3_database_diagrams:
            lines.append(diagram_block(bundle.c3_database_diagrams[slug]))
        lines.append("#### エンティティ\n")
        lines.append(table(
            ["ID", "名称", "責務", "概念属性"],
            [
                [e.get("id"), e.get("name"), e.get("responsibility"), e.get("conceptual_attributes")]
                for e in db.get("entities", [])
            ],
        ))
        lines.append("#### アクセスパターン\n")
        lines.append(table(
            ["ID", "呼出元", "操作", "対象", "条件・ソート"],
            [
                [
                    ap.get("id"), ap.get("caller_container"), ap.get("operation"),
                    ap.get("target_entity"), ap.get("filter_or_sort"),
                ]
                for ap in db.get("access_patterns", [])
            ],
        ))
        if db.get("data_policies"):
            lines.append("#### データ方針\n")
            lines.append(kv_table(db["data_policies"], {
                "id_strategy": "ID 採番方針",
                "timestamp_strategy": "日時管理方針",
                "deletion_strategy": "削除方針",
                "integrity_and_concurrency": "整合性・同時実行制御",
                "lifecycle_and_migration": "ライフサイクル・マイグレーション",
            }))
        if db.get("design_decisions"):
            lines.append("#### 設計判断\n")
            lines.append(table(
                ["トピック", "決定事項", "根拠"],
                [[d.get("topic"), d.get("decision"), d.get("rationale")] for d in db["design_decisions"]],
            ))
    return lines


def _render_data_models(bundle: SpecBundle) -> list[str]:
    lines = ["---\n\n## データモデル・物理テーブル（C3 Data Models）\n"]
    dm = bundle.c3_data_models
    if not dm:
        lines.append("_C3 Data Models が未生成です。_\n")
        return lines

    if bundle.c3_data_models_diagram:
        lines.append(diagram_block(bundle.c3_data_models_diagram))
    for m in dm.get("models", []):
        lines.append(f"### ドメインモデル: `{m.get('name')}` (`{m.get('entity_ref', '-')}`)\n")
        if m.get("description"):
            lines.append(f"{m['description']}\n")
        lines.append(table(
            ["フィールド", "型", "Nullable", "生成元", "制約", "説明"],
            [
                [
                    f.get("name"), f.get("canonical_type"), f.get("nullable"),
                    f.get("generated_by"), f.get("constraints"), f.get("description"),
                ]
                for f in m.get("fields", [])
            ],
        ))
    for dto in dm.get("dtos", []):
        lines.append(f"### DTO: `{dto.get('name')}`\n")
        if dto.get("purpose"):
            lines.append(f"- **用途:** {dto['purpose']}（元モデル: `{dto.get('source_model', '-')}`）\n")
        lines.append(table(
            ["フィールド", "型", "必須", "制約"],
            [[f.get("name"), f.get("canonical_type"), f.get("required"), f.get("constraints")] for f in dto.get("fields", [])],
        ))
    for tbl in dm.get("database_tables", []):
        lines.append(f"### 物理テーブル: `{tbl.get('table_name')}` (PK: `{tbl.get('primary_key', '-')}`)\n")
        lines.append(table(
            ["カラム", "DB 型", "NOT NULL", "制約"],
            [
                [
                    c.get("name"),
                    c.get("sqlite_type") or c.get("db_type") or c.get("type"),
                    c.get("not_null"),
                    c.get("constraints"),
                ]
                for c in tbl.get("columns", [])
            ],
        ))
    if dm.get("migration_policy"):
        lines.append("### マイグレーション方針\n")
        lines.append(kv_table(dm["migration_policy"], {
            "strategy": "マイグレーション方式",
            "test_db_initialization": "テスト DB 初期化方針",
        }))
    return lines


def _render_api_contract(bundle: SpecBundle) -> list[str]:
    lines = ["---\n\n## API 契約（C3 API Contract）\n"]
    api = bundle.c3_api_contract
    if not api:
        lines.append("_C3 API Contract が未生成です。_\n")
        return lines

    lines.append(f"- **ベースパス:** `{api.get('base_path', '')}`\n")
    err_fields = api.get("error_response_format", {}).get("fields", [])
    if err_fields:
        lines.append("### 共通エラーレスポンス形式\n")
        lines.append(table(
            ["フィールド", "型", "説明"],
            [[f.get("name"), f.get("canonical_type"), f.get("description")] for f in err_fields],
        ))
    lines.append("### エンドポイント一覧\n")
    ep_rows = []
    for ep in api.get("endpoints", []):
        errs = "<br>".join(f"`{e.get('status')}`: {esc(e.get('condition'))}" for e in ep.get("error_responses", []))
        ep_rows.append([
            ep.get("id"), ep.get("requirement_ref"), ep.get("method"),
            f"`{api.get('base_path', '')}{ep.get('path', '')}`",
            ep.get("summary"), ep.get("request_dto"), ep.get("success_status"),
            ep.get("response_dto"), Raw(errs) if errs else "-",
        ])
    lines.append(table(
        ["ID", "要件", "Method", "パス", "概要", "Request DTO", "正常Status", "Response DTO", "エラー応答"],
        ep_rows,
    ))
    lines.append("### コンポーネント I/F 契約\n")
    if_rows = [
        [ci.get("component_ref"), ci.get("role"), op.get("name"), op.get("raises"), op.get("behavior")]
        for ci in api.get("component_interfaces", [])
        for op in ci.get("operations", [])
    ]
    lines.append(table(["Component", "役割", "操作", "送出例外", "振る舞い"], if_rows))
    return lines


def _render_dynamic(bundle: SpecBundle) -> list[str]:
    lines = ["---\n\n## 動的フロー（C3 Dynamic）\n"]
    dyn = bundle.c3_dynamic
    if not dyn:
        lines.append("_C3 Dynamic が未生成です。_\n")
        return lines

    seq_md = build_sequence_diagram(dyn)
    if seq_md:
        lines.append(seq_md)
    elif bundle.c3_dynamic_diagram:
        lines.append(diagram_block(bundle.c3_dynamic_diagram.replace("endrect", "end")))

    for flow in dyn.get("flows", []):
        lines.append(
            f"### {flow.get('id')}: {flow.get('name')} "
            f"（要件: `{flow.get('requirement_ref', '-')}` / API: `{flow.get('api_ref', '-')}` / 種別: `{flow.get('kind', '-')}`）\n"
        )
        lines.append(table(
            ["#", "From", "To", "アクション", "詳細"],
            [[s.get("step"), s.get("from"), s.get("to"), s.get("action"), s.get("detail")] for s in flow.get("steps", [])],
        ))
        if flow.get("result"):
            lines.append(f"- **結果:** {flow['result']}\n")
    return lines


def render_data_and_api(bundle: SpecBundle) -> str:
    lines = [nav(), "# 03. データモデル・DB・API 契約・動的フロー（C3）\n"]
    lines.extend(_render_databases(bundle))
    lines.extend(_render_data_models(bundle))
    lines.extend(_render_api_contract(bundle))
    lines.extend(_render_dynamic(bundle))
    lines.append("\n" + nav())
    return "\n".join(lines)