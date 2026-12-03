from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from doc_gen.loader import SpecBundle


# --- 共通 Markdown フォーマットヘルパー ---

def _esc(val: Any) -> str:
    """Markdown テーブルセル向けにエスケープする。"""
    if val is None:
        return "-"
    if isinstance(val, bool):
        return "Yes" if val else "No"
    if isinstance(val, list):
        return ", ".join(_esc(v) for v in val) if val else "-"
    text = str(val).replace("|", "\\|").replace("\r\n", "<br>").replace("\n", "<br>")
    return text if text else "-"


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    if not rows:
        return "_（定義なし）_\n"
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join(["---"] * len(headers)) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(_esc(cell) for cell in row) + " |")
    return "\n".join(lines) + "\n"


def _bullets(items: list[Any]) -> str:
    if not items:
        return "_（なし）_\n"
    return "\n".join(f"- {item}" for item in items) + "\n"


def _diagram_block(text: str) -> str:
    if not text:
        return ""
    if "```" in text:
        return text + "\n"
    return f"```mermaid\n{text}\n```\n"


def _build_sequence_diagram(dyn: dict[str, Any]) -> str:
    """C3 Dynamic の spec.yaml から決定論的に Mermaid sequenceDiagram を生成する。"""
    participants = dyn.get("participants", [])
    flows = dyn.get("flows", [])
    if not flows:
        return ""

    lines = ["sequenceDiagram", "    autonumber"]
    for p in participants:
        pid = p.get("id", "")
        pname = p.get("name", pid)
        if pid:
            lines.append(f"    participant {pid} as {pname}")

    first_id = participants[0].get("id") if participants else None
    last_id = participants[-1].get("id") if participants else None
    normal_colors = ["rgb(240, 240, 240)", "rgb(230, 238, 245)"]

    for idx, flow in enumerate(flows):
        kind = flow.get("kind", "normal")
        color = "rgb(255, 225, 225)" if kind == "error" else normal_colors[idx % len(normal_colors)]
        req_ref = flow.get("requirement_ref", "")
        title = f"{req_ref}: {flow.get('name', '')}".strip(": ")

        lines.append("")
        lines.append(f"    rect {color}")
        if first_id and last_id:
            lines.append(f"    Note over {first_id}, {last_id}: {title}")
        for step in flow.get("steps", []):
            src = step.get("from", "")
            dst = step.get("to", "")
            action = str(step.get("action", "")).replace("\n", " ")
            lines.append(f"    {src} ->> {dst}: {action}")
        lines.append("    end")

    return "```mermaid\n" + "\n".join(lines) + "\n```\n"


def _kv_table(mapping: dict[str, Any], labels: dict[str, str] | None = None) -> str:
    rows = []
    for k, v in mapping.items():
        label = labels.get(k, k) if labels else k
        rows.append([label, v])
    return _table(["項目", "内容"], rows)


def _render_handoff(title: str, handoff: dict[str, Any]) -> str:
    if not handoff:
        return ""
    out = [f"### {title}\n"]
    if handoff.get("design_focus"):
        out.append(f"- **設計フォーカス:** {handoff['design_focus']}\n")
    for key, heading in [
        ("relevant_constraints", "関連制約"),
        ("decisions_required", "決定事項"),
        ("c2_done_criteria", "完了基準"),
        ("c3_done_criteria", "完了基準"),
        ("c3_5_done_criteria", "完了基準"),
    ]:
        items = handoff.get(key)
        if items:
            out.append(f"\n**{heading}**\n\n{_bullets(items)}")
    return "\n".join(out) + "\n"


def _nav(back_path: str = "./INDEX.md") -> str:
    return f"[← 目次へ戻る]({back_path})\n"


# --- 各章レンダラ ---

