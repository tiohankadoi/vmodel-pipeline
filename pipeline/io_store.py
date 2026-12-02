import json
from datetime import datetime
from pathlib import Path
from typing import Any
import yaml
from llm import ChatResult
from validator import extract_block


def log(trace_path: Path, message: str) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[{ts}] {message}"
    print(line, flush=True)
    with trace_path.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def log_llm_meta(trace_path: Path, label: str, res: ChatResult) -> None:
    log(
        trace_path,
        f"  [{label}] done={res.done_reason}, tokens={res.eval_count}, "
        f"content_len={len(res.content)}, thinking_len={len(res.thinking)}",
    )


def read_structured(file_path: Path) -> Any:
    raw = file_path.read_text(encoding="utf-8")
    if file_path.suffix in {".yaml", ".yml"}:
        return yaml.safe_load(raw)
    if file_path.suffix == ".json":
        return json.loads(raw)
    return raw


def load_inputs_json(
    root: Path,
    input_defs: list[dict],
    extra_items: list[dict] | None = None,
) -> str:
    items = list(extra_items or [])
    for entry in input_defs:
        rel_path = entry["path"]
        purpose = entry.get("purpose", "")
        optional = bool(entry.get("optional", False))
        if "*" in rel_path:
            matched = sorted(root.glob(rel_path))
            if not matched:
                if optional:
                    continue
                raise FileNotFoundError(f"ワイルドカードに一致する入力がありません: {rel_path}")
            for file_path in matched:
                items.append(
                    {
                        "path": file_path.relative_to(root).as_posix(),
                        "purpose": purpose,
                        "content": read_structured(file_path),
                    }
                )
        else:
            file_path = root / rel_path
            if not file_path.exists():
                if optional:
                    continue
                raise FileNotFoundError(f"入力ファイルが見つかりません: {file_path}")
            items.append(
                {
                    "path": rel_path,
                    "purpose": purpose,
                    "content": read_structured(file_path),
                }
            )
    return json.dumps({"input_files": items}, ensure_ascii=False, indent=2)


def write_status(
    status_path: Path,
    stage_label: str,
    status: str,
    phase: str,
    attempt: int,
    reason: str,
    issues: list[str],
) -> None:
    payload = {
        "stage": stage_label,
        "status": status,
        "phase": phase,
        "attempt": attempt,
        "reason": reason,
        "issues": issues,
    }
    status_path.parent.mkdir(parents=True, exist_ok=True)
    status_path.write_text(
        yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )


def unit_is_passed(out_dir: Path, artifact_path: Path | None = None) -> bool:
    status_path = out_dir / "status.yaml"
    target_path = artifact_path if artifact_path is not None else (out_dir / "spec.yaml")
    if not status_path.exists() or not target_path.exists():
        return False
    data = yaml.safe_load(status_path.read_text(encoding="utf-8")) or {}
    return str(data.get("status", "")).strip().upper() == "PASS"


def save_outputs(
    root: Path,
    outputs: dict,
    artifact: str,
    diagram_type: str = "graph",
) -> list[str]:
    saved: list[str] = []
    if "yaml" in outputs:
        yaml_body = extract_block(artifact, "yaml") or ""
        out_path = root / outputs["yaml"]
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(yaml_body.strip() + "\n", encoding="utf-8")
        saved.append(outputs["yaml"])
    if "code" in outputs:
        code_body = extract_block(artifact, "python") or ""
        out_path = root / outputs["code"]
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(code_body.strip() + "\n", encoding="utf-8")
        saved.append(outputs["code"])
    if "diagram" in outputs:
        out_path = root / outputs["diagram"]
        if diagram_type == "none":
            if out_path.exists():
                out_path.unlink()
        else:
            lang = "text" if diagram_type == "wireframe" else "mermaid"
            body = extract_block(artifact, lang) or ""
            if body:
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(f"```{lang}\n{body.strip()}\n```\n", encoding="utf-8")
                saved.append(outputs["diagram"])
    return saved