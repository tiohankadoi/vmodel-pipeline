from __future__ import annotations

import ast
import builtins
import keyword
import re
import sys
from pathlib import Path
from typing import Any
import yaml

from blueprint import FileEntry, ModuleSpec, TableSpec
from spec_loader import load_project_blueprint, parse_file_map, parse_module_spec
from validator import extract_block
from impl_verifier import verify_impl_code
from stub_preflight import analyze_c3_api_contract, analyze_c4_stub_lint
from test_verifier import analyze_test_plan, verify_test_code


ALLOWED_FILE_ROLES = {"component", "schema", "exception", "entrypoint", "config", "infra_init"}
STDLIB_CONFLICT_NAMES = {
    "abc", "asyncio", "collections", "contextlib", "copy", "csv", "dataclasses",
    "datetime", "enum", "functools", "hashlib", "http", "io", "itertools", "json",
    "logging", "math", "os", "pathlib", "re", "shutil", "sqlite3", "string", "sys",
    "tempfile", "time", "types", "typing", "unittest", "urllib", "uuid", "yaml",
}
PASCAL_RE = re.compile(r"^[A-Z][A-Za-z0-9]*$")
SNAKE_RE = re.compile(r"^_?[a-z][a-z0-9_]*$|^__[a-z][a-z0-9_]*__$")
IDENT_RE = re.compile(r"\b([A-Z][A-Za-z0-9_]*)\b")
KNOWN_EXTERNAL_TYPES: dict[str, str] = {
    "FastAPI": "fastapi",
    "APIRouter": "fastapi",
    "Request": "fastapi",
    "Response": "fastapi",
    "Depends": "fastapi",
    "HTTPException": "fastapi",
    "JSONResponse": "fastapi.responses",
    "BaseModel": "pydantic",
    "Protocol": "typing",
}
PROCESS_NAME_SUFFIXES = ("機能", "処理", "管理", "操作", "制御", "実行")
COMMON_EXTERNAL_HINTS = {
    "sqlalchemy": "sqlalchemy",
    "tortoise": "tortoise",
    "peewee": "peewee",
    "sqlmodel": "sqlmodel",
    "django": "django",
    "flask": "flask",
    "alembic": "alembic",
}


def _load_yaml_block(artifact: str) -> dict | None:
    raw = extract_block(artifact, "yaml")
    if not raw:
        return None
    data = yaml.safe_load(raw)
    return data if isinstance(data, dict) else None


def _is_reachable(adj: dict[str, set[str]], start: str, target: str) -> bool:
    visited: set[str] = set()
    stack = list(adj.get(start, ()))
    while stack:
        cur = stack.pop()
        if cur == target:
            return True
        if cur not in visited:
            visited.add(cur)
            stack.extend(adj.get(cur, ()))
    return False


def _detect_cycle(graph: dict[str, list[str]]) -> list[str]:
    state: dict[str, int] = {}
    path: list[str] = []

    def dfs(node: str) -> list[str]:
        state[node] = 1
        path.append(node)
        for nxt in graph.get(node, []):
            if nxt not in graph:
                continue
            st = state.get(nxt, 0)
            if st == 1:
                return path[path.index(nxt) :] + [nxt]
            if st == 0:
                found = dfs(nxt)
                if found:
                    return found
        path.pop()
        state[node] = 2
        return []

    for node in graph:
        if state.get(node, 0) == 0:
            found = dfs(node)
            if found:
                return found
    return []


def _check_identifier(name: str, style: str, label: str, errors: list[str]) -> None:
    if not name:
        errors.append(f"{label} が空です")
        return
    if keyword.iskeyword(name):
        errors.append(f"{label} '{name}' は Python 予約語のため使用できません")
        return
    if style == "pascal" and not PASCAL_RE.match(name):
        errors.append(f"{label} '{name}' は PascalCase にしてください")
    elif style == "snake" and not SNAKE_RE.match(name):
        errors.append(f"{label} '{name}' は snake_case にしてください")


