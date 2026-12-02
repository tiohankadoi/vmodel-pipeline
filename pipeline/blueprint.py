from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class LibraryPolicy:
    allow_stdlib: bool = True
    external_libraries: dict[str, dict[str, Any]] = field(default_factory=dict)
    dev_libraries: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def allowed_external_names(self) -> set[str]:
        return set(self.external_libraries.keys())


@dataclass(frozen=True)
class TableSpec:
    table_name: str
    primary_key: str
    columns: set[str] = field(default_factory=set)
    column_types: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class EndpointSpec:
    id: str
    requirement_ref: str
    method: str
    full_path: str
    summary: str
    handler_component: str
    path_params: list[str] = field(default_factory=list)
    query_params: list[str] = field(default_factory=list)
    request_dto: str = "none"
    success_status: int = 200
    response_dto: str = "none"
    error_responses: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class OperationSpec:
    name: str
    inputs: str = "none"
    output: str = "none"
    raises: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ComponentContract:
    component_ref: str
    role: str = ""
    operations: list[OperationSpec] = field(default_factory=list)
    required_models: set[str] = field(default_factory=set)
    required_exceptions: set[str] = field(default_factory=set)

    @property
    def needs_schema(self) -> bool:
        return bool(self.required_models)

    @property
    def needs_exception(self) -> bool:
        return bool(self.required_exceptions)


@dataclass(frozen=True)
class FileEntry:
    slug: str
    file_path: str
    module_name: str
    role: str
    component_ref: str
    responsibility: str = ""
    depends_on: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ImportSpec:
    module: str
    names: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ModuleSpec:
    container_slug: str
    slug: str
    file_path: str
    role: str
    component_ref: str
    summary: str = ""
    imports: list[ImportSpec] = field(default_factory=list)
    raw_imports: list[Any] = field(default_factory=list)
    constants: list[dict[str, Any]] = field(default_factory=list)
    classes: list[dict[str, Any]] = field(default_factory=list)
    functions: list[dict[str, Any]] = field(default_factory=list)
    sql_statements: list[dict[str, Any]] = field(default_factory=list)
    exported_symbols: set[str] = field(default_factory=set)
    callables: dict[str, list[dict[str, Any]]] = field(default_factory=dict)


@dataclass
class ContainerBlueprint:
    container_slug: str
    package_name: str = "app"
    c3_component_ids: set[str] = field(default_factory=set)
    c3_adj: dict[str, set[str]] = field(default_factory=dict)
    files: list[FileEntry] = field(default_factory=list)
    modules: dict[str, ModuleSpec] = field(default_factory=dict)
    toposorted_slugs: list[str] = field(default_factory=list)

    @property
    def files_by_slug(self) -> dict[str, FileEntry]:
        return {f.slug: f for f in self.files}

    @property
    def files_by_module(self) -> dict[str, FileEntry]:
        return {f.module_name: f for f in self.files}

    def slugs_by_role(self, role: str) -> set[str]:
        return {f.slug for f in self.files if f.role == role}

    def slugs_by_component(self, component_ref: str) -> list[str]:
        return [f.slug for f in self.files if f.component_ref == component_ref]


@dataclass
class ProjectBlueprint:
    library_policy: LibraryPolicy = field(default_factory=LibraryPolicy)
    model_names: set[str] = field(default_factory=set)
    dto_names: set[str] = field(default_factory=set)
    tables: dict[str, TableSpec] = field(default_factory=dict)
    base_path: str = ""
    endpoints: list[EndpointSpec] = field(default_factory=list)
    component_contracts: dict[str, ComponentContract] = field(default_factory=dict)
    containers: dict[str, ContainerBlueprint] = field(default_factory=dict)

    @property
    def all_schema_types(self) -> set[str]:
        return self.model_names | self.dto_names