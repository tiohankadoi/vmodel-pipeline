from __future__ import annotations

from typing import Any

from doc_gen.loader import SpecBundle
from doc_gen.renderers.markdown import Raw, bullets, diagram_block, esc, kv_table, nav, render_handoff, table


def _fmt_params(params: Any) -> Raw:
    if not params:
        return Raw("-")
    if isinstance(params, list):
        formatted: list[str] = []
        for p in params:
            if isinstance(p, dict):
                name = esc(p.get("name", ""))
                ptype = p.get("type")
                formatted.append(f"`{name}: {esc(ptype)}`" if ptype else f"`{name}`")
            else:
                formatted.append(f"`{esc(p)}`")
        return Raw("<br>".join(formatted) if formatted else "-")
    return Raw(esc(params))


def _fmt_imports(imports: list[dict[str, Any]]) -> list[str]:
    items: list[str] = []
    for imp in imports:
        if not isinstance(imp, dict):
            continue
        mod = imp.get("from", "")
        names = imp.get("names") or []
        if not mod:
            continue
        if names:
            items.append(f"`from {mod} import {', '.join(str(n) for n in names)}`")
        else:
            items.append(f"`import {mod}`")
    return items


def _render_c3_backend(bundle: SpecBundle, slug: str) -> list[str]:
    be = bundle.c3_backends.get(slug, {})
    if not be:
        return []
    lines = [f"## C3 コンポーネント構成（{be.get('container_name', slug)} / `{be.get('container_ref', '-')}`）\n"]
    if slug in bundle.c3_backend_diagrams:
        lines.append(diagram_block(bundle.c3_backend_diagrams[slug]))
    lines.append("### コンポーネント一覧\n")
    lines.append(table(
        ["ID", "名称", "責務", "提供機能"],
        [
            [c.get("id"), c.get("name"), c.get("responsibility"), c.get("provided_capabilities")]
            for c in be.get("components", [])
        ],
    ))
    lines.append("### コンポーネント間依存\n")
    lines.append(table(
        ["From", "To", "説明"],
        [[d.get("from"), d.get("to"), d.get("description")] for d in be.get("dependencies", [])],
    ))
    lines.append("### 外部インタラクション\n")
    lines.append(table(
        ["Component", "外部対象", "方向", "説明"],
        [
            [x.get("component_id"), x.get("external_ref"), x.get("direction"), x.get("description")]
            for x in be.get("external_interactions", [])
        ],
    ))
    if be.get("design_decisions"):
        lines.append("### 設計判断\n")
        lines.append(table(
            ["トピック", "決定事項", "根拠"],
            [[d.get("topic"), d.get("decision"), d.get("rationale")] for d in be["design_decisions"]],
        ))
    lines.append(render_handoff("C3.5 への引き継ぎ事項", be.get("c3_5_handoff", {})))
    return lines


def _render_class_spec(cls: dict[str, Any]) -> list[str]:
    meta_parts: list[str] = []
    if cls.get("kind"):
        meta_parts.append(f"種別: `{cls['kind']}`")
    if cls.get("bases"):
        meta_parts.append("継承: " + ", ".join(f"`{b}`" for b in cls["bases"]))
    suffix = f" （{' / '.join(meta_parts)}）" if meta_parts else ""

    lines = [f"##### `{cls.get('name', '-')}`{suffix}\n"]
    doc = cls.get("doc") or cls.get("summary") or cls.get("description") or ""
    behavior = cls.get("behavior") or ""
    if doc:
        lines.append(f"{doc}\n")
    if behavior and behavior != doc:
        lines.append(f"- **振る舞い:** {behavior}\n")

    attrs = [a for a in (cls.get("attributes") or cls.get("fields") or []) if isinstance(a, dict)]
    if attrs:
        if any(a.get("description") for a in attrs):
            lines.append(table(
                ["属性", "型", "説明"],
                [[a.get("name"), f"`{a.get('type', '-')}`", a.get("description")] for a in attrs],
            ))
        else:
            lines.append(table(
                ["属性", "型"],
                [[a.get("name"), f"`{a.get('type', '-')}`"] for a in attrs],
            ))

    methods = cls.get("methods") or []
    if methods:
        lines.append(table(
            ["メソッド", "引数", "戻り値", "送出例外", "振る舞い"],
            [
                [
                    m.get("name"),
                    _fmt_params(m.get("params")),
                    f"`{m.get('returns', '-')}`" if m.get("returns") else "-",
                    m.get("raises"),
                    m.get("behavior") or m.get("description"),
                ]
                for m in methods
            ],
        ))
    return lines


def _render_module_spec(mod: dict[str, Any]) -> list[str]:
    lines = [
        f"### `{mod.get('file_path', mod.get('slug', '-'))}` "
        f"（Component: `{mod.get('component_ref', '-')}` / Role: `{mod.get('role', '-')}`）\n"
    ]
    if mod.get("summary"):
        lines.append(f"{mod['summary']}\n")

    imp_items = _fmt_imports(mod.get("imports") or [])
    if imp_items:
        lines.append("#### インポート\n")
        lines.append(bullets(imp_items))

    if mod.get("constants"):
        lines.append("#### 定数\n")
        lines.append(table(
            ["名前", "型", "値", "説明"],
            [[c.get("name"), c.get("type"), c.get("value"), c.get("description")] for c in mod["constants"]],
        ))

    if mod.get("classes"):
        lines.append("#### クラス\n")
        for cls in mod["classes"]:
            lines.extend(_render_class_spec(cls))

    if mod.get("functions"):
        lines.append("#### 関数\n")
        lines.append(table(
            ["関数名", "引数", "戻り値", "送出例外", "振る舞い"],
            [
                [
                    f.get("name"),
                    _fmt_params(f.get("params")),
                    f"`{f.get('returns', '-')}`" if f.get("returns") else "-",
                    f.get("raises"),
                    f.get("behavior") or f.get("description"),
                ]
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

    return lines


def render_container(bundle: SpecBundle, slug: str) -> str:
    lines = [nav("../INDEX.md"), f"# 04. コンテナ詳細: `{slug}`\n"]
    lines.extend(_render_c3_backend(bundle, slug))

    fm = bundle.c4_file_maps.get(slug, {})
    file_order: dict[str, int] = {}
    if fm:
        lines.append("---\n\n## C4-1 ファイル配置マップ\n")
        file_list = fm.get("files") or fm.get("modules") or []
        if isinstance(file_list, list) and file_list and isinstance(file_list[0], dict):
            file_order = {str(m.get("slug")): i for i, m in enumerate(file_list) if m.get("slug")}
            lines.append(table(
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
            lines.append(kv_table(fm))

    mods = bundle.c4_modules.get(slug, [])
    if mods:
        sorted_mods = sorted(
            mods,
            key=lambda m: (file_order.get(str(m.get("slug", "")), 9999), str(m.get("file_path", ""))),
        )
        lines.append("---\n\n## C4-2 モジュール詳細仕様\n")
        for mod in sorted_mods:
            lines.extend(_render_module_spec(mod))

    lines.append("\n" + nav("../INDEX.md"))
    return "\n".join(lines)