def _check_sql_columns(tables: dict[str, TableSpec], sql_statements: list[dict], errors: list[str]) -> None:
    for idx, stmt in enumerate(sql_statements):
        if not isinstance(stmt, dict) or not stmt.get("name") or not stmt.get("sql"):
            errors.append(
                f"sql_statements[{idx}] には name と sql キーが必須です（statement ではなく sql を使用してください）"
            )
            continue
        if not tables:
            continue
        sql = str(stmt["sql"])
        sname = str(stmt["name"])

        m_ins = re.search(r"INSERT\s+INTO\s+(\w+)\s*\(([^)]+)\)", sql, re.IGNORECASE)
        if m_ins:
            tname = m_ins.group(1).lower()
            if tname in tables:
                for raw_col in m_ins.group(2).split(","):
                    col = raw_col.strip().strip('"`').lower()
                    if col and col not in tables[tname].columns:
                        errors.append(
                            f"SQL '{sname}' の INSERT カラム '{col}' がテーブル '{tname}' に存在しません"
                            f"（定義済みカラム: {sorted(tables[tname].columns)}）"
                        )

        m_sel = re.search(r"SELECT\s+(.+?)\s+FROM\s+(\w+)", sql, re.IGNORECASE)
        if m_sel:
            raw_cols = m_sel.group(1).strip()
            tname = m_sel.group(2).lower()
            if tname in tables and raw_cols != "*" and "(" not in raw_cols:
                for part in raw_cols.split(","):
                    col = part.strip().split()[-1].split(".")[-1].strip('"`').lower()
                    if col and col not in tables[tname].columns:
                        errors.append(
                            f"SQL '{sname}' の SELECT カラム '{col}' がテーブル '{tname}' に存在しません"
                            f"（定義済みカラム: {sorted(tables[tname].columns)}）"
                        )


def analyze_c3_backend(root: Path, data: dict) -> list[str]:
    errors: list[str] = []
    components = data.get("components") or []
    dependencies = data.get("dependencies") or []
    bp = load_project_blueprint(root)
    allowed_ext = bp.library_policy.allowed_external_names

    comp_ids: set[str] = set()
    for idx, comp in enumerate(components):
        if not isinstance(comp, dict):
            continue
        cid = str(comp.get("id", "")).strip()
        cname = str(comp.get("name", "")).strip()
        if not cid:
            errors.append(f"components[{idx}].id が空です")
            continue
        if cid in comp_ids:
            errors.append(f"components[{idx}].id '{cid}' が重複しています")
        comp_ids.add(cid)

        if any(cname.endswith(sfx) for sfx in PROCESS_NAME_SUFFIXES):
            errors.append(
                f"コンポーネント '{cid}' の名称 '{cname}' がプロセス名になっています。"
                f"末尾に {list(PROCESS_NAME_SUFFIXES)} を使わず、オブジェクト名（名詞）にしてください"
                f"（例: メモルーター / メモサービス / メモリポジトリ / DB接続マネージャ / 例外ハンドラ）"
            )

    graph: dict[str, list[str]] = {cid: [] for cid in comp_ids}
    for idx, dep in enumerate(dependencies):
        if not isinstance(dep, dict):
            continue
        src = str(dep.get("from", "")).strip()
        dst = str(dep.get("to", "")).strip()
        if src not in comp_ids:
            errors.append(f"dependencies[{idx}].from '{src}' が components に存在しません")
        elif dst not in comp_ids:
            errors.append(f"dependencies[{idx}].to '{dst}' が components に存在しません")
        elif src == dst:
            errors.append(f"dependencies[{idx}] で '{src}' が自分自身に依存しています")
        else:
            graph[src].append(dst)

    cycle = _detect_cycle(graph)
    if cycle:
        errors.append(f"Backend C3 の dependencies に循環参照があります: {' -> '.join(cycle)}")

    decisions_text = yaml.safe_dump(data.get("design_decisions") or [], allow_unicode=True).lower()
    for keyword_lib, pkg_name in COMMON_EXTERNAL_HINTS.items():
        if pkg_name not in allowed_ext and re.search(rf"\b{re.escape(keyword_lib)}\b", decisions_text):
            errors.append(
                f"design_decisions に未許可ライブラリ '{keyword_lib}' が含まれています。"
                f"config/allowed_libraries.yaml の許可範囲（{sorted(allowed_ext)}＋標準ライブラリ）内で設計してください"
            )

    return errors


