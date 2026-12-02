from __future__ import annotations

import builtins
import re
from pathlib import Path
from typing import Any
import yaml

from blueprint import (
    ComponentContract,
    ContainerBlueprint,
    EndpointSpec,
    FileEntry,
    ImportSpec,
    LibraryPolicy,
    ModuleSpec,
    OperationSpec,
    ProjectBlueprint,
    TableSpec,
)
from io_store import read_structured

_IDENT_RE = re.compile(r"\b([A-Z][A-Za-z0-9_]*)\b")


def file_path_to_module(file_path: str) -> str:
    p = file_path.replace("\\", "/").strip("/")
    if p.endswith(".py"):
        p = p[:-3]
    if p.endswith("/__init__"):
        p = p[: -len("/__init__")]
    return p.replace("/", ".")


def join_url_path(base_path: str, path: str) -> str:
    b = base_path.strip().rstrip("/")
    p = path.strip()
    if not p.startswith("/"):
        p = f"/{p}" if p else ""
    return f"{b}{p}" or "/"


def find_module_spec_path(c4_base: Path, comp_ref: str, slug: str) -> Path:
    """3階層・2階層のどちらでもモジュール仕様ファイルを探し当てる。"""
    if comp_ref:
        p = c4_base / "modules" / comp_ref / slug / "spec.yaml"
        if p.exists():
            return p
    matched = sorted(c4_base.glob(f"modules/*/{slug}/spec.yaml"))
    if matched:
        return matched[0]
    return c4_base / "modules" / slug / "spec.yaml"


def toposort_files(files: list[FileEntry]) -> list[str]:
    """depends_on に基づき依存の末端から順に slug を並べる。"""
    order_index = {f.slug: i for i, f in enumerate(files)}
    known = set(order_index)
    in_degree: dict[str, int] = {f.slug: 0 for f in files}
    dependents: dict[str, list[str]] = {f.slug: [] for f in files}

    for f in files:
        for dep in f.depends_on:
            if dep in known and dep != f.slug:
                in_degree[f.slug] += 1
                dependents[dep].append(f.slug)

    ready = sorted([s for s, d in in_degree.items() if d == 0], key=lambda s: order_index[s])
    result: list[str] = []
    while ready:
        cur = ready.pop(0)
        result.append(cur)
        for nxt in dependents[cur]:
            in_degree[nxt] -= 1
            if in_degree[nxt] == 0:
                ready.append(nxt)
                ready.sort(key=lambda s: order_index[s])

    if len(result) < len(files):
        seen = set(result)
        result.extend(f.slug for f in files if f.slug not in seen)
    return result


def load_library_policy(root: Path) -> LibraryPolicy:
    cfg_path = root / "config" / "allowed_libraries.yaml"
    if not cfg_path.exists():
        return LibraryPolicy(
            allow_stdlib=True,
            external_libraries={
                "fastapi": {"package": "fastapi>=0.115.0,<1.0.0", "always_install": True},
                "pydantic": {"package": "pydantic>=2.8.0,<3.0.0", "always_install": True},
                "uvicorn": {"package": "uvicorn[standard]>=0.30.0,<1.0.0", "always_install": True},
            },
            dev_libraries={
                "pytest": {"package": "pytest>=8.0.0,<9.0.0"},
                "httpx": {"package": "httpx>=0.27.0,<1.0.0"},
            },
        )
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    return LibraryPolicy(
        allow_stdlib=bool(cfg.get("allow_stdlib", True)),
        external_libraries=dict(cfg.get("external_libraries") or {}),
        dev_libraries=dict(cfg.get("dev_libraries") or {}),
    )


def parse_file_map(data: dict[str, Any]) -> tuple[str, str, list[FileEntry]]:
    """C4-1 file_map の dict から (container_slug, package_name, files) を構築する。"""
    c_slug = str(data.get("container_slug", "")).strip()
    pkg_name = str(data.get("package_name", "app")).strip() or "app"
    entries: list[FileEntry] = []
    for raw in data.get("files") or []:
        if not isinstance(raw, dict):
            continue
        slug = str(raw.get("slug", "")).strip()
        fpath = str(raw.get("file_path", "")).strip().replace("\\", "/")
        deps = raw.get("depends_on")
        dep_list = [str(d).strip() for d in deps if str(d).strip()] if isinstance(deps, list) else []
        entries.append(
            FileEntry(
                slug=slug,
                file_path=fpath,
                module_name=file_path_to_module(fpath),
                role=str(raw.get("role", "")).strip(),
                component_ref=str(raw.get("component_ref", "")).strip(),
                responsibility=str(raw.get("responsibility", "")).strip(),
                depends_on=dep_list,
            )
        )
    return c_slug, pkg_name, entries


