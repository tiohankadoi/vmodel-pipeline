from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from doc_gen.loader import SpecBundle
from doc_gen.renderers.markdown import bullets, diagram_block, kv_table, nav, render_handoff, table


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
    lines.append(table(["章", "ドキュメント", "主な内容"], toc_rows))

    if bundle.stage_statuses:
        lines.append("## ステージ検証ステータス一覧\n")
        sorted_statuses = sorted(
            bundle.stage_statuses,
            key=lambda st: str(st.get("stage", st.get("_path", ""))),
        )
        st_rows = [
            [
                st.get("stage", st.get("_path", "-")),
                st.get("status", "-"),
                st.get("attempt", "-"),
                st.get("reason", "-"),
            ]
            for st in sorted_statuses
        ]
        lines.append(table(["ステージ", "判定", "試行回数", "理由"], st_rows))

    return "\n".join(lines)


def render_requirements(bundle: SpecBundle) -> str:
    req = bundle.req
    lines = [nav(), "# 01. 要件定義\n"]
    if not req:
        lines.append("_`input/req.yaml` が見つかりませんでした。_\n")
        return "\n".join(lines)

    project = req.get("project", {})
    if project:
        lines.append("## プロジェクト概要\n")
        lines.append(kv_table(project, {"name": "プロジェクト名", "purpose": "目的", "app_type": "アプリ種別"}))

    lines.append("## アクター\n")
    lines.append(table(
        ["ID", "名称", "説明"],
        [[a.get("id"), a.get("name"), a.get("description")] for a in req.get("actors", [])],
    ))

    if req.get("external_systems"):
        lines.append("## 外部システム\n")
        lines.append(bullets(req["external_systems"]))

    lines.append("## 機能要件\n")
    lines.append(table(
        ["ID", "概要", "詳細", "受け入れ基準"],
        [[f.get("id"), f.get("summary"), f.get("detail"), f.get("acceptance")] for f in req.get("functional_requirements", [])],
    ))

    constraints = req.get("constraints", {})
    if constraints:
        lines.append("## 技術・開発制約\n")
        base_constraints = {k: v for k, v in constraints.items() if k != "other"}
        if base_constraints:
            lines.append(kv_table(base_constraints, {
                "preferred_stack": "採用スタック",
                "persistence": "永続化",
                "auth": "認証",
            }))
        if constraints.get("other"):
            lines.append("### その他の制約\n")
            lines.append(bullets(constraints["other"]))

    lines.append("## スコープ外\n")
    lines.append(bullets(req.get("out_of_scope", [])))

    lines.append("## 完了基準（Done Criteria）\n")
    lines.append(bullets(req.get("done_criteria", [])))
    lines.append("\n" + nav())
    return "\n".join(lines)


def render_architecture(bundle: SpecBundle) -> str:
    lines = [nav(), "# 02. システム / コンテナ構成（C1・C2）\n"]

    lines.append("## C1: システムコンテキスト\n")
    c1 = bundle.c1
    if c1:
        if c1.get("system"):
            lines.append(kv_table(c1["system"], {"id": "システムID", "name": "システム名", "responsibility": "責務"}))
        if bundle.c1_diagram:
            lines.append("### システムコンテキスト図\n")
            lines.append(diagram_block(bundle.c1_diagram))
        lines.append("### アクター\n")
        lines.append(table(
            ["ID", "名称", "インタラクション"],
            [[a.get("id"), a.get("name"), a.get("interaction")] for a in c1.get("actors", [])],
        ))
        lines.append("### 関連（Relationships）\n")
        lines.append(table(
            ["From", "To", "説明"],
            [[r.get("from"), r.get("to"), r.get("description")] for r in c1.get("relationships", [])],
        ))
        bounds = c1.get("boundaries", {})
        if bounds:
            lines.append("### スコープ境界\n")
            lines.append("**対象範囲（In Scope）**\n")
            lines.append(bullets(bounds.get("in_scope", [])))
            lines.append("**対象外（Out of Scope）**\n")
            lines.append(bullets(bounds.get("out_of_scope", [])))
        lines.append(render_handoff("C2 への引き継ぎ事項", c1.get("c2_handoff", {})))
    else:
        lines.append("_C1 仕様が未生成です。_\n")

    lines.append("---\n\n## C2: コンテナ構成\n")
    c2 = bundle.c2
    if c2:
        if bundle.c2_diagram:
            lines.append("### コンテナ構成図\n")
            lines.append(diagram_block(bundle.c2_diagram))
        lines.append("### コンテナ一覧\n")
        lines.append(table(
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
        lines.append(table(
            ["From", "To", "プロトコル", "説明"],
            [[r.get("from"), r.get("to"), r.get("protocol"), r.get("description")] for r in c2.get("relationships", [])],
        ))
        if c2.get("persistence_policy"):
            lines.append("### 永続化方針\n")
            lines.append(kv_table(c2["persistence_policy"], {
                "storage": "ストレージ",
                "configurability": "設定・切り替え",
                "connection_management": "接続・トランザクション管理",
                "data_boundary": "データ境界",
            }))
        lines.append(render_handoff("C3 への引き継ぎ事項", c2.get("c3_handoff", {})))
    else:
        lines.append("_C2 仕様が未生成です。_\n")

    lines.append("\n" + nav())
    return "\n".join(lines)