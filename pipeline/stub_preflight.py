from __future__ import annotations

import builtins
import sys
import tempfile
from pathlib import Path
from typing import Any

from linter_runner import run_linters
from spec_loader import file_path_to_module, load_project_blueprint, parse_module_spec
from stub_generator import _render_module_stub


def analyze_c3_api_contract(root: Path, data: dict[str, Any]) -> list[str]:
    """C3 API契約の段階で、Ruff (N818) と矛盾するカスタム例外名を事前に弾く。"""
    errors: list[str] = []
    for ci in data.get("component_interfaces") or []:
        if not isinstance(ci, dict):
            continue
        cref = str(ci.get("component_ref", "")).strip()
        for op in ci.get("operations") or []:
            if not isinstance(op, dict):
                continue
            op_name = str(op.get("name", "")).strip()
            for raw_exc in op.get("raises") or []:
                exc = str(raw_exc).strip()
                if not exc or "." in exc or hasattr(builtins, exc):
                    continue
                if not exc.endswith("Error"):
                    errors.append(
                        f"{cref}.{op_name} の送出例外 '{exc}' は PEP8 (Ruff N818) に従い"
                        f"末尾を 'Error' にしてください（例: '{exc.removesuffix('Exception')}Error'）"
                    )
    return errors


def analyze_c4_stub_lint(
    root: Path,
    data: dict[str, Any],
    target_item: dict[str, Any] | None = None,
) -> list[str]:
    """C4-2 モジュール仕様を仮スタブ化し、名前衝突・重複定義・Ruff 検証を事前実行する。"""
    errors: list[str] = []
    mod = parse_module_spec(data)
    c_slug = mod.container_slug or str((target_item or {}).get("container_slug", "")).strip()
    bp = load_project_blueprint(root, container_slug=c_slug)
    cb = bp.containers.get(c_slug)

    # 1. import シンボルと自ファイル定義名の衝突チェック（F811 対策）
    imported_symbols = {name for imp in mod.imports for name in imp.names}
    collisions = sorted(imported_symbols & mod.exported_symbols)
    if collisions:
        errors.append(
            f"自ファイルの定義名 {collisions} が imports のシンボル名と衝突しています（Ruff F811）。"
            "import 元の関数はクラスメソッド経由で呼ぶか、モジュール単位（names: []）で import して名前衝突を解消してください"
        )

    # 2. 他モジュールで定義済みのクラスの再定義禁止（例外や DTO の二重定義対策）
    if cb and cb.modules:
        other_classes: dict[str, str] = {}
        for other_slug, other_spec in cb.modules.items():
            if other_slug == mod.slug:
                continue
            other_mod = file_path_to_module(other_spec.file_path) or other_slug
            for cls in other_spec.classes:
                if isinstance(cls, dict) and cls.get("name"):
                    other_classes[str(cls["name"]).strip()] = other_mod

        for cls in mod.classes:
            if not isinstance(cls, dict) or not cls.get("name"):
                continue
            cname = str(cls["name"]).strip()
            if cname in other_classes:
                errors.append(
                    f"クラス '{cname}' は既に '{other_classes[cname]}' で定義されています。"
                    "このファイルで再定義せず、定義元から import してください"
                )

    # 2.5. 型アノテーションへのローカルモジュールパス直接指定を禁止（例: repository: app.repository）
    if cb and cb.files:
        local_mod_names = sorted(cb.files_by_module.keys(), key=len, reverse=True)
        type_fields: list[tuple[str, str]] = []
        for c in mod.constants:
            if isinstance(c, dict) and c.get("type"):
                type_fields.append((f"constants.{c.get('name', '')}", str(c["type"])))
        for cls in mod.classes:
            if not isinstance(cls, dict):
                continue
            cname = str(cls.get("name", ""))
            for a in cls.get("attributes") or []:
                if isinstance(a, dict) and a.get("type"):
                    type_fields.append((f"{cname}.{a.get('name', '')}", str(a["type"])))
            for m in cls.get("methods") or []:
                if not isinstance(m, dict):
                    continue
                mname = str(m.get("name", ""))
                if m.get("returns"):
                    type_fields.append((f"{cname}.{mname} -> returns", str(m["returns"])))
                for p in m.get("params") or []:
                    if isinstance(p, dict) and p.get("type"):
                        type_fields.append((f"{cname}.{mname}({p.get('name', '')})", str(p["type"])))
        for fn in mod.functions:
            if not isinstance(fn, dict):
                continue
            fname = str(fn.get("name", ""))
            if fn.get("returns"):
                type_fields.append((f"{fname} -> returns", str(fn["returns"])))
            for p in fn.get("params") or []:
                if isinstance(p, dict) and p.get("type"):
                    type_fields.append((f"{fname}({p.get('name', '')})", str(p["type"])))

        for loc, t_expr in type_fields:
            for mod_name in local_mod_names:
                if mod_name == t_expr.strip() or f"{mod_name}]" in t_expr or f"{mod_name} |" in t_expr:
                    errors.append(
                        f"{loc} の型 '{t_expr}' にモジュール名 '{mod_name}' が直接指定されています。"
                        "Python ではモジュール名を型注釈にできません。"
                        "依存先がトップレベル関数群の場合はコンストラクタ引数で受け取らず、from import した関数を直接呼び出す設計にしてください"
                    )
                    break

    # 3. 1ファイル仮スタブを生成して config/linters.yaml の Linter（Ruff 等）を実行
    rel_path = mod.file_path or f"{mod.slug}.py"
    with tempfile.TemporaryDirectory(prefix="vmodel_preflight_") as tmp:
        tmp_root = Path(tmp)
        stub_path = tmp_root / rel_path
        stub_path.parent.mkdir(parents=True, exist_ok=True)
        stub_path.write_text(_render_module_stub(data), encoding="utf-8")

        errors.extend(
            run_linters(
                root=root,
                target_dir=tmp_root,
                phase="stub",
                language="python",
                python_bin=sys.executable,
            )
        )

    return errors