def render_index(bundle: SpecBundle, container_slugs: list[str]) -> str:
    project = bundle.req.get("project", {})
    sys_info = bundle.c1.get("system", {})
    title = project.get("name") or sys_info.get("name") or "システム設計書"
    purpose = project.get("purpose") or sys_info.get("responsibility") or ""
    generated_at = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")

    lines = [
        f"# {title} — 設計ドキュメント\n",
        f"> 最終生成日時: {generated_at}（SSOT: `input/req.yaml`, `output/specs/`）\n",
    ]
    if purpose:
        lines.append(f"{purpose}\n")

    lines.append("## 目次\n")
    toc_rows: list[list[Any]] = [
        ["01", "[要件定義](./01_requirements.md)", "プロジェクト概要・機能要件・制約・スコープ外"],
        ["02", "[システム / コンテナ構成（C1・C2）](./02_architecture.md)", "システム境界・コンテナ分割・永続化方針"],
        ["03", "[データモデル・DB・API 契約・動的フロー（C3）](./03_data_and_api.md)", "エンティティ・DTO・物理テーブル・API・シーケンス"],
    ]
    for slug in container_slugs:
        toc_rows.append([
            "04",
            f"[コンテナ詳細: `{slug}`](./04_containers/{slug}.md)",
            "C3 コンポーネント構成・ファイル配置・C4 モジュール仕様",
        ])
    toc_rows.append([
        "05",
        "[テスト計画・要件トレーサビリティ](./05_test_and_traceability.md)",
        "要件 × API × 動的フロー × テストの対応表",
    ])
    lines.append(_table(["章", "ドキュメント", "主な内容"], toc_rows))

    if bundle.stage_statuses:
        lines.append("## ステージ検証ステータス一覧\n")
        st_rows = [
            [
                st.get("stage", st.get("_path", "-")),
                st.get("status", "-"),
                st.get("attempt", "-"),
                st.get("reason", "-"),
            ]
            for st in bundle.stage_statuses
        ]
        lines.append(_table(["ステージ", "判定", "試行回数", "理由"], st_rows))

    return "\n".join(lines)


def render_requirements(bundle: SpecBundle) -> str:
    req = bundle.req
    lines = [_nav(), "# 01. 要件定義\n"]
    if not req:
        lines.append("_`input/req.yaml` が見つかりませんでした。_\n")
        return "\n".join(lines)

    project = req.get("project", {})
    if project:
        lines.append("## プロジェクト概要\n")
        lines.append(_kv_table(project, {"name": "プロジェクト名", "purpose": "目的", "app_type": "アプリ種別"}))

    lines.append("## アクター\n")
    actors = req.get("actors", [])
    lines.append(_table(
        ["ID", "名称", "説明"],
        [[a.get("id"), a.get("name"), a.get("description")] for a in actors],
    ))

    if req.get("external_systems"):
        lines.append("## 外部システム\n")
        lines.append(_bullets(req["external_systems"]))

    lines.append("## 機能要件\n")
    frs = req.get("functional_requirements", [])
    lines.append(_table(
        ["ID", "概要", "詳細", "受け入れ基準"],
        [[f.get("id"), f.get("summary"), f.get("detail"), f.get("acceptance")] for f in frs],
    ))

    constraints = req.get("constraints", {})
    if constraints:
        lines.append("## 技術・開発制約\n")
        base_constraints = {k: v for k, v in constraints.items() if k != "other"}
        if base_constraints:
            lines.append(_kv_table(base_constraints, {
                "preferred_stack": "採用スタック",
                "persistence": "永続化",
                "auth": "認証",
            }))
        if constraints.get("other"):
            lines.append("### その他の制約\n")
            lines.append(_bullets(constraints["other"]))

    lines.append("## スコープ外\n")
    lines.append(_bullets(req.get("out_of_scope", [])))

    lines.append("## 完了基準（Done Criteria）\n")
    lines.append(_bullets(req.get("done_criteria", [])))
    lines.append(_nav())
    return "\n".join(lines)


