import re
import shutil
from pathlib import Path
import yaml
from io_store import read_structured, unit_is_passed


def _deep_merge(base: dict, override: dict) -> dict:
    merged = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _deep_merge(merged[k], v)
        else:
            merged[k] = v
    return merged


def sanitize_slug(raw: str, fallback: str) -> str:
    cleaned = re.sub(r"[^a-z0-9_]+", "_", str(raw).strip().lower()).strip("_")
    return cleaned or fallback.lower()


def apply_item_vars(
    text: str,
    item_id: str = "",
    item_slug: str = "",
    container_slug: str = "",
    component_ref: str = "",
    dist_dir: str = "",
    file_path: str = "",
) -> str:
    return (
        text.replace("{item_id}", item_id)
        .replace("{item_slug}", item_slug)
        .replace("{container_slug}", container_slug)
        .replace("{component_ref}", component_ref)
        .replace("{dist_dir}", dist_dir)
        .replace("{file_path}", file_path)
    )


def load_stage(stage_path: Path) -> dict:
    stage = yaml.safe_load(stage_path.read_text(encoding="utf-8"))
    if not isinstance(stage, dict):
        raise ValueError(f"ステージ定義が空または不正なYAMLです: {stage_path}")
    return stage


def load_options(root: Path) -> dict:
    options: dict = {}
    tmpl_path = root / "config" / "option.template.yaml"
    if tmpl_path.exists():
        options = yaml.safe_load(tmpl_path.read_text(encoding="utf-8")) or {}
    user_path = root / "input" / "option.yaml"
    if user_path.exists():
        user_opt = yaml.safe_load(user_path.read_text(encoding="utf-8")) or {}
        options = _deep_merge(options, user_opt)
    return options


def should_run(root: Path, stage: dict, options: dict) -> tuple[bool, str]:
    opt_key = stage.get("option_key")
    deliverables = options.get("deliverables") or {}
    mode = str(deliverables.get(opt_key, "auto")).strip().lower() if opt_key else "auto"

    if mode == "skip":
        return False, f"option ({opt_key}=skip)"
    if mode == "always":
        return True, f"option ({opt_key}=always)"

    run_if = stage.get("run_if")
    if not run_if:
        return True, "default"

    source_path = root / run_if["source"]
    if not source_path.exists():
        return False, f"参照元が見つかりません ({run_if['source']})"
    data = read_structured(source_path) or {}
    containers = data.get("containers") or []
    externals = data.get("external_systems") or []

    if "min_active_nodes" in run_if:
        exclude_types = set(run_if.get("exclude_types") or ["Database"])
        active = [c for c in containers if c.get("type") not in exclude_types]
        count = len(active) + len(externals)
        if count < int(run_if["min_active_nodes"]):
            return False, f"実行コンテナ+外部システム数が {count} 件（閾値: {run_if['min_active_nodes']}）"

    if "exists_container_type" in run_if:
        req_types = set(run_if["exists_container_type"])
        if not any(c.get("type") in req_types for c in containers):
            return False, f"対象コンテナ種別 {sorted(req_types)} が存在しません"

    return True, "run_if一致"


def resolve_output_paths(root: Path, outputs: dict) -> tuple[Path, Path | None]:
    """outputs 定義から (status保存ディレクトリ, 主成果物ファイルパス) を返す。"""
    if "status_dir" in outputs:
        out_dir = root / outputs["status_dir"]
        artifact = (root / outputs["code"]) if "code" in outputs else None
        return out_dir, artifact
    yaml_path = root / outputs["yaml"]
    return yaml_path.parent, yaml_path


def _toposort_targets(
    targets: list[tuple[str, str, dict]],
    depends_key: str = "depends_on",
) -> list[tuple[str, str, dict]]:
    order_index = {slug: i for i, (_, slug, _) in enumerate(targets)}
    by_slug = {slug: entry for entry in targets for _, slug, _ in [entry]}
    in_degree: dict[str, int] = {slug: 0 for _, slug, _ in targets}
    dependents: dict[str, list[str]] = {slug: [] for _, slug, _ in targets}

    for _, slug, item in targets:
        for dep in item.get(depends_key) or []:
            dep_slug = str(dep).strip()
            if dep_slug in by_slug and dep_slug != slug:
                in_degree[slug] += 1
                dependents[dep_slug].append(slug)

    ready = sorted([s for s, d in in_degree.items() if d == 0], key=lambda s: order_index[s])
    result: list[tuple[str, str, dict]] = []
    while ready:
        cur = ready.pop(0)
        result.append(by_slug[cur])
        for nxt in dependents[cur]:
            in_degree[nxt] -= 1
            if in_degree[nxt] == 0:
                ready.append(nxt)
                ready.sort(key=lambda s: order_index[s])

    if len(result) < len(targets):
        seen = {slug for _, slug, _ in result}
        result.extend([entry for entry in targets if entry[1] not in seen])
    return result


