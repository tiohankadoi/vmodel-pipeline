from __future__ import annotations

from typing import Any

from doc_gen.loader import SpecBundle
from doc_gen.renderers.markdown import Raw, bullets, esc, kv_table, nav, table


def _fmt_unit_test_cases(cases: Any) -> Raw:
    if not cases:
        return Raw("-")
    if isinstance(cases, list):
        parts: list[str] = []
        for tc in cases:
            if isinstance(tc, dict):
                name = esc(tc.get("name", "-"))
                scenario = esc(tc.get("scenario", ""))
                expected = esc(tc.get("expected", ""))
                entry = f"**`{name}`**"
                if scenario and scenario != "-":
                    entry += f": {scenario}"
                if expected and expected != "-":
                    entry += f"（期待: {expected}）"
                parts.append(entry)
            else:
                parts.append(esc(tc))
        return Raw("<br>".join(parts) if parts else "-")
    return Raw(esc(cases))


def _render_traceability_matrix(bundle: SpecBundle) -> list[str]:
    frs = bundle.req.get("functional_requirements", [])
    endpoints = bundle.c3_api_contract.get("endpoints", [])
    flows = bundle.c3_dynamic.get("flows", [])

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
            Raw("<br>".join(matched_apis)) if matched_apis else "-",
            Raw("<br>".join(matched_flows)) if matched_flows else "-",
            Raw("<br>".join(matched_tests)) if matched_tests else "-",
        ])

    return [
        "## 要件トレーサビリティマトリクス\n",
        table(["要件ID", "要件概要", "対応 API", "対応動的フロー", "対応テストケース"], trace_rows),
    ]


def _render_plan_detail(slug: str, plan: dict[str, Any]) -> list[str]:
    lines = [f"### コンテナ: `{slug}`\n"]
    handled_keys = {"level", "container_slug"}

    conftest = plan.get("conftest_contract")
    if isinstance(conftest, dict):
        handled_keys.add("conftest_contract")
        lines.append("#### テスト基盤契約（`conftest.py`）\n")
        if conftest.get("db_isolation_strategy"):
            lines.append(f"- **DB 分離戦略:** {conftest['db_isolation_strategy']}\n")
        fixtures = conftest.get("fixtures")
        if isinstance(fixtures, list) and fixtures and isinstance(fixtures[0], dict):
            lines.append(table(
                ["Fixture 名", "スコープ", "用途"],
                [[f"`{fx.get('name', '-')}`", fx.get("scope"), fx.get("purpose")] for fx in fixtures],
            ))
        extra = {k: v for k, v in conftest.items() if k not in {"db_isolation_strategy", "fixtures"}}
        if extra:
            lines.append(kv_table(extra))

    unit_targets = plan.get("unit_test_targets")
    if isinstance(unit_targets, list) and unit_targets and isinstance(unit_targets[0], dict):
        handled_keys.add("unit_test_targets")
        lines.append("#### 単体テスト対象\n")
        lines.append(table(
            ["Slug", "モジュールパス", "モック方針", "テストケース"],
            [
                [
                    t.get("slug"),
                    f"`{t.get('module_path', '-')}`",
                    t.get("mock_policy"),
                    _fmt_unit_test_cases(t.get("test_cases")),
                ]
                for t in unit_targets
            ],
        ))

    int_cases = plan.get("integration_test_cases")
    if isinstance(int_cases, list) and int_cases and isinstance(int_cases[0], dict):
        handled_keys.add("integration_test_cases")
        lines.append("#### 結合テストケース\n")
        lines.append(table(
            ["テスト名", "要件", "エンドポイント", "シナリオ", "期待Status", "検証内容"],
            [
                [
                    f"`{tc.get('name', '-')}`",
                    tc.get("requirement_ref"),
                    f"`{tc.get('endpoint', '-')}`",
                    tc.get("scenario"),
                    tc.get("expected_status"),
                    tc.get("expected_check"),
                ]
                for tc in int_cases
            ],
        ))

    for k, v in plan.items():
        if k in handled_keys:
            continue
        lines.append(f"#### {k}\n")
        if isinstance(v, list) and v and isinstance(v[0], dict):
            cols = list(dict.fromkeys(col for item in v for col in item.keys()))
            lines.append(table(cols, [[item.get(c) for c in cols] for item in v]))
        elif isinstance(v, list):
            lines.append(bullets(v))
        elif isinstance(v, dict):
            lines.append(kv_table(v))
        else:
            lines.append(f"- {v}\n")

    return lines


def render_test_and_traceability(bundle: SpecBundle) -> str:
    lines = [nav(), "# 05. テスト計画・要件トレーサビリティ\n"]
    lines.extend(_render_traceability_matrix(bundle))
    lines.append("---\n\n## テスト計画詳細\n")
    if not bundle.test_plans:
        lines.append("_テスト計画（`05_test/*/plan/spec.yaml`）が未生成、または見つかりませんでした。_\n")
    else:
        for slug, plan in bundle.test_plans.items():
            lines.extend(_render_plan_detail(slug, plan))
    lines.append("\n" + nav())
    return "\n".join(lines)