def render_architecture(bundle: SpecBundle) -> str:
    lines = [_nav(), "# 02. システム / コンテナ構成（C1・C2）\n"]

    # --- C1 ---
    lines.append("## C1: システムコンテキスト\n")
    c1 = bundle.c1
    if c1:
        sys_info = c1.get("system", {})
        if sys_info:
            lines.append(_kv_table(sys_info, {"id": "システムID", "name": "システム名", "responsibility": "責務"}))
        if bundle.c1_diagram:
            lines.append("### システムコンテキスト図\n")
            lines.append(_diagram_block(bundle.c1_diagram))
        lines.append("### アクター\n")
        lines.append(_table(
            ["ID", "名称", "インタラクション"],
            [[a.get("id"), a.get("name"), a.get("interaction")] for a in c1.get("actors", [])],
        ))
        lines.append("### 関連（Relationships）\n")
        lines.append(_table(
            ["From", "To", "説明"],
            [[r.get("from"), r.get("to"), r.get("description")] for r in c1.get("relationships", [])],
        ))
        bounds = c1.get("boundaries", {})
        if bounds:
            lines.append("### スコープ境界\n")
            lines.append("**対象範囲（In Scope）**\n")
            lines.append(_bullets(bounds.get("in_scope", [])))
            lines.append("**対象外（Out of Scope）**\n")
            lines.append(_bullets(bounds.get("out_of_scope", [])))
        lines.append(_render_handoff("C2 への引き継ぎ事項", c1.get("c2_handoff", {})))
    else:
        lines.append("_C1 仕様が未生成です。_\n")

    # --- C2 ---
    lines.append("---\n\n## C2: コンテナ構成\n")
    c2 = bundle.c2
    if c2:
        if bundle.c2_diagram:
            lines.append("### コンテナ構成図\n")
            lines.append(_diagram_block(bundle.c2_diagram))
        lines.append("### コンテナ一覧\n")
        lines.append(_table(
            ["ID", "Slug", "名称", "種別", "実行形態", "技術", "責務"],
            [
                [
                    c.get("id"), c.get("slug"), c.get("name"), c.get("type"),
                    c.get("runtime_mode"), c.get("technology"), c.get("responsibility"),
                ]
                for c in c2.get("containers", [])
            ],
        ))
        lines.append("### コンテナ間関連\n")
        lines.append(_table(
            ["From", "To", "プロトコル", "説明"],
            [[r.get("from"), r.get("to"), r.get("protocol"), r.get("description")] for r in c2.get("relationships", [])],
        ))
        pp = c2.get("persistence_policy", {})
        if pp:
            lines.append("### 永続化方針\n")
            lines.append(_kv_table(pp, {
                "storage": "ストレージ",
                "configurability": "設定・切り替え",
                "connection_management": "接続・トランザクション管理",
                "data_boundary": "データ境界",
            }))
        lines.append(_render_handoff("C3 への引き継ぎ事項", c2.get("c3_handoff", {})))
    else:
        lines.append("_C2 仕様が未生成です。_\n")

    lines.append(_nav())
    return "\n".join(lines)