def parse_module_spec(data: dict[str, Any]) -> ModuleSpec:
    """C4-2 module_spec の dict から公開シンボルと関数一覧を抽出した ModuleSpec を構築する。"""
    raw_imports = list(data.get("imports") or [])
    parsed_imports: list[ImportSpec] = []
    for imp in raw_imports:
        if isinstance(imp, dict) and imp.get("from"):
            names_raw = imp.get("names")
            names = [str(n).strip() for n in names_raw if str(n).strip()] if isinstance(names_raw, list) else []
            parsed_imports.append(ImportSpec(module=str(imp["from"]).strip(), names=names))

    constants = list(data.get("constants") or [])
    classes = list(data.get("classes") or [])
    functions = list(data.get("functions") or [])
    sql_statements = list(data.get("sql_statements") or [])

    exported: set[str] = set()
    callables: dict[str, list[dict[str, Any]]] = {}
    for c in constants:
        if isinstance(c, dict) and c.get("name"):
            exported.add(str(c["name"]).strip())
    for cls in classes:
        if isinstance(cls, dict) and cls.get("name"):
            exported.add(str(cls["name"]).strip())
            for m in cls.get("methods") or []:
                if isinstance(m, dict) and m.get("name"):
                    callables[str(m["name"]).strip()] = list(m.get("params") or [])
    for fn in functions:
        if isinstance(fn, dict) and fn.get("name"):
            fname = str(fn["name"]).strip()
            exported.add(fname)
            callables[fname] = list(fn.get("params") or [])

    return ModuleSpec(
        container_slug=str(data.get("container_slug", "")).strip(),
        slug=str(data.get("slug", "")).strip(),
        file_path=str(data.get("file_path", "")).strip().replace("\\", "/"),
        role=str(data.get("role", "")).strip(),
        component_ref=str(data.get("component_ref", "")).strip(),
        summary=str(data.get("summary", "")).strip(),
        imports=parsed_imports,
        raw_imports=raw_imports,
        constants=constants,
        classes=classes,
        functions=functions,
        sql_statements=sql_statements,
        exported_symbols=exported,
        callables=callables,
    )


def _load_data_models(root: Path) -> tuple[set[str], set[str], dict[str, TableSpec]]:
    dm_path = root / "output" / "specs" / "03_c3" / "data_models" / "spec.yaml"
    if not dm_path.exists():
        return set(), set(), {}
    dm = read_structured(dm_path) or {}
    models = {str(m["name"]).strip() for m in (dm.get("models") or []) if isinstance(m, dict) and m.get("name")}
    dtos = {str(d["name"]).strip() for d in (dm.get("dtos") or []) if isinstance(d, dict) and d.get("name")}

    tables: dict[str, TableSpec] = {}
    for tbl in dm.get("database_tables") or []:
        if not isinstance(tbl, dict) or not tbl.get("table_name"):
            continue
        tname = str(tbl["table_name"]).strip().lower()
        cols: set[str] = set()
        col_types: dict[str, str] = {}
        for col in tbl.get("columns") or []:
            if isinstance(col, dict) and col.get("name"):
                cname = str(col["name"]).strip().lower()
                cols.add(cname)
                col_types[cname] = str(col.get("sqlite_type", "TEXT")).strip()
        tables[tname] = TableSpec(
            table_name=tname,
            primary_key=str(tbl.get("primary_key", "")).strip().lower(),
            columns=cols,
            column_types=col_types,
        )
    return models, dtos, tables


