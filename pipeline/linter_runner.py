from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any
import yaml


def load_linter_config(root: Path) -> dict[str, Any]:
    path = root / "config" / "linters.yaml"
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def load_naming_conventions(root: Path, language: str = "python") -> dict[str, Any]:
    """config/linters.yaml から対象言語の命名規約（naming_conventions）を返す。"""
    cfg = load_linter_config(root)
    lang_cfg = (cfg.get("languages") or {}).get(language) or {}
    conv = lang_cfg.get("naming_conventions")
    return conv if isinstance(conv, dict) else {}


def get_linter_packages(root: Path, language: str = "python") -> list[str]:
    """pyproject.toml の dev_dependencies に追加すべき Linter パッケージ一覧を返す。"""
    cfg = load_linter_config(root)
    lang_cfg = (cfg.get("languages") or {}).get(language) or {}
    linters = lang_cfg.get("linters") or {}
    packages: list[str] = []
    for meta in linters.values():
        if isinstance(meta, dict) and meta.get("enabled", True) and meta.get("package"):
            pkg = str(meta["package"]).strip()
            if pkg:
                packages.append(pkg)
    return list(dict.fromkeys(packages))


def _check_file_rules(
    target_dir: Path, file_rules: dict[str, Any], language: str
) -> list[str]:
    errors: list[str] = []
    max_lines = int(file_rules.get("max_lines_per_file") or 0)
    exclude_dirs = set(file_rules.get("exclude_dirs") or [])
    ext = ".py" if language == "python" else ""

    if max_lines <= 0 or not ext:
        return errors

    for file_path in sorted(target_dir.rglob(f"*{ext}")):
        if any(part in exclude_dirs for part in file_path.parts):
            continue
        lines = file_path.read_text(encoding="utf-8", errors="replace").splitlines()
        if len(lines) > max_lines:
            rel = file_path.relative_to(target_dir).as_posix()
            errors.append(
                f"[file_rule] {rel} が {len(lines)} 行あり、上限（{max_lines} 行）を超えています"
            )
    return errors


def _exec_tool(
    cmd: list[str], cwd: Path, cmd_prefix: list[str] | None = None
) -> subprocess.CompletedProcess[str]:
    full_cmd = list(cmd_prefix or []) + cmd
    return subprocess.run(
        full_cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def run_linters(
    root: Path,
    target_dir: Path,
    phase: str = "impl",
    language: str = "python",
    python_bin: str = "python",
    cmd_prefix: list[str] | None = None,
    target_paths: list[str] | None = None,
) -> list[str]:
    """config/linters.yaml に従って自動整形と静的チェックを実行し、エラー一覧を返す。

    Args:
        root: パイプラインのルートディレクトリ
        target_dir: チェック対象アプリのルートディレクトリ（例: output/dist/memo-api/memo_api）
        phase: "stub" または "impl"
        language: 対象言語（既定: "python"）
        python_bin: 実行する Python バイナリパス（例: "/tmp/venv/bin/python"）
        cmd_prefix: Docker exec 等のプレフィックスコマンド（ローカル実行時は None）
        target_paths: チェック対象の相対パス一覧（未指定時は "." 全体）
    """
    cfg = load_linter_config(root)
    lang_cfg = (cfg.get("languages") or {}).get(language) or {}
    if not lang_cfg:
        return []

    errors: list[str] = []
    file_rules = lang_cfg.get("file_rules") or {}
    errors.extend(_check_file_rules(target_dir, file_rules, language))

    paths = target_paths or ["."]
    linters = lang_cfg.get("linters") or {}

    for name, meta in linters.items():
        if not isinstance(meta, dict) or not meta.get("enabled", True):
            continue
        allowed_phases = meta.get("phases") or ["stub", "impl"]
        if phase not in allowed_phases:
            continue

        module = str(meta.get("module") or name).strip()

        # 1. 安全な自動整形（有効時のみ）
        if meta.get("auto_fix") and meta.get("fix_args"):
            fix_cmd = [python_bin, "-m", module] + [str(a) for a in meta["fix_args"]] + paths
            _exec_tool(fix_cmd, target_dir, cmd_prefix=cmd_prefix)

        # 2. 本チェック実行
        check_args = [str(a) for a in (meta.get("check_args") or [])]
        extra_ignore = (meta.get("phase_ignore") or {}).get(phase) or []
        if extra_ignore and module == "ruff":
            check_args.extend(["--extend-ignore", ",".join(str(x) for x in extra_ignore)])

        check_cmd = [python_bin, "-m", module] + check_args + paths
        res = _exec_tool(check_cmd, target_dir, cmd_prefix=cmd_prefix)

        if res.returncode != 0:
            raw_out = (res.stdout or "").strip() or (res.stderr or "").strip()
            lines = [ln.strip() for ln in raw_out.splitlines() if ln.strip()]
            if not lines:
                errors.append(f"[{name}] 終了コード {res.returncode} で失敗しました")
            else:
                for ln in lines[:20]:
                    errors.append(f"[{name}] {ln}")
                if len(lines) > 20:
                    errors.append(f"[{name}] ...他 {len(lines) - 20} 件の指摘あり")

    return errors