def resolve_for_each(root: Path, cfg: dict) -> list[tuple[str, str, dict]]:
    src_pattern = cfg["source"]
    if "*" in src_pattern:
        source_paths = sorted(root.glob(src_pattern))
    else:
        p = root / src_pattern
        source_paths = [p] if p.exists() else []
    if not source_paths:
        return []

    id_key = cfg.get("id_key", "id")
    slug_key = cfg.get("slug_key", "slug")
    include = cfg.get("include") or {}
    exclude = cfg.get("exclude") or {}

    all_targets: list[tuple[str, str, dict]] = []
    for source_path in source_paths:
        data = read_structured(source_path) or {}
        raw_items = data.get(cfg["items_key"], [])
        if not isinstance(raw_items, list):
            raise ValueError(
                f"for_each 対象 '{cfg['items_key']}' はリストである必要があります（現在: {type(raw_items).__name__}）"
            )
        parent_c_slug = str(data.get("container_slug", "")).strip()
        parent_c_ref = str(data.get("container_ref", "")).strip()

        group_targets: list[tuple[str, str, dict]] = []
        for raw_item in raw_items:
            if include and not all(raw_item.get(k) in vals for k, vals in include.items()):
                continue
            if any(raw_item.get(k) in vals for k, vals in exclude.items()):
                continue
            item = dict(raw_item)
            if parent_c_slug and "container_slug" not in item:
                item["container_slug"] = parent_c_slug
            if parent_c_ref and "container_ref" not in item:
                item["container_ref"] = parent_c_ref
            item_id = str(item[id_key])
            item_slug = sanitize_slug(item.get(slug_key, ""), item_id)
            group_targets.append((item_id, item_slug, item))

        if cfg.get("order_by_depends_on"):
            depends_key = cfg.get("depends_key", "depends_on")
            group_targets = _toposort_targets(group_targets, depends_key=depends_key)
        all_targets.extend(group_targets)

    return all_targets


def build_dependency_inputs(root: Path, stage: dict, item: dict) -> list[dict]:
    dep_cfg = stage.get("depends_on_inputs")
    if not dep_cfg:
        return []
    depends_key = dep_cfg.get("depends_key", "depends_on")
    path_tmpl = dep_cfg["path_template"]
    purpose = dep_cfg.get("purpose", "依存先モジュールの確定済み仕様")
    c_slug = str(item.get("container_slug", "")).strip()

    extra: list[dict] = []
    for dep in item.get(depends_key) or []:
        dep_slug = str(dep).strip()
        rel_pattern = (
            path_tmpl.replace("{dep_slug}", dep_slug)
            .replace("{container_slug}", c_slug)
        )
        matched = sorted(root.glob(rel_pattern)) if "*" in rel_pattern else [root / rel_pattern]
        for file_path in matched:
            if file_path.exists():
                extra.append(
                    {
                        "path": file_path.relative_to(root).as_posix(),
                        "purpose": purpose,
                        "content": read_structured(file_path),
                    }
                )
    return extra

def resolve_diagram_type(stage: dict, options: dict) -> str:
    diagrams_enabled = bool((options.get("diagrams") or {}).get("enabled", True))
    raw_type = str(stage.get("diagram_type", "graph")).strip().lower()
    return raw_type if diagrams_enabled else "none"


def resolve_dist_dir(root: Path, options: dict) -> Path:
    rel = str((options.get("output") or {}).get("dist_dir", "dist/project")).strip() or "dist/project"
    return root / rel


def build_policy_inputs(stage: dict, options: dict) -> list[dict]:
    policies = options.get("policies") or {}
    if not stage.get("use_policies") or not policies:
        return []
    return [
        {
            "path": "option://policies",
            "purpose": "設計方針のオプション設定（マイグレーション方針など、指定がある場合は優先的に従うこと）",
            "content": policies,
        }
    ]


def inspect_stage_state(root: Path, stage_path: Path) -> str:
    """ステージの状態を 'SKIP' / 'PASS' / 'PENDING' のいずれかで返す。"""
    stage = load_stage(stage_path)
    options = load_options(root)
    dist_rel = resolve_dist_dir(root, options).relative_to(root).as_posix()

    can_run, _ = should_run(root, stage, options)
    if not can_run:
        return "SKIP"

    for_each = stage.get("for_each")
    if not for_each:
        outputs = {
            k: apply_item_vars(v, dist_dir=dist_rel)
            for k, v in stage["outputs"].items()
        }
        out_dir, artifact = resolve_output_paths(root, outputs)
        return "PASS" if unit_is_passed(out_dir, artifact) else "PENDING"

    targets = resolve_for_each(root, for_each)
    if not targets:
        src_pattern = for_each["source"]
        has_src = bool(list(root.glob(src_pattern))) if "*" in src_pattern else (root / src_pattern).exists()
        return "SKIP" if has_src else "PENDING"

    for item_id, item_slug, item in targets:
        c_slug = str(item.get("container_slug", "")).strip()
        comp_ref = str(item.get("component_ref", "")).strip()
        f_path = str(item.get("file_path", "")).strip()
        outputs = {
            k: apply_item_vars(
                v, item_id, item_slug,
                container_slug=c_slug, component_ref=comp_ref,
                dist_dir=dist_rel, file_path=f_path,
            )
            for k, v in stage["outputs"].items()
        }
        out_dir, artifact = resolve_output_paths(root, outputs)
        if not unit_is_passed(out_dir, artifact):
            return "PENDING"
    return "PASS"


def clear_stage_outputs(root: Path, stage_path: Path) -> None:
    """指定ステージの成果物ディレクトリを削除して再実行可能にする。"""
    stage = load_stage(stage_path)
    outputs = stage["outputs"]
    base_out = outputs.get("status_dir") or outputs.get("yaml")
    if "{" in base_out:
        target_dir = root / base_out.split("{")[0].rstrip("/")
    elif "status_dir" in outputs:
        target_dir = root / base_out
    else:
        target_dir = (root / base_out).parent
    if target_dir.exists():
        shutil.rmtree(target_dir)