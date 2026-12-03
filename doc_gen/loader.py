from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class SpecBundle:
    """仕様書生成に必要な入力データ一式（読み取り専用スナップショット）。"""

    req: dict[str, Any] = field(default_factory=dict)
    c1: dict[str, Any] = field(default_factory=dict)
    c1_diagram: str = ""
    c2: dict[str, Any] = field(default_factory=dict)
    c2_diagram: str = ""
    c3_backends: dict[str, dict[str, Any]] = field(default_factory=dict)
    c3_backend_diagrams: dict[str, str] = field(default_factory=dict)
    c3_databases: dict[str, dict[str, Any]] = field(default_factory=dict)
    c3_database_diagrams: dict[str, str] = field(default_factory=dict)
    c3_data_models: dict[str, Any] = field(default_factory=dict)
    c3_data_models_diagram: str = ""
    c3_api_contract: dict[str, Any] = field(default_factory=dict)
    c3_dynamic: dict[str, Any] = field(default_factory=dict)
    c3_dynamic_diagram: str = ""
    c4_file_maps: dict[str, dict[str, Any]] = field(default_factory=dict)
    c4_modules: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    test_plans: dict[str, dict[str, Any]] = field(default_factory=dict)
    stage_statuses: list[dict[str, Any]] = field(default_factory=list)


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def _read_text(path: Path) -> str:
    if not path.is_file():
        return ""
    return path.read_text(encoding="utf-8").strip()


def _load_named_subdirs(base_dir: Path) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    specs: dict[str, dict[str, Any]] = {}
    diagrams: dict[str, str] = {}
    if not base_dir.is_dir():
        return specs, diagrams
    for child in sorted(base_dir.iterdir()):
        if not child.is_dir():
            continue
        spec = _read_yaml(child / "spec.yaml")
        if spec:
            specs[child.name] = spec
        diagram = _read_text(child / "diagram.md")
        if diagram:
            diagrams[child.name] = diagram
    return specs, diagrams


def load_spec_bundle(req_path: Path, specs_dir: Path) -> SpecBundle:
    """input/req.yaml と output/specs/ から SpecBundle を構築する。"""
    c3_dir = specs_dir / "03_c3"
    c3_backends, c3_backend_diagrams = _load_named_subdirs(c3_dir / "backend")
    c3_databases, c3_database_diagrams = _load_named_subdirs(c3_dir / "database")

    # C4（コンテナ別 file_map / modules）
    c4_file_maps: dict[str, dict[str, Any]] = {}
    c4_modules: dict[str, list[dict[str, Any]]] = {}
    c4_dir = specs_dir / "04_c4"
    if c4_dir.is_dir():
        for container_dir in sorted(c4_dir.iterdir()):
            if not container_dir.is_dir():
                continue
            slug = container_dir.name
            fm = _read_yaml(container_dir / "file_map" / "spec.yaml")
            if fm:
                c4_file_maps[slug] = fm
            mod_root = container_dir / "modules"
            if mod_root.is_dir():
                mods = [
                    _read_yaml(p)
                    for p in sorted(mod_root.rglob("spec.yaml"))
                ]
                c4_modules[slug] = [m for m in mods if m]

    # 05_test（コンテナ別 plan 等）
    test_plans: dict[str, dict[str, Any]] = {}
    test_dir = specs_dir / "05_test"
    if test_dir.is_dir():
        for plan_file in sorted(test_dir.rglob("spec.yaml")):
            rel = plan_file.relative_to(test_dir)
            key = rel.parts[0] if len(rel.parts) > 1 else "default"
            plan = _read_yaml(plan_file)
            if plan:
                test_plans[key] = plan

    # 各ステージの status.yaml を収集
    stage_statuses: list[dict[str, Any]] = []
    if specs_dir.is_dir():
        for st_file in sorted(specs_dir.rglob("status.yaml")):
            st = _read_yaml(st_file)
            if st:
                st.setdefault("_path", str(st_file.relative_to(specs_dir).as_posix()))
                stage_statuses.append(st)

    return SpecBundle(
        req=_read_yaml(req_path),
        c1=_read_yaml(specs_dir / "01_c1" / "spec.yaml"),
        c1_diagram=_read_text(specs_dir / "01_c1" / "diagram.md"),
        c2=_read_yaml(specs_dir / "02_c2" / "spec.yaml"),
        c2_diagram=_read_text(specs_dir / "02_c2" / "diagram.md"),
        c3_backends=c3_backends,
        c3_backend_diagrams=c3_backend_diagrams,
        c3_databases=c3_databases,
        c3_database_diagrams=c3_database_diagrams,
        c3_data_models=_read_yaml(c3_dir / "data_models" / "spec.yaml"),
        c3_data_models_diagram=_read_text(c3_dir / "data_models" / "diagram.md"),
        c3_api_contract=_read_yaml(c3_dir / "api_contract" / "spec.yaml"),
        c3_dynamic=_read_yaml(c3_dir / "dynamic" / "spec.yaml"),
        c3_dynamic_diagram=_read_text(c3_dir / "dynamic" / "diagram.md"),
        c4_file_maps=c4_file_maps,
        c4_modules=c4_modules,
        test_plans=test_plans,
        stage_statuses=stage_statuses,
    )