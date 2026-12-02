from __future__ import annotations

import builtins
from pathlib import Path
from typing import Any

from io_store import read_structured
from spec_loader import load_library_policy


def _load_db_specs_by_ref(root: Path) -> dict[str, dict[str, Any]]:
    """database/*/spec.yaml を container_ref（例: CNT_02）をキーにして読み込む。"""
    db_by_ref: dict[str, dict[str, Any]] = {}
    for p in sorted(root.glob("output/specs/03_c3/database/*/spec.yaml")):
        data = read_structured(p) or {}
        cref = str(data.get("container_ref", "")).strip()
        if cref:
            db_by_ref[cref] = data
    return db_by_ref


def _detect_container_language(root: Path, container_slug: str = "") -> str:
    """C2 の technology 記述から対象コンテナの言語キー（python 等）を判定する。"""
    c2_path = root / "output" / "specs" / "02_c2" / "spec.yaml"
    if not c2_path.exists():
        return "python"
    c2 = read_structured(c2_path) or {}
    for c in c2.get("containers") or []:
        if not isinstance(c, dict):
            continue
        if container_slug and str(c.get("slug", "")).strip() != container_slug:
            continue
        tech = str(c.get("technology", "")).lower()
        if "typescript" in tech or "react" in tech or "vue" in tech or "next" in tech:
            return "typescript"
        if "python" in tech or "fastapi" in tech:
            return "python"
    return "python"


def build_language_convention_slice(root: Path, container_slug: str = "") -> dict[str, Any] | None:
    """config/linters.yaml から対象言語の命名規約スライスを生成する。"""
    linters_path = root / "config" / "linters.yaml"
    if not linters_path.exists():
        return None
    cfg = read_structured(linters_path) or {}
    lang = _detect_container_language(root, container_slug)
    lang_cfg = (cfg.get("languages") or {}).get(lang) or {}
    conventions = lang_cfg.get("naming_conventions")
    if not conventions:
        return None
    return {
        "path": f"slice://naming_conventions/{lang}",
        "purpose": "対象言語で必ず遵守すべき識別子・ファイル・操作名の命名規約（違反時は後続 Linter で不合格になります）",
        "content": conventions,
    }