def analyze_c4_file_map(root: Path, data: dict) -> list[str]:
    errors: list[str] = []
    c_slug, pkg_name, entries = parse_file_map(data)
    bp = load_project_blueprint(root, container_slug=c_slug)
    cb = bp.containers.get(c_slug)
    comp_ids = cb.c3_component_ids if cb else set()
    c3_adj = cb.c3_adj if cb else {}

    seen_slugs: set[str] = set()
    seen_paths: set[str] = set()
    by_slug: dict[str, FileEntry] = {}
    covered_comps: set[str] = set()

    for idx, raw in enumerate(data.get("files") or []):
        if isinstance(raw, dict) and raw.get("depends_on") is not None and not isinstance(raw.get("depends_on"), list):
            errors.append(f"files[{idx}] の depends_on はリストである必要があります")

    for idx, f in enumerate(entries):
        if f.slug in seen_slugs:
            errors.append(f"files[{idx}].slug '{f.slug}' が重複しています")
        seen_slugs.add(f.slug)
        by_slug[f.slug] = f

        if f.file_path in seen_paths:
            errors.append(f"files[{idx}].file_path '{f.file_path}' が重複しています")
        seen_paths.add(f.file_path)

        if not f.file_path.endswith(".py") or not f.file_path.startswith(f"{pkg_name}/"):
            errors.append(f"'{f.file_path}' は '{pkg_name}/' 配下の .py ファイルにしてください")
        if f.file_path.endswith("__init__.py"):
            errors.append(f"'{f.file_path}' は自動生成されるため files に含めないでください")

        stem = Path(f.file_path).stem
        if stem in STDLIB_CONFLICT_NAMES or keyword.iskeyword(stem):
            errors.append(f"ファイル名 '{f.file_path}' のモジュール名 '{stem}' が標準ライブラリまたは予約語と衝突しています")

        if f.role not in ALLOWED_FILE_ROLES:
            errors.append(f"'{f.slug}' の role '{f.role}' は許可値 {sorted(ALLOWED_FILE_ROLES)} にしてください")
        elif f.role == "component":
            if comp_ids and f.component_ref not in comp_ids:
                errors.append(f"'{f.slug}' の component_ref '{f.component_ref}' が Backend C3 に存在しません（定義済み: {sorted(comp_ids)}）")
            else:
                covered_comps.add(f.component_ref)
        elif f.component_ref != "CROSS_CUTTING":
            errors.append(f"横断ロール（role={f.role}）の '{f.slug}' は component_ref を 'CROSS_CUTTING' にしてください")

    missing_comps = sorted(comp_ids - covered_comps)
    if missing_comps:
        errors.append(f"Backend C3 のコンポーネントがファイル配置から漏れています: {missing_comps}")

    # 依存グラフ・逆流・循環チェック
    graph: dict[str, list[str]] = {}
    for f in entries:
        graph[f.slug] = []
        for dep in f.depends_on:
            if dep == f.slug:
                errors.append(f"'{f.slug}' が自分自身を depends_on に含めています")
            elif dep not in by_slug:
                errors.append(f"'{f.slug}' の depends_on '{dep}' が files 内に存在しません")
            else:
                graph[f.slug].append(dep)
                dep_f = by_slug[dep]
                if f.role in {"schema", "exception", "config"} and dep_f.role == "component":
                    errors.append(f"横断モジュール '{f.slug}' ({f.role}) がコンポーネント '{dep}' に依存しています")
                if f.role == "component" and dep_f.role == "component" and f.component_ref != dep_f.component_ref:
                    if _is_reachable(c3_adj, dep_f.component_ref, f.component_ref) and not _is_reachable(c3_adj, f.component_ref, dep_f.component_ref):
                        errors.append(
                            f"依存方向が Backend C3 と逆流しています: '{f.slug}' ({f.component_ref}) -> '{dep}' ({dep_f.component_ref})"
                        )

    cycle = _detect_cycle(graph)
    if cycle:
        errors.append(f"depends_on に循環参照があります: {' -> '.join(cycle)}")

    # C3 契約（api_contract / data_models）との必須依存チェック（C4-2 デッドロック防止）
    schema_slugs = {f.slug for f in entries if f.role == "schema"}
    exc_slugs = {f.slug for f in entries if f.role == "exception"}
    for f in entries:
        if f.role != "component":
            continue
        contract = bp.component_contracts.get(f.component_ref)
        if not contract:
            continue
        deps = set(f.depends_on)
        if contract.needs_exception and exc_slugs and not (deps & exc_slugs):
            errors.append(
                f"'{f.slug}' ({f.component_ref}) は api_contract で例外を送出するため、"
                f"depends_on に例外定義モジュール {sorted(exc_slugs)} を含めてください"
            )
        if contract.needs_schema and schema_slugs and not (deps & schema_slugs):
            errors.append(
                f"'{f.slug}' ({f.component_ref}) は api_contract でモデル/DTO を扱うため、"
                f"depends_on にスキーマモジュール {sorted(schema_slugs)} を含めてください"
            )

    # api_contract でカスタム例外を送出する場合、role: "exception" の独立モジュールを必須化
    all_req_excs = {exc for c in bp.component_contracts.values() for exc in c.required_exceptions}
    if all_req_excs and not exc_slugs:
        errors.append(
            f"api_contract でカスタム例外 {sorted(all_req_excs)} が送出されるため、"
            "role: 'exception'（component_ref: 'CROSS_CUTTING'）の例外定義ファイルを 1 つ独立して配置してください"
        )
    if bp.all_schema_types and not schema_slugs:
        errors.append(
            "data_models にモデル/DTO が定義されているため、"
            "role: 'schema'（component_ref: 'CROSS_CUTTING'）のスキーマ定義ファイルを 1 つ独立して配置してください"
        )

    return errors


