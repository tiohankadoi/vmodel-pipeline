from __future__ import annotations

from pathlib import Path
from typing import Any

from io_store import read_structured
from linter_runner import load_naming_conventions
from spec_loader import load_project_blueprint
from stage_resolver import load_options, resolve_dist_dir


def _read_text_item(path: Path, display_path: str, purpose: str) -> dict[str, Any] | None:
    if not path.exists():
        return None
    return {
        "path": display_path,
        "purpose": purpose,
        "content": path.read_text(encoding="utf-8"),
    }


def _read_yaml_item(path: Path, display_path: str, purpose: str) -> dict[str, Any] | None:
    if not path.exists():
        return None
    return {
        "path": display_path,
        "purpose": purpose,
        "content": read_structured(path),
    }


def _detect_container_language(root: Path, container_slug: str) -> str:
    """C2 仕様の technology から対象コンテナの実装言語を判定する（既定: python）。"""
    c2_path = root / "output" / "specs" / "02_c2" / "spec.yaml"
    if not c2_path.exists():
        return "python"
    c2_data = read_structured(c2_path)
    if not isinstance(c2_data, dict):
        return "python"

    for c in c2_data.get("containers") or []:
        if not isinstance(c, dict):
            continue
        if str(c.get("slug", "")).strip() != container_slug:
            continue
        tech = str(c.get("technology", "")).lower()
        if any(k in tech for k in ("typescript", "vue", "react", "next", "node")):
            return "typescript"
        if "python" in tech or "fastapi" in tech:
            return "python"
    return "python"


def _detect_impl_roles(
    root: Path,
    item: dict[str, Any],
    spec_content: dict[str, Any] | None,
) -> list[str]:
    """対象モジュールに適用すべき役割タグ一覧を判定する。"""
    roles: list[str] = []
    role = str(item.get("role", "")).strip().lower()
    slug = str(item.get("slug", "")).strip().lower()
    comp_ref = str(item.get("component_ref", "")).strip()
    resp = str(item.get("responsibility", ""))

    if role == "entrypoint":
        roles.append("entrypoint")

    # API 契約からルーター担当コンポーネントを判定
    api_path = root / "output" / "specs" / "03_c3" / "api_contract" / "spec.yaml"
    handler_comps: set[str] = set()
    if api_path.exists():
        api_data = read_structured(api_path)
        if isinstance(api_data, dict):
            for ep in api_data.get("endpoints") or []:
                if isinstance(ep, dict) and ep.get("handler_component"):
                    handler_comps.add(str(ep["handler_component"]).strip())

    if (comp_ref and comp_ref in handler_comps) or (role == "component" and "router" in slug):
        roles.append("router")

    # 例外ハンドラ担当を判定
    fn_names = {
        str(fn.get("name", "")).strip()
        for fn in ((spec_content or {}).get("functions") or [])
        if isinstance(fn, dict)
    }
    if role == "component" and (
        "exception_handler" in slug
        or "例外ハンドラ" in resp
        or "handle_exception" in fn_names
    ):
        roles.append("exception_handler")

    # DB / SQL 担当を判定
    imports = (spec_content or {}).get("imports") or []
    uses_sqlite = any(
        isinstance(imp, dict) and str(imp.get("from", "")).strip() == "sqlite3"
        for imp in imports
    )
    has_sql = bool((spec_content or {}).get("sql_statements"))
    if has_sql or uses_sqlite or slug in {"db", "db_manager", "database"} or "repository" in slug:
        roles.append("database")

    # 通常クラス（Pydantic / Exception / Protocol 以外）を持つ場合のみ DI 初期化ルールを適用
    classes = (spec_content or {}).get("classes") or []
    has_plain_class = any(
        isinstance(cls, dict) and str(cls.get("kind", "class")).strip() == "class"
        for cls in classes
    )
    if has_plain_class:
        roles.append("class_based")

    return list(dict.fromkeys(roles))


def _load_impl_rules(root: Path, language: str, active_roles: list[str]) -> dict[str, Any]:
    """config/impl_rules.yaml から対象言語の共通ルールと該当役割ルールのみを抽出する。"""
    rules_path = root / "config" / "impl_rules.yaml"
    if not rules_path.exists():
        return {}
    raw = read_structured(rules_path)
    if not isinstance(raw, dict):
        return {}
    lang_cfg = (raw.get("languages") or {}).get(language)
    if not isinstance(lang_cfg, dict):
        return {}

    common_rules = [str(r) for r in (lang_cfg.get("common") or []) if str(r).strip()]
    role_map = lang_cfg.get("roles") or {}
    role_rules: dict[str, list[str]] = {}
    for rname in active_roles:
        entries = role_map.get(rname)
        if isinstance(entries, list) and entries:
            role_rules[rname] = [str(x) for x in entries if str(x).strip()]

    return {
        "language": language,
        "applied_roles": active_roles,
        "common_rules": common_rules,
        "role_specific_rules": role_rules,
    }