def _extract_tables_for_dbs(
    dm_data: dict[str, Any], matched_dbs: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """連携先 DB が管理する entity_id に一致する物理テーブルのみ抽出する。"""
    entity_ids: set[str] = set()
    for db in matched_dbs:
        for ent in db.get("entities") or []:
            if isinstance(ent, dict) and ent.get("id"):
                entity_ids.add(str(ent["id"]).strip())

    all_tables = [t for t in (dm_data.get("database_tables") or []) if isinstance(t, dict)]
    if not entity_ids:
        return all_tables
    filtered = [t for t in all_tables if str(t.get("model_ref", "")).strip() in entity_ids]
    return filtered or all_tables


def _slice_for_c4_module(root: Path, item: dict[str, Any]) -> list[dict[str, Any]]:
    c_slug = str(item.get("container_slug", "")).strip()
    c_ref = str(item.get("container_ref", "")).strip()
    slug = str(item.get("slug", "")).strip()
    role = str(item.get("role", "")).strip()
    cref = str(item.get("component_ref", "")).strip()
    deps = {str(d).strip() for d in (item.get("depends_on") or []) if str(d).strip()}

    slices: list[dict[str, Any]] = []

    ## 1. 許可ライブラリ（モジュール名＋許可シンボル一覧）
    policy = load_library_policy(root)
    allowed_ext_map = {
        mod_name: list(meta.get("allowed_symbols") or [])
        for mod_name, meta in policy.external_libraries.items()
        if isinstance(meta, dict)
    }
    slices.append(
        {
            "path": "slice://allowed_libraries",
            "purpose": "使用可能な外部ライブラリと許可シンボル一覧（これ以外の外部 import は禁止）",
            "content": {
                "allow_stdlib": policy.allow_stdlib,
                "allowed_external_imports": allowed_ext_map,
            },
        }
    )

    # 1.5. 対象言語の命名規約（config/linters.yaml）
    lang_slice = build_language_convention_slice(root, c_slug)
    if lang_slice:
        slices.append(lang_slice)

    # 2. file_map（自ファイル＋直接依存先のみ）
    fm_path = root / "output" / "specs" / "04_c4" / c_slug / "file_map" / "spec.yaml"
    if fm_path.exists():
        fmap = read_structured(fm_path) or {}
        related_files = [
            {
                "slug": f.get("slug"),
                "file_path": f.get("file_path"),
                "role": f.get("role"),
                "component_ref": f.get("component_ref"),
                "depends_on": f.get("depends_on") or [],
            }
            for f in (fmap.get("files") or [])
            if isinstance(f, dict) and str(f.get("slug", "")).strip() in (deps | {slug})
        ]
        slices.append(
            {
                "path": "slice://file_map",
                "purpose": "対象ファイルと直接依存先のみのファイル配置",
                "content": {
                    "container_slug": c_slug,
                    "package_name": fmap.get("package_name", "app"),
                    "related_files": related_files,
                },
            }
        )

    # C3 仕様読み込み
    api_path = root / "output" / "specs" / "03_c3" / "api_contract" / "spec.yaml"
    dm_path = root / "output" / "specs" / "03_c3" / "data_models" / "spec.yaml"
    be_path = root / "output" / "specs" / "03_c3" / "backend" / c_slug / "spec.yaml"
    api_data = (read_structured(api_path) or {}) if api_path.exists() else {}
    dm_data = (read_structured(dm_path) or {}) if dm_path.exists() else {}
    be_data = (read_structured(be_path) or {}) if be_path.exists() else {}
    db_by_ref = _load_db_specs_by_ref(root)

    if_by_comp = {
        str(ci["component_ref"]).strip(): ci
        for ci in (api_data.get("component_interfaces") or [])
        if isinstance(ci, dict) and ci.get("component_ref")
    }

    # 3. コンポーネント担当ファイル：C3 の自身の契約と外部連携グラフから参照先を自動決定
    if cref and cref != "CROSS_CUTTING":
        comp_info = next(
            (c for c in (be_data.get("components") or []) if isinstance(c, dict) and str(c.get("id", "")).strip() == cref),
            {},
        )
        # 外部連携先 ID（external_interactions の out/in-edges）
        ext_edges = [
            ei for ei in (be_data.get("external_interactions") or [])
            if isinstance(ei, dict) and str(ei.get("component_id", "")).strip() == cref
        ]
        ext_refs = {str(ei.get("external_ref", "")).strip() for ei in ext_edges if ei.get("external_ref")}

        comp_slice: dict[str, Any] = {}
        if comp_info:
            comp_slice["component"] = comp_info
        if cref in if_by_comp:
            comp_slice["own_interface"] = if_by_comp[cref]

        # このコンポーネントが担当する外部エンドポイント（handler_component 一致）
        matched_eps = [
            ep for ep in (api_data.get("endpoints") or [])
            if isinstance(ep, dict) and str(ep.get("handler_component", "")).strip() == cref
        ]
        if matched_eps:
            comp_slice["base_path"] = api_data.get("base_path", "")
            comp_slice["endpoints"] = matched_eps

        # エンドポイント担当、または例外・エラーハンドリング担当の場合はエラー形式を添付
        own_role_text = " ".join([
            str(comp_info.get("name", "")),
            str(comp_info.get("responsibility", "")),
            str((if_by_comp.get(cref) or {}).get("role", "")),
        ]).lower()
        own_ops = (if_by_comp.get(cref) or {}).get("operations") or []
        handles_error = (
            any(k in own_role_text for k in ("例外", "エラー", "exception", "error"))
            or any(
                any(k in str(op.get("behavior", "")).lower() for k in ("エラーレスポンス", "error"))
                for op in own_ops
                if isinstance(op, dict)
            )
        )
        if (matched_eps or handles_error) and api_data.get("error_response_format"):
            comp_slice["error_response_format"] = api_data["error_response_format"]

        if comp_slice:
            slices.append(
                {
                    "path": f"slice://c3_component/{cref}",
                    "purpose": "対象コンポーネント自身の契約（依存先の公開インターフェースは別添の spec.yaml を参照）",
                    "content": comp_slice,
                }
            )

        # external_interactions で DB コンテナ（CNT_*）に繋がっている場合、
        # または DB 接続・DDL 初期化・永続化を担うコンポーネントの場合は物理テーブルと方針を添付
        linked_dbs = [db_by_ref[ref] for ref in sorted(ext_refs) if ref in db_by_ref]
        if not linked_dbs and db_by_ref:
            db_keywords = (
                "db", "database", "sqlite", "sql", "ddl",
                "repository", "データベース", "永続化", "接続", "テーブル",
            )
            op_text = " ".join(
                f"{op.get('name', '')} {op.get('behavior', '')}"
                for op in own_ops
                if isinstance(op, dict)
            ).lower()
            if any(k in slug.lower() or k in own_role_text or k in op_text for k in db_keywords):
                linked_dbs = [
                    db for db in db_by_ref.values()
                    if not c_ref
                    or any(
                        isinstance(ap, dict) and str(ap.get("caller_container", "")).strip() == c_ref
                        for ap in (db.get("access_patterns") or [])
                    )
                ] or list(db_by_ref.values())

        if linked_dbs:
            db_slice: dict[str, Any] = {
                "database_tables": _extract_tables_for_dbs(dm_data, linked_dbs),
                "migration_policy": dm_data.get("migration_policy") or {},
                "data_policies": [db.get("data_policies") for db in linked_dbs if db.get("data_policies")],
                "access_patterns": [
                    ap for db in linked_dbs for ap in (db.get("access_patterns") or [])
                ],
            }
            slices.append(
                {
                    "path": f"slice://c3_linked_db/{cref}",
                    "purpose": "接続先 DB コンテナの物理テーブル・方針・アクセスパターン（DDL・SQLのカラム名はこれに厳密一致させること）",
                    "content": db_slice,
                }
            )

    # 4. 横断モジュール（CROSS_CUTTING）：ロールごとに必要最小限のみ抽出
    elif role == "schema":
        slices.append(
            {
                "path": "slice://c3_schemas",
                "purpose": "data_models の論理モデルおよび DTO 定義（すべて pydantic_model として定義すること）",
                "content": {
                    "models": dm_data.get("models") or [],
                    "dtos": dm_data.get("dtos") or [],
                },
            }
        )

    elif role == "exception":
        custom_excs: set[str] = set()
        for ci in if_by_comp.values():
            for op in ci.get("operations") or []:
                for exc in (op.get("raises") or []) if isinstance(op, dict) else []:
                    e = str(exc).strip()
                    if e and "." not in e and not hasattr(builtins, e):
                        custom_excs.add(e)
        slices.append(
            {
                "path": "slice://c3_exceptions",
                "purpose": "api_contract で送出されるカスタム例外一覧とエラーレスポンス形式",
                "content": {
                    "required_custom_exceptions": sorted(custom_excs),
                    "error_response_format": api_data.get("error_response_format") or {},
                },
            }
        )

    elif role == "infra_init":
        # 対象コンテナからアクセスされる DB のテーブルと初期化方針を抽出
        caller_dbs = [
            db for db in db_by_ref.values()
            if not c_ref
            or any(
                isinstance(ap, dict) and str(ap.get("caller_container", "")).strip() == c_ref
                for ap in (db.get("access_patterns") or [])
            )
        ] or list(db_by_ref.values())
        slices.append(
            {
                "path": "slice://c3_infra_init",
                "purpose": "DB 初期化（DDL 実行）に必要な物理テーブル定義とマイグレーション方針",
                "content": {
                    "database_tables": _extract_tables_for_dbs(dm_data, caller_dbs),
                    "migration_policy": dm_data.get("migration_policy") or {},
                    "data_policies": [db.get("data_policies") for db in caller_dbs if db.get("data_policies")],
                },
            }
        )

    elif role == "config":
        slices.append(
            {
                "path": "slice://c3_config",
                "purpose": "設定管理に必要な初期化・マイグレーション方針",
                "content": {"migration_policy": dm_data.get("migration_policy") or {}},
            }
        )

    elif role == "entrypoint":
        slices.append(
            {
                "path": "slice://c3_entrypoint",
                "purpose": "アプリケーション起動・統合に必要な API ベースパスと方針",
                "content": {
                    "base_path": api_data.get("base_path", ""),
                    "error_response_format": api_data.get("error_response_format") or {},
                    "migration_policy": dm_data.get("migration_policy") or {},
                },
            }
        )

    return slices


def compact_dependency_inputs(dep_inputs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """下位モジュールの spec.yaml を公開インターフェース（シンボル名・シグネチャ）のみへ圧縮する。"""
    compacted: list[dict[str, Any]] = []
    for entry in dep_inputs:
        content = entry.get("content")
        if not isinstance(content, dict):
            compacted.append(entry)
            continue

        consts = [
            {"name": c.get("name"), "type": c.get("type")}
            for c in (content.get("constants") or [])
            if isinstance(c, dict) and c.get("name")
        ]
        classes = []
        for cls in content.get("classes") or []:
            if not isinstance(cls, dict) or not cls.get("name"):
                continue
            attrs = [
                {"name": a.get("name"), "type": a.get("type")}
                for a in (cls.get("attributes") or [])
                if isinstance(a, dict) and a.get("name")
            ]
            methods = [
                {
                    "name": m.get("name"),
                    "params": m.get("params") or [],
                    "returns": m.get("returns", "None"),
                    "raises": m.get("raises") or [],
                }
                for m in (cls.get("methods") or [])
                if isinstance(m, dict) and m.get("name")
            ]
            cls_summary: dict[str, Any] = {"name": cls["name"], "kind": cls.get("kind", "class")}
            if cls.get("bases"):
                cls_summary["bases"] = cls["bases"]
            if attrs:
                cls_summary["attributes"] = attrs
            if methods:
                cls_summary["methods"] = methods
            classes.append(cls_summary)

        funcs = [
            {
                "name": fn.get("name"),
                "params": fn.get("params") or [],
                "returns": fn.get("returns", "None"),
                "raises": fn.get("raises") or [],
            }
            for fn in (content.get("functions") or [])
            if isinstance(fn, dict) and fn.get("name")
        ]

        compacted.append(
            {
                "path": entry.get("path", ""),
                "purpose": entry.get("purpose", ""),
                "content": {
                    "slug": content.get("slug", ""),
                    "file_path": content.get("file_path", ""),
                    "summary": content.get("summary", ""),
                    "constants": consts,
                    "classes": classes,
                    "functions": funcs,
                },
            }
        )
    return compacted


def build_context_slices(root: Path, stage: dict[str, Any], item: dict[str, Any]) -> list[dict[str, Any]]:
    mode = str(stage.get("context_slice", "")).strip()
    if mode == "impl_code":
        from impl_context_slicer import build_impl_context_slices
        return build_impl_context_slices(root, item)
    if mode in {"test_plan", "test_conftest", "test_unit", "test_integration"}:
        from test_context_slicer import build_test_context_slices
        return build_test_context_slices(root, mode, item)
    if mode == "c4_module":
        return _slice_for_c4_module(root, item)
    if mode == "api_contract":
        lang_slice = build_language_convention_slice(root)
        return [lang_slice] if lang_slice else []
    return []