def _collect_definitions_and_refs(
    mod: ModuleSpec, errors: list[str]
) -> tuple[set[str], set[str], set[str]]:
    top_names: set[str] = set()
    ref_types: set[str] = set()
    raised_excs: set[str] = set()

    for idx, c in enumerate(mod.constants):
        if not isinstance(c, dict) or not c.get("name") or not c.get("type"):
            errors.append(f"constants[{idx}] には name と type が必須です")
            continue
        name = str(c["name"]).strip()
        if name in top_names:
            errors.append(f"トップレベル名 '{name}' が重複しています")
        top_names.add(name)
        ref_types.update(IDENT_RE.findall(str(c["type"])))

    for idx, cls in enumerate(mod.classes):
        if not isinstance(cls, dict):
            errors.append(f"classes[{idx}] はマッピングである必要があります")
            continue
        cname = str(cls.get("name", "")).strip()
        _check_identifier(cname, "pascal", f"classes[{idx}].name", errors)
        if cname in top_names:
            errors.append(f"トップレベル名 '{cname}' が重複しています")
        top_names.add(cname)

        raw_bases = cls.get("bases")
        if raw_bases is not None and not isinstance(raw_bases, list):
            errors.append(f"クラス '{cname}' の bases は配列（例: ['BaseModel'] や ['Exception']）で記述してください")
            bases_list: list[str] = []
        else:
            bases_list = [str(b).strip() for b in (raw_bases or []) if str(b).strip()]

        for b in bases_list:
            ref_types.update(IDENT_RE.findall(b))
        for attr in cls.get("attributes") or []:
            if isinstance(attr, dict) and attr.get("type"):
                ref_types.update(IDENT_RE.findall(str(attr["type"])))

        kind = str(cls.get("kind", "")).strip()
        if kind not in {"class", "pydantic_model", "exception", "protocol"}:
            errors.append(f"クラス '{cname}' の kind '{kind}' は class/pydantic_model/exception/protocol のいずれかにしてください")

        has_base_model = any(b == "BaseModel" or b.endswith(".BaseModel") for b in bases_list)
        has_exception_base = any(
            b in {"Exception", "BaseException"} or b.endswith(("Exception", "Error"))
            for b in bases_list
        )
        if has_base_model and has_exception_base:
            errors.append(
                f"クラス '{cname}' の bases {bases_list} で Exception 系と BaseModel を多重継承することはできません。"
                "例外クラス（kind: exception, bases: ['Exception']）とレスポンス用モデル（kind: pydantic_model, bases: ['BaseModel']）は別クラスに分けて定義してください"
            )
        elif kind == "exception" and has_base_model:
            errors.append(
                f"例外クラス '{cname}' (kind: exception) の bases に BaseModel を含めることはできません。"
                "bases は ['Exception'] のみにしてください"
            )
        elif kind == "pydantic_model" and has_exception_base:
            errors.append(
                f"Pydanticモデル '{cname}' (kind: pydantic_model) の bases に例外クラス {bases_list} を含めることはできません。"
                "bases は ['BaseModel'] にしてください"
            )

        # stub_generator が bases 省略時に自動補完する基底クラスの import 漏れを防止
        if kind == "pydantic_model":
            ref_types.add("BaseModel")
        elif kind == "protocol":
            ref_types.add("Protocol")

        m_names: set[str] = set()
        for midx, m in enumerate(cls.get("methods") or []):
            if not isinstance(m, dict):
                errors.append(f"{cname}.methods[{midx}] はマッピングである必要があります")
                continue
            mname = str(m.get("name", "")).strip()
            _check_identifier(mname, "snake", f"{cname}.methods[{midx}].name", errors)
            if mname in m_names:
                errors.append(f"クラス '{cname}' 内でメソッド名 '{mname}' が重複しています")
            m_names.add(mname)
            ret = str(m.get("returns", "")).strip()
            if not ret:
                errors.append(f"メソッド '{cname}.{mname}' に returns（戻り値型）が不足しています")
            else:
                ref_types.update(IDENT_RE.findall(ret))

            raw_params = m.get("params")
            if raw_params is not None and not isinstance(raw_params, list):
                errors.append(
                    f"メソッド '{cname}.{mname}' の params は配列（- {{ name: '...', type: '...' }}）で記述してください"
                )
            else:
                for pidx, p in enumerate(raw_params or []):
                    if not isinstance(p, dict) or not p.get("name") or not p.get("type"):
                        errors.append(f"メソッド '{cname}.{mname}' の params[{pidx}] には name と type が必須です")
                    else:
                        ref_types.update(IDENT_RE.findall(str(p["type"])))

            raw_raises = m.get("raises")
            if raw_raises is not None and not isinstance(raw_raises, list):
                errors.append(
                    f"メソッド '{cname}.{mname}' の raises は配列（例: ['NotFoundException'] または []）で記述してください"
                )
            else:
                for exc in raw_raises or []:
                    if str(exc).strip():
                        raised_excs.add(str(exc).strip())

    for idx, fn in enumerate(mod.functions):
        if not isinstance(fn, dict):
            errors.append(f"functions[{idx}] はマッピングである必要があります")
            continue
        fname = str(fn.get("name", "")).strip()
        _check_identifier(fname, "snake", f"functions[{idx}].name", errors)
        if fname in top_names:
            errors.append(f"トップレベル名 '{fname}' が重複しています")
        top_names.add(fname)
        ret = str(fn.get("returns", "")).strip()
        if not ret:
            errors.append(f"関数 '{fname}' に returns（戻り値型）が不足しています")
        else:
            ref_types.update(IDENT_RE.findall(ret))

        raw_params = fn.get("params")
        if raw_params is not None and not isinstance(raw_params, list):
            errors.append(
                f"関数 '{fname}' の params は配列（- {{ name: '...', type: '...' }}）で記述してください"
            )
        else:
            for pidx, p in enumerate(raw_params or []):
                if not isinstance(p, dict) or not p.get("name") or not p.get("type"):
                    errors.append(f"関数 '{fname}' の params[{pidx}] には name と type が必須です")
                else:
                    ref_types.update(IDENT_RE.findall(str(p["type"])))

        raw_raises = fn.get("raises")
        if raw_raises is not None and not isinstance(raw_raises, list):
            errors.append(
                f"関数 '{fname}' の raises は配列（例: ['NotFoundException'] または []）で記述してください"
            )
        else:
            for exc in raw_raises or []:
                if str(exc).strip():
                    raised_excs.add(str(exc).strip())

    return top_names, ref_types, raised_excs