def _load_api_contract(
    root: Path, known_schema_types: set[str]
) -> tuple[str, list[EndpointSpec], dict[str, ComponentContract]]:
    api_path = root / "output" / "specs" / "03_c3" / "api_contract" / "spec.yaml"
    if not api_path.exists():
        return "", [], {}
    api = read_structured(api_path) or {}
    base_path = str(api.get("base_path", "")).strip()

    endpoints: list[EndpointSpec] = []
    for ep in api.get("endpoints") or []:
        if not isinstance(ep, dict):
            continue
        endpoints.append(
            EndpointSpec(
                id=str(ep.get("id", "")).strip(),
                requirement_ref=str(ep.get("requirement_ref", "")).strip(),
                method=str(ep.get("method", "GET")).strip().upper(),
                full_path=join_url_path(base_path, str(ep.get("path", ""))),
                summary=str(ep.get("summary", "")).strip(),
                handler_component=str(ep.get("handler_component", "")).strip(),
                path_params=[str(x).strip() for x in (ep.get("path_params") or []) if str(x).strip()],
                query_params=[str(x).strip() for x in (ep.get("query_params") or []) if str(x).strip()],
                request_dto=str(ep.get("request_dto", "none")).strip(),
                success_status=int(ep.get("success_status", 200)),
                response_dto=str(ep.get("response_dto", "none")).strip(),
                error_responses=list(ep.get("error_responses") or []),
            )
        )

    contracts: dict[str, ComponentContract] = {}
    for ci in api.get("component_interfaces") or []:
        if not isinstance(ci, dict) or not ci.get("component_ref"):
            continue
        cref = str(ci["component_ref"]).strip()
        ops: list[OperationSpec] = []
        req_models: set[str] = set()
        req_excs: set[str] = set()

        for op in ci.get("operations") or []:
            if not isinstance(op, dict) or not op.get("name"):
                continue
            inputs = str(op.get("inputs", "none")).strip()
            output = str(op.get("output", "none")).strip()
            raises = [str(e).strip() for e in (op.get("raises") or []) if str(e).strip()]
            ops.append(OperationSpec(name=str(op["name"]).strip(), inputs=inputs, output=output, raises=raises))

            for token in _IDENT_RE.findall(f"{inputs} {output}"):
                if token in known_schema_types:
                    req_models.add(token)
            for exc in raises:
                if "." not in exc and not hasattr(builtins, exc):
                    req_excs.add(exc)

        contracts[cref] = ComponentContract(
            component_ref=cref,
            role=str(ci.get("role", "")).strip(),
            operations=ops,
            required_models=req_models,
            required_exceptions=req_excs,
        )

    return base_path, endpoints, contracts


def _load_backend_c3(root: Path, container_slug: str = "") -> dict[str, tuple[set[str], dict[str, set[str]]]]:
    pattern = (
        f"output/specs/03_c3/backend/{container_slug}/spec.yaml"
        if container_slug
        else "output/specs/03_c3/backend/*/spec.yaml"
    )
    result: dict[str, tuple[set[str], dict[str, set[str]]]] = {}
    for spec_path in sorted(root.glob(pattern)):
        c_slug = spec_path.parent.name
        data = read_structured(spec_path) or {}
        comp_ids: set[str] = set()
        adj: dict[str, set[str]] = {}
        for comp in data.get("components") or []:
            cid = str(comp.get("id", "")).strip()
            if cid:
                comp_ids.add(cid)
                adj.setdefault(cid, set())
        for dep in data.get("dependencies") or []:
            src = str(dep.get("from", "")).strip()
            dst = str(dep.get("to", "")).strip()
            if src and dst:
                adj.setdefault(src, set()).add(dst)
        result[c_slug] = (comp_ids, adj)
    return result


def load_project_blueprint(root: Path, container_slug: str = "") -> ProjectBlueprint:
    """03_c3 / 04_c4 / allowed_libraries.yaml を読み込み、ProjectBlueprint を構築する。"""
    policy = load_library_policy(root)
    models, dtos, tables = _load_data_models(root)
    base_path, endpoints, contracts = _load_api_contract(root, models | dtos)
    c3_map = _load_backend_c3(root, container_slug=container_slug)

    c4_pattern = (
        f"output/specs/04_c4/{container_slug}/file_map/spec.yaml"
        if container_slug
        else "output/specs/04_c4/*/file_map/spec.yaml"
    )
    fm_paths = {p.parent.parent.name: p for p in sorted(root.glob(c4_pattern))}
    all_slugs = sorted(set(c3_map.keys()) | set(fm_paths.keys()))
    if container_slug and container_slug not in all_slugs:
        all_slugs.append(container_slug)

    containers: dict[str, ContainerBlueprint] = {}
    for c_slug in all_slugs:
        comp_ids, c3_adj = c3_map.get(c_slug, (set(), {}))
        pkg_name = "app"
        files: list[FileEntry] = []
        modules: dict[str, ModuleSpec] = {}

        fm_path = fm_paths.get(c_slug)
        if fm_path and fm_path.exists():
            fmap_data = read_structured(fm_path) or {}
            _, pkg_name, files = parse_file_map(fmap_data)
            c4_base = fm_path.parent.parent
            for f in files:
                mod_path = find_module_spec_path(c4_base, f.component_ref, f.slug)
                if mod_path.exists():
                    mod_data = read_structured(mod_path) or {}
                    modules[f.slug] = parse_module_spec(mod_data)

        containers[c_slug] = ContainerBlueprint(
            container_slug=c_slug,
            package_name=pkg_name,
            c3_component_ids=comp_ids,
            c3_adj=c3_adj,
            files=files,
            modules=modules,
            toposorted_slugs=toposort_files(files),
        )

    return ProjectBlueprint(
        library_policy=policy,
        model_names=models,
        dto_names=dtos,
        tables=tables,
        base_path=base_path,
        endpoints=endpoints,
        component_contracts=contracts,
        containers=containers,
    )