def build_impl_context_slices(root: Path, item: dict[str, Any]) -> list[dict[str, Any]]:
    """06_impl_code 向けにテスト仕様最優先の最小コンテキストを切り出す。"""
    c_slug = str(item.get("container_slug", "")).strip()
    slug = str(item.get("slug", "")).strip()
    comp_ref = str(item.get("component_ref", "")).strip()
    file_path = str(item.get("file_path", "")).strip()

    options = load_options(root)
    dist_dir = resolve_dist_dir(root, options)
    container_dir = dist_dir / c_slug
    language = _detect_container_language(root, c_slug)

    # 1. 対象モジュールの C4-2 仕様（役割判定にも使用するため先に読み込む）
    spec_path = (
        root / "output" / "specs" / "04_c4" / c_slug
        / "modules" / comp_ref / slug / "spec.yaml"
    )
    spec_item = _read_yaml_item(
        spec_path,
        spec_path.relative_to(root).as_posix(),
        "対象モジュールの C4-2 詳細設計仕様（責務・SQL・処理フローの根拠）",
    )
    spec_content = spec_item["content"] if (spec_item and isinstance(spec_item.get("content"), dict)) else None
    active_roles = _detect_impl_roles(root, item, spec_content)

    items: list[dict[str, Any]] = [
        {
            "path": f"slice://naming_conventions/{language}",
            "purpose": "遵守すべき命名規約",
            "content": load_naming_conventions(root, language=language),
        }
    ]

    impl_rules = _load_impl_rules(root, language, active_roles)
    if impl_rules:
        items.append(
            {
                "path": f"slice://impl_rules/{language}",
                "purpose": "対象言語・対象モジュールの役割に適用される実装規約（必ず遵守すること）",
                "content": impl_rules,
            }
        )

    if spec_item:
        items.append(spec_item)

    # 2. 対象モジュールの現行スタブコード
    stub_item = _read_text_item(
        container_dir / file_path,
        f"current://{c_slug}/{file_path}",
        "本実装へ置き換える対象モジュールの現行スタブ（公開クラス名・関数名・メソッド名は維持すること）",
    )
    if stub_item:
        items.append(stub_item)

    # 3. 依存先モジュールの最新実装コード（order_by_depends_on により本実装済み）
    bp = load_project_blueprint(root, container_slug=c_slug)
    cb = bp.containers.get(c_slug)
    if cb:
        for dep_slug in item.get("depends_on") or []:
            dep_entry = cb.files_by_slug.get(str(dep_slug).strip())
            if not dep_entry:
                continue
            dep_item = _read_text_item(
                container_dir / dep_entry.file_path,
                f"impl://{c_slug}/{dep_entry.file_path}",
                f"依存先モジュール（{dep_entry.slug}）の最新実装コード（import や呼び出し方はこれに厳密一致させること）",
            )
            if dep_item:
                items.append(dep_item)

    # 4. conftest.py（一時DB差し替えや monkeypatch フックポイントの確認用）
    conftest_item = _read_text_item(
        container_dir / "tests" / "conftest.py",
        f"tests://{c_slug}/tests/conftest.py",
        "テスト環境設定（monkeypatch 対象やキャッシュリセット属性などの前提を必ず満たすこと）",
    )
    if conftest_item:
        items.append(conftest_item)

    # 5. 対応する単体テストコード（最優先の受け入れ仕様）
    unit_test_path = container_dir / "tests" / "unit" / f"test_{slug}.py"
    unit_item = _read_text_item(
        unit_test_path,
        f"tests://{c_slug}/tests/unit/test_{slug}.py",
        "【最優先の受け入れ仕様】この単体テストを全件 PASS させること",
    )
    if unit_item:
        items.append(unit_item)

    # 6. ルーター・エントリポイント・例外ハンドラ（または単体テスト非対象）には API 結合テストと契約を渡す
    if any(r in active_roles for r in ("router", "entrypoint", "exception_handler")) or unit_item is None:
        api_test_item = _read_text_item(
            container_dir / "tests" / "integration" / "test_api.py",
            f"tests://{c_slug}/tests/integration/test_api.py",
            "【最優先の受け入れ仕様】API 結合テスト（エンドポイント・HTTPステータス・エラーJSON構造を必ず満たすこと）",
        )
        if api_test_item:
            items.append(api_test_item)

        for p, disp, purpose in (
            (
                root / "output" / "specs" / "03_c3" / "api_contract" / "spec.yaml",
                "output/specs/03_c3/api_contract/spec.yaml",
                "API 契約・HTTP ステータス・エラーレスポンス形式",
            ),
            (
                root / "output" / "specs" / "03_c3" / "data_models" / "spec.yaml",
                "output/specs/03_c3/data_models/spec.yaml",
                "リクエスト/レスポンス JSON フィールド定義",
            ),
        ):
            entry = _read_yaml_item(p, disp, purpose)
            if entry:
                items.append(entry)

    return items