def analyze_c4_module_spec(
    root: Path, data: dict, target_item: dict | None = None
) -> list[str]:
    errors: list[str] = []
    mod = parse_module_spec(data)
    c_slug = mod.container_slug or str((target_item or {}).get("container_slug", "")).strip()
    bp = load_project_blueprint(root, container_slug=c_slug)
    cb = bp.containers.get(c_slug)
    pkg_name = cb.package_name if cb else "app"

    if target_item:
        exp_path = str(target_item.get("file_path", "")).strip().replace("\\", "/")
        exp_cref = str(target_item.get("component_ref", "")).strip()
        if mod.file_path != exp_path:
            errors.append(f"file_path が file_map と一致しません（期待: '{exp_path}', 実際: '{mod.file_path}'）")
        if mod.component_ref != exp_cref:
            errors.append(f"component_ref が file_map と一致しません（期待: '{exp_cref}', 実際: '{mod.component_ref}'）")

    if not mod.constants and not mod.classes and not mod.functions:
        errors.append("constants / classes / functions がすべて空です。1つ以上の定義を含めてください")

    top_names, ref_types, raised_excs = _collect_definitions_and_refs(mod, errors)

    if mod.role == "entrypoint":
        if "app" not in top_names:
            errors.append("entrypoint モジュールには constants に 'app'（type: FastAPI）を定義してください")
        if "create_app" not in top_names:
            errors.append("entrypoint モジュールには functions に 'create_app'（returns: FastAPI）を定義してください")

    _check_sql_columns(bp.tables, mod.sql_statements, errors)

    # imports の形式・ホワイトリスト・依存先シンボル実在チェック
    allowed_deps = set(target_item.get("depends_on") or []) if target_item else set()
    files_by_mod = cb.files_by_module if cb else {}
    policy = bp.library_policy
    imported_modules: set[str] = set()
    imported_symbols: set[str] = set()

    for idx, raw_imp in enumerate(mod.raw_imports):
        if not isinstance(raw_imp, dict) or not raw_imp.get("from"):
            errors.append(
                f"imports[{idx}] は {{ from: 'モジュール名', names: ['シンボル名'] }} 形式で記述してください（from が必須です）"
            )
            continue
        imp_mod = str(raw_imp["from"]).strip()
        names = raw_imp.get("names")
        if not isinstance(names, list):
            errors.append(f"imports[{idx}].names はリストである必要があります")
            continue
        imported_modules.add(imp_mod)
        imported_symbols.update(str(n).strip() for n in names if str(n).strip())

        if imp_mod == pkg_name or imp_mod.startswith(f"{pkg_name}."):
            if cb and cb.files:
                dep_file = files_by_mod.get(imp_mod)
                if not dep_file:
                    errors.append(f"ローカル import 元 '{imp_mod}' が file_map に存在しません（定義済み: {sorted(files_by_mod)}）")
                    continue
                if target_item and dep_file.slug not in allowed_deps:
                    errors.append(f"ローカル import '{imp_mod}' ({dep_file.slug}) は file_map の depends_on に宣言されていません")
                    continue
                dep_spec = cb.modules.get(dep_file.slug)
                if dep_spec:
                    for sym in names:
                        sym_s = str(sym).strip()
                        if sym_s not in dep_spec.exported_symbols:
                            errors.append(
                                f"依存先 '{imp_mod}' にシンボル '{sym_s}' が存在しません（公開シンボル: {sorted(dep_spec.exported_symbols)}）"
                            )
        else:
            top_pkg = imp_mod.split(".")[0]
            is_stdlib = policy.allow_stdlib and (top_pkg in sys.stdlib_module_names)
            if is_stdlib:
                continue

            lib_meta = policy.external_libraries.get(imp_mod) or policy.external_libraries.get(top_pkg)
            if not isinstance(lib_meta, dict):
                errors.append(
                    f"外部ライブラリ '{imp_mod}' は config/allowed_libraries.yaml で許可されていません"
                    f"（許可済みモジュール: {sorted(policy.external_libraries.keys())}）"
                )
                continue

            if "allowed_symbols" in lib_meta:
                allowed_syms = [str(s).strip() for s in (lib_meta.get("allowed_symbols") or []) if str(s).strip()]
                if not names and allowed_syms:
                    errors.append(
                        f"外部ライブラリ '{imp_mod}' はモジュール丸ごとではなく、"
                        f"許可シンボル {allowed_syms} から明示的に from {imp_mod} import ... で指定してください"
                    )
                for sym in names:
                    sym_s = str(sym).strip()
                    if sym_s not in allowed_syms:
                        errors.append(
                            f"外部ライブラリ '{imp_mod}' から '{sym_s}' を import することは許可されていません"
                            f"（許可済みシンボル: {allowed_syms}）"
                        )

    # 未 import の主要外部型チェック
    for ref_t in sorted(ref_types):
        if ref_t in KNOWN_EXTERNAL_TYPES and ref_t not in top_names and ref_t not in imported_symbols:
            exp_mod = KNOWN_EXTERNAL_TYPES[ref_t]
            if exp_mod not in imported_modules and exp_mod.split(".")[0] not in imported_modules:
                errors.append(
                    f"外部型 '{ref_t}' が使用されていますが imports に含まれていません（例: from {exp_mod} import {ref_t}）"
                )

    if cb and cb.files:
        # 他モジュール定義済みのローカル型・例外の import 漏れチェック
        known_local_types: dict[str, str] = {}
        for other_slug, other_spec in cb.modules.items():
            if other_slug == mod.slug:
                continue
            for sym in other_spec.exported_symbols:
                if PASCAL_RE.match(sym):
                    known_local_types[sym] = other_slug

        for ref_t in sorted(ref_types):
            if ref_t in known_local_types and ref_t not in top_names and ref_t not in imported_symbols:
                errors.append(
                    f"型 '{ref_t}'（定義元: {pkg_name}.{known_local_types[ref_t]}）が使用されていますが imports に含まれていません"
                )

        for exc_name in sorted(raised_excs):
            if "." in exc_name:
                mod_prefix = exc_name.split(".", 1)[0].strip()
                if mod_prefix not in imported_modules and mod_prefix not in imported_symbols:
                    errors.append(f"raises の例外 '{exc_name}' のモジュール '{mod_prefix}' が imports に含まれていません")
                continue
            if exc_name in top_names or exc_name in imported_symbols or hasattr(builtins, exc_name):
                continue
            if exc_name in known_local_types:
                errors.append(
                    f"raises の例外 '{exc_name}'（定義元: {pkg_name}.{known_local_types[exc_name]}）が imports に含まれていません"
                )
            else:
                errors.append(f"raises の例外 '{exc_name}' が自ファイル定義・標準例外・imports のいずれにも存在しません")

        # role == schema の models / dtos 網羅チェック
        if mod.role == "schema" and bp.all_schema_types:
            schema_slugs = cb.slugs_by_role("schema")
            if all(s == mod.slug or s in cb.modules for s in schema_slugs):
                defined_schemas = set(top_names)
                for s in schema_slugs:
                    if s != mod.slug:
                        defined_schemas.update(cb.modules[s].exported_symbols)
                missing_schemas = sorted(bp.all_schema_types - defined_schemas)
                if missing_schemas:
                    errors.append(
                        f"data_models の models / dtos が schema モジュールから漏れています: {missing_schemas}"
                    )

        # role == exception のカスタム例外網羅チェック
        all_req_excs = {exc for c in bp.component_contracts.values() for exc in c.required_exceptions}
        if mod.role == "exception" and all_req_excs:
            exc_slugs = cb.slugs_by_role("exception")
            if all(s == mod.slug or s in cb.modules for s in exc_slugs):
                defined_excs = set(top_names)
                for s in exc_slugs:
                    if s != mod.slug:
                        defined_excs.update(cb.modules[s].exported_symbols)
                missing_excs = sorted(all_req_excs - defined_excs)
                if missing_excs:
                    errors.append(
                        f"api_contract で送出されるカスタム例外が exception モジュールから漏れています: {missing_excs}"
                    )

        # api_contract の操作名網羅＆引数欠落チェック
        contract = bp.component_contracts.get(mod.component_ref)
        if contract and contract.operations and mod.component_ref != "CROSS_CUTTING":
            same_comp_slugs = cb.slugs_by_component(mod.component_ref)
            if all(s == mod.slug or s in cb.modules for s in same_comp_slugs):
                combined_callables: dict[str, list[dict[str, Any]]] = dict(mod.callables)
                for s in same_comp_slugs:
                    if s != mod.slug:
                        combined_callables.update(cb.modules[s].callables)

                def _to_snake(n: str) -> str:
                    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", n).lower()

                missing_ops = [
                    op.name for op in contract.operations
                    if op.name not in combined_callables and _to_snake(op.name) not in combined_callables
                ]
                if missing_ops:
                    errors.append(
                        f"api_contract ({mod.component_ref}) で定義された操作名が不足しています: {missing_ops}"
                        f"（現在の定義済み関数/メソッド: {sorted(combined_callables)}）"
                    )
                for op in contract.operations:
                    matched_key = op.name if op.name in combined_callables else _to_snake(op.name)
                    if matched_key in combined_callables and op.inputs.lower() not in {"", "none"}:
                        if not combined_callables[matched_key]:
                            errors.append(
                                f"操作 '{matched_key}' は api_contract で入力 '{op.inputs}' が定義されていますが params が空です"
                            )

    # SQL プレースホルダ（?）とメソッド/関数引数の整合チェック
    if mod.sql_statements:
        has_placeholder = any(
            "?" in str(stmt.get("sql", ""))
            for stmt in mod.sql_statements
            if isinstance(stmt, dict)
        )
        all_methods_or_funcs = [
            m
            for cls in mod.classes
            if isinstance(cls, dict)
            for m in (cls.get("methods") or [])
            if isinstance(m, dict)
        ] + [fn for fn in mod.functions if isinstance(fn, dict)]

        if has_placeholder and all_methods_or_funcs and all(not (m.get("params") or []) for m in all_methods_or_funcs):
            errors.append(
                "sql_statements にプレースホルダ '?' が含まれていますが、すべてのメソッド/関数の params が空です。"
                "検索・削除条件に使う引数（例: id: str）を params に定義してください"
            )

    if len(errors) > 15:
        errors = errors[:15] + [f"...他 {len(errors) - 15} 件のエラーあり（まず上記を修正してください）"]
    return errors