def render_data_and_api(bundle: SpecBundle) -> str:
    lines = [_nav(), "# 03. データモデル・DB・API 契約・動的フロー（C3）\n"]

    # --- C3 Database ---
    if bundle.c3_databases:
        lines.append("## データベース設計（C3 Database）\n")
        for slug, db in bundle.c3_databases.items():
            lines.append(f"### `{slug}` ({db.get('container_ref', '-')})\n")
            if slug in bundle.c3_database_diagrams:
                lines.append(_diagram_block(bundle.c3_database_diagrams[slug]))
            lines.append("#### エンティティ\n")
            lines.append(_table(
                ["ID", "名称", "責務", "概念属性"],
                [
                    [e.get("id"), e.get("name"), e.get("responsibility"), e.get("conceptual_attributes")]
                    for e in db.get("entities", [])
                ],
            ))
            lines.append("#### アクセスパターン\n")
            lines.append(_table(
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
                lines.append(_kv_table(db["data_policies"]))
            if db.get("design_decisions"):
                lines.append("#### 設計判断\n")
                lines.append(_table(
                    ["トピック", "決定事項", "根拠"],
                    [[d.get("topic"), d.get("decision"), d.get("rationale")] for d in db["design_decisions"]],
                ))

    # --- C3 Data Models ---
    lines.append("---\n\n## データモデル・物理テーブル（C3 Data Models）\n")
    dm = bundle.c3_data_models
    if dm:
        if bundle.c3_data_models_diagram:
            lines.append(_diagram_block(bundle.c3_data_models_diagram))
        for m in dm.get("models", []):
            lines.append(f"### ドメインモデル: `{m.get('name')}` (`{m.get('entity_ref', '-')}`)\n")
            if m.get("description"):
                lines.append(f"{m['description']}\n")
            lines.append(_table(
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
            lines.append(_table(
                ["フィールド", "型", "必須", "制約"],
                [[f.get("name"), f.get("canonical_type"), f.get("required"), f.get("constraints")] for f in dto.get("fields", [])],
            ))
        for tbl in dm.get("database_tables", []):
            lines.append(f"### 物理テーブル: `{tbl.get('table_name')}` (PK: `{tbl.get('primary_key', '-')}`)\n")
            lines.append(_table(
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
            lines.append(_kv_table(dm["migration_policy"]))
    else:
        lines.append("_C3 Data Models が未生成です。_\n")

    # --- C3 API Contract ---
    lines.append("---\n\n## API 契約（C3 API Contract）\n")
    api = bundle.c3_api_contract
    if api:
        lines.append(f"- **ベースパス:** `{api.get('base_path', '')}`\n")
        err_fields = api.get("error_response_format", {}).get("fields", [])
        if err_fields:
            lines.append("### 共通エラーレスポンス形式\n")
            lines.append(_table(
                ["フィールド", "型", "説明"],
                [[f.get("name"), f.get("canonical_type"), f.get("description")] for f in err_fields],
            ))
        lines.append("### エンドポイント一覧\n")
        ep_rows = []
        for ep in api.get("endpoints", []):
            errs = "; ".join(f"{e.get('status')}: {e.get('condition')}" for e in ep.get("error_responses", []))
            ep_rows.append([
                ep.get("id"), ep.get("requirement_ref"), ep.get("method"),
                f"`{api.get('base_path', '')}{ep.get('path', '')}`",
                ep.get("summary"), ep.get("request_dto"), ep.get("success_status"),
                ep.get("response_dto"), errs or "-",
            ])
        lines.append(_table(
            ["ID", "要件", "Method", "パス", "概要", "Request DTO", "正常Status", "Response DTO", "エラー応答"],
            ep_rows,
        ))
        lines.append("### コンポーネント I/F 契約\n")
        if_rows = []
        for ci in api.get("component_interfaces", []):
            for op in ci.get("operations", []):
                if_rows.append([
                    ci.get("component_ref"), ci.get("role"), op.get("name"),
                    op.get("raises"), op.get("behavior"),
                ])
        lines.append(_table(["Component", "役割", "操作", "送出例外", "振る舞い"], if_rows))
    else:
        lines.append("_C3 API Contract が未生成です。_\n")

    # --- C3 Dynamic ---
    lines.append("---\n\n## 動的フロー（C3 Dynamic）\n")
    dyn = bundle.c3_dynamic
    if dyn:
        seq_md = _build_sequence_diagram(dyn)
        if seq_md:
            lines.append(seq_md)
        elif bundle.c3_dynamic_diagram:
            lines.append(_diagram_block(bundle.c3_dynamic_diagram.replace("endrect", "end")))

        for flow in dyn.get("flows", []):
            lines.append(
                f"### {flow.get('id')}: {flow.get('name')} "
                f"（要件: `{flow.get('requirement_ref', '-')}` / API: `{flow.get('api_ref', '-')}` / 種別: `{flow.get('kind', '-')}`）\n"
            )
            lines.append(_table(
                ["#", "From", "To", "アクション", "詳細"],
                [[s.get("step"), s.get("from"), s.get("to"), s.get("action"), s.get("detail")] for s in flow.get("steps", [])],
            ))
            if flow.get("result"):
                lines.append(f"- **結果:** {flow['result']}\n")
    else:
        lines.append("_C3 Dynamic が未生成です。_\n")

    lines.append(_nav())
    return "\n".join(lines)


def render_container(bundle: SpecBundle, slug: str) -> str:
    lines = [_nav("../INDEX.md"), f"# 04. コンテナ詳細: `{slug}`\n"]

    # --- C3 Backend ---
    be = bundle.c3_backends.get(slug, {})
    if be:
        lines.append(f"## C3 コンポーネント構成（{be.get('container_name', slug)} / `{be.get('container_ref', '-')}`）\n")
        if slug in bundle.c3_backend_diagrams:
            lines.append(_diagram_block(bundle.c3_backend_diagrams[slug]))
        lines.append("### コンポーネント一覧\n")
        lines.append(_table(
            ["ID", "名称", "責務", "提供機能"],
            [
                [c.get("id"), c.get("name"), c.get("responsibility"), c.get("provided_capabilities")]
                for c in be.get("components", [])
            ],
        ))
        lines.append("### コンポーネント間依存\n")
        lines.append(_table(
            ["From", "To", "説明"],
            [[d.get("from"), d.get("to"), d.get("description")] for d in be.get("dependencies", [])],
        ))
        lines.append("### 外部インタラクション\n")
        lines.append(_table(
            ["Component", "外部対象", "方向", "説明"],
            [
                [x.get("component_id"), x.get("external_ref"), x.get("direction"), x.get("description")]
                for x in be.get("external_interactions", [])
            ],
        ))
        if be.get("design_decisions"):
            lines.append("### 設計判断\n")
            lines.append(_table(
                ["トピック", "決定事項", "根拠"],
                [[d.get("topic"), d.get("decision"), d.get("rationale")] for d in be["design_decisions"]],
            ))
        lines.append(_render_handoff("C3.5 への引き継ぎ事項", be.get("c3_5_handoff", {})))

    # --- C4 File Map ---
    fm = bundle.c4_file_maps.get(slug, {})
    if fm:
        lines.append("---\n\n## C4-1 ファイル配置マップ\n")
        file_list = fm.get("modules") or fm.get("files") or []
        if isinstance(file_list, list) and file_list and isinstance(file_list[0], dict):
            lines.append(_table(
                ["Slug", "ファイルパス", "役割", "Component", "依存先", "責務"],
                [
                    [
                        m.get("slug"), f"`{m.get('file_path', '-')}`", m.get("role"),
                        m.get("component_ref"), m.get("depends_on"), m.get("responsibility"),
                    ]
                    for m in file_list
                ],
            ))
        else:
            lines.append(_kv_table(fm))

    # --- C4 Module Specs ---
    mods = bundle.c4_modules.get(slug, [])
    if mods:
        lines.append("---\n\n## C4-2 モジュール詳細仕様\n")
        for mod in mods:
            lines.append(
                f"### `{mod.get('file_path', mod.get('slug', '-'))}` "
                f"（Component: `{mod.get('component_ref', '-')}` / Role: `{mod.get('role', '-')}`）\n"
            )
            if mod.get("summary"):
                lines.append(f"{mod['summary']}\n")
            if mod.get("constants"):
                lines.append("#### 定数\n")
                lines.append(_table(
                    ["名前", "型", "値", "説明"],
                    [[c.get("name"), c.get("type"), c.get("value"), c.get("description")] for c in mod["constants"]],
                ))
            if mod.get("classes"):
                lines.append("#### クラス\n")
                for cls in mod["classes"]:
                    desc = cls.get("summary") or cls.get("description") or ""
                    if desc:
                        lines.append(f"- **`{cls.get('name')}`**: {desc}")
                    else:
                        lines.append(f"- **`{cls.get('name')}`**")
                    methods = cls.get("methods", [])
                    if methods:
                        lines.append("\n" + _table(
                            ["メソッド", "引数", "戻り値", "例外", "振る舞い"],
                            [[m.get("name"), m.get("params"), m.get("returns"), m.get("raises"), m.get("behavior")] for m in methods],
                        ))
                lines.append("")
            if mod.get("functions"):
                lines.append("#### 関数\n")
                lines.append(_table(
                    ["関数名", "引数", "戻り値", "送出例外", "振る舞い"],
                    [
                        [f.get("name"), f.get("params"), f.get("returns"), f.get("raises"), f.get("behavior")]
                        for f in mod["functions"]
                    ],
                ))
            if mod.get("sql_statements"):
                lines.append("#### SQL 定義\n")
                for sql in mod["sql_statements"]:
                    if isinstance(sql, dict):
                        lines.append(f"- **{sql.get('name', 'SQL')}**: `{sql.get('sql') or sql.get('query') or sql}`")
                    else:
                        lines.append(f"- `{sql}`")
                lines.append("")

    lines.append("\n" + _nav("../INDEX.md"))
    return "\n".join(lines)


def render_test_and_traceability(bundle: SpecBundle) -> str:
    lines = [_nav(), "# 05. テスト計画・要件トレーサビリティ\n"]

    # --- 要件トレーサビリティマトリクス ---
    lines.append("## 要件トレーサビリティマトリクス\n")
    frs = bundle.req.get("functional_requirements", [])
    endpoints = bundle.c3_api_contract.get("endpoints", [])
    flows = bundle.c3_dynamic.get("flows", [])

    # テスト計画から requirement_ref を持つケースを柔軟に収集
    test_cases_by_req: dict[str, list[str]] = {}
    for plan in bundle.test_plans.values():
        for key in ("integration_test_cases", "integration_tests", "test_cases", "unit_test_cases"):
            cases = plan.get(key, [])
            if not isinstance(cases, list):
                continue
            for tc in cases:
                if not isinstance(tc, dict):
                    continue
                ref = tc.get("requirement_ref")
                name = tc.get("name") or tc.get("id") or tc.get("test_name")
                if ref and name:
                    test_cases_by_req.setdefault(str(ref), []).append(str(name))

    trace_rows = []
    for fr in frs:
        fr_id = str(fr.get("id", ""))
        matched_apis = [
            f"`{ep.get('id')}` ({ep.get('method')} {ep.get('path')})"
            for ep in endpoints
            if ep.get("requirement_ref") == fr_id
        ]
        matched_flows = [
            f"`{fl.get('id')}` ({fl.get('name')})"
            for fl in flows
            if fl.get("requirement_ref") == fr_id
        ]
        matched_tests = [f"`{t}`" for t in test_cases_by_req.get(fr_id, [])]
        trace_rows.append([
            fr_id,
            fr.get("summary", "-"),
            "<br>".join(matched_apis) if matched_apis else "-",
            "<br>".join(matched_flows) if matched_flows else "-",
            "<br>".join(matched_tests) if matched_tests else "-",
        ])
    lines.append(_table(["要件ID", "要件概要", "対応 API", "対応動的フロー", "対応テストケース"], trace_rows))

    # --- テスト計画詳細（汎用レンダリング） ---
    lines.append("---\n\n## テスト計画詳細\n")
    if not bundle.test_plans:
        lines.append("_テスト計画（`05_test/*/plan/spec.yaml`）が未生成、または見つかりませんでした。_\n")
    else:
        for slug, plan in bundle.test_plans.items():
            lines.append(f"### コンテナ: `{slug}`\n")
            for k, v in plan.items():
                if k == "level":
                    continue
                lines.append(f"#### {k}\n")
                if isinstance(v, list) and v and isinstance(v[0], dict):
                    cols = list(dict.fromkeys(col for item in v for col in item.keys()))
                    lines.append(_table(cols, [[item.get(c) for c in cols] for item in v]))
                elif isinstance(v, list):
                    lines.append(_bullets(v))
                elif isinstance(v, dict):
                    lines.append(_kv_table(v))
                else:
                    lines.append(f"- {v}\n")

    lines.append(_nav())
    return "\n".join(lines)


def render_all_docs(bundle: SpecBundle) -> dict[str, str]:
    """SpecBundle から出力ファイル群（相対パス -> Markdown 本文）を生成する純粋関数。"""
    container_slugs = sorted(
        set(bundle.c3_backends.keys())
        | set(bundle.c4_file_maps.keys())
        | set(bundle.c4_modules.keys())
    )
    docs: dict[str, str] = {
        "INDEX.md": render_index(bundle, container_slugs),
        "01_requirements.md": render_requirements(bundle),
        "02_architecture.md": render_architecture(bundle),
        "03_data_and_api.md": render_data_and_api(bundle),
        "05_test_and_traceability.md": render_test_and_traceability(bundle),
    }
    for slug in container_slugs:
        docs[f"04_containers/{slug}.md"] = render_container(bundle, slug)
    return docs