def analyze_python_file(py_path: Path, max_lines: int = 300) -> tuple[list[str], dict[str, Any]]:
    """コード生成・本実装フェーズ向け：AST 構文解析・行数制限・定義シンボル抽出を行う。"""
    errors: list[str] = []
    source = py_path.read_text(encoding="utf-8")
    lines = source.splitlines()
    if len(lines) > max_lines:
        errors.append(f"{py_path.name} が {len(lines)} 行あり、上限（{max_lines} 行）を超えています")
    try:
        tree = ast.parse(source, filename=str(py_path))
    except SyntaxError as e:
        return errors + [f"{py_path.name} の構文エラー: {e}"], {}

    classes: dict[str, dict[str, list[str]]] = {}
    functions: dict[str, list[str]] = {}
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            classes[node.name] = {
                item.name: [a.arg for a in item.args.args]
                for item in node.body
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions[node.name] = [a.arg for a in node.args.args]
    return errors, {"classes": classes, "functions": functions}


def run_analyzers(
    root: Path,
    stage: dict,
    artifact: str,
    target_item: dict | None = None,
) -> list[str]:
    analyzer_names = stage.get("analyzers") or []
    if not analyzer_names:
        return []

    from stub_preflight import analyze_c3_api_contract, analyze_c4_stub_lint

    errors: list[str] = []
    # 1. コード系アナライザ（YAML パース前に実行する）
    for name in analyzer_names:
        if name == "test_conftest":
            errors.extend(verify_test_code(root, stage, artifact, mode="conftest"))
        elif name == "test_code":
            errors.extend(verify_test_code(root, stage, artifact, mode="test_file"))
        elif name == "impl_code":
            errors.extend(verify_impl_code(root, stage, artifact, target_item=target_item))

    # 2. YAML 系アナライザ
    yaml_analyzers = [
        n for n in analyzer_names if n not in {"test_conftest", "test_code", "impl_code"}
    ]
    if not yaml_analyzers:
        return errors

    data = _load_yaml_block(artifact)
    if data is None:
        return errors

    for name in yaml_analyzers:
        if name == "c3_backend":
            errors.extend(analyze_c3_backend(root, data))
        elif name == "c3_api_contract":
            errors.extend(analyze_c3_api_contract(root, data))
        elif name == "c4_file_map":
            errors.extend(analyze_c4_file_map(root, data))
        elif name == "c4_module_spec":
            errors.extend(analyze_c4_module_spec(root, data, target_item=target_item))
        elif name == "c4_stub_lint":
            errors.extend(analyze_c4_stub_lint(root, data, target_item=target_item))
        elif name == "test_plan":
            errors.extend(analyze_test_plan(root, data, target_item=target_item))
    return errors