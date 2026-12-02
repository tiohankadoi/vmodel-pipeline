from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

from io_store import read_structured
from linter_runner import run_linters
from validator import check_japanese_comments, extract_block


def _find_container_dir(target_path: Path, rel_file_path: str) -> Path:
    parts_count = len(Path(rel_file_path).parts)
    cur = target_path
    for _ in range(parts_count):
        cur = cur.parent
    return cur


def _has_not_implemented_raise(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if not isinstance(node, ast.Raise) or node.exc is None:
            continue
        exc = node.exc
        if isinstance(exc, ast.Name) and exc.id == "NotImplementedError":
            return True
        if isinstance(exc, ast.Call) and isinstance(exc.func, ast.Name) and exc.func.id == "NotImplementedError":
            return True
    return False


def _check_public_symbols(root: Path, tree: ast.Module, target_item: dict[str, Any]) -> list[str]:
    """C4-2 仕様で定義された公開クラス・公開メソッド・公開関数が実装に残っているか検証する。"""
    c_slug = str(target_item.get("container_slug", "")).strip()
    comp_ref = str(target_item.get("component_ref", "")).strip()
    slug = str(target_item.get("slug", "")).strip()
    spec_path = (
        root / "output" / "specs" / "04_c4" / c_slug
        / "modules" / comp_ref / slug / "spec.yaml"
    )
    if not spec_path.exists():
        return []

    spec = read_structured(spec_path) or {}
    if not isinstance(spec, dict):
        return []

    defined_classes: dict[str, set[str]] = {}
    defined_funcs: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            methods = {
                n.name for n in node.body
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
            defined_classes[node.name] = methods
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            defined_funcs.add(node.name)

    errors: list[str] = []
    for cls in spec.get("classes") or []:
        if not isinstance(cls, dict) or not cls.get("name"):
            continue
        cname = str(cls["name"]).strip()
        if cname not in defined_classes:
            errors.append(f"スタブ/C4-2 で定義されたクラス '{cname}' が実装から欠落しています")
            continue
        for m in cls.get("methods") or []:
            if not isinstance(m, dict) or not m.get("name"):
                continue
            mname = str(m["name"]).strip()
            if (not mname.startswith("_") or mname == "__init__") and mname not in defined_classes[cname]:
                errors.append(
                    f"クラス '{cname}' のメソッド '{mname}' が実装から欠落しています"
                )

    for fn in spec.get("functions") or []:
        if not isinstance(fn, dict) or not fn.get("name"):
            continue
        fname = str(fn["name"]).strip()
        if not fname.startswith("_") and fname not in defined_funcs:
            errors.append(f"スタブ/C4-2 で定義された関数 '{fname}' が実装から欠落しています")

    return errors


def _is_external_stub_not_implemented(combined_output: str, target_rel_path: str) -> bool:
    """失敗原因が実装対象ファイル以外の未実装スタブ（NotImplementedError）のみか判定する。"""
    if "NotImplementedError" not in combined_output:
        return False
    trace_files = re.findall(r"^([^\s:]+\.py):\d+:\s+in\s+", combined_output, flags=re.MULTILINE)
    if not trace_files:
        return False
    normalized_target = target_rel_path.replace("\\", "/")
    if any(f.replace("\\", "/").endswith(normalized_target) for f in trace_files):
        return False
    error_lines = [
        ln.strip() for ln in combined_output.splitlines()
        if ln.strip().startswith("E   ")
    ]
    return bool(error_lines) and all("NotImplementedError" in ln for ln in error_lines)


def _run_pytest_green(
    container_dir: Path,
    test_path: Path,
    label: str,
    target_rel_path: str = "",
) -> list[str]:
    res = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--tb=short", str(test_path)],
        cwd=str(container_dir),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if res.returncode == 0:
        return []
    combined = (res.stdout + "\n" + res.stderr).strip()
    if target_rel_path and _is_external_stub_not_implemented(combined, target_rel_path):
        return []
    return [f"{label} ({test_path.relative_to(container_dir).as_posix()}) が失敗しました (exit={res.returncode}):\n{combined[-2000:]}"]


def verify_impl_code(
    root: Path,
    stage: dict[str, Any],
    artifact: str,
    target_item: dict[str, Any] | None = None,
) -> list[str]:
    """本実装コードを実コンテナへ一時配置し、AST・import・Linter・対応テストの Green を検証する。"""
    code = extract_block(artifact, "python")
    if not code:
        return ["```python コードブロックが見つかりません"]

    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return [f"Python 構文エラー: {e}"]

    jp_errors = check_japanese_comments(code)
    if jp_errors:
        return jp_errors

    if _has_not_implemented_raise(tree):
        return ["`raise NotImplementedError` が残っています。すべてのメソッド・関数を本実装に置き換えてください"]

    item = target_item or {}
    errors = _check_public_symbols(root, tree, item)
    if errors:
        return errors

    code_rel = (stage.get("outputs") or {}).get("code", "")
    if not code_rel:
        return ["ステージ定義の outputs.code が設定されていません"]

    rel_file_path = str(item.get("file_path", "")).strip()
    slug = str(item.get("slug", "")).strip()
    role = str(item.get("role", "")).strip().lower()

    target_path = root / code_rel
    container_dir = _find_container_dir(target_path, rel_file_path) if rel_file_path else target_path.parent.parent
    rel_from_container = target_path.relative_to(container_dir).as_posix()

    existed = target_path.exists()
    backup = target_path.read_text(encoding="utf-8") if existed else None

    try:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(code.strip() + "\n", encoding="utf-8")

        # 1. import 疎通チェック
        mod_dotted = rel_from_container[:-3].replace("/", ".") if rel_from_container.endswith(".py") else ""
        if mod_dotted:
            res_imp = subprocess.run(
                [sys.executable, "-c", f"import {mod_dotted}"],
                cwd=str(container_dir),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if res_imp.returncode != 0:
                out = (res_imp.stdout + "\n" + res_imp.stderr).strip()
                errors.append(f"import 疎通エラー ({mod_dotted}):\n{out[-1500:]}")
                return errors

        # 2. Linter チェック（config/linters.yaml の impl フェーズ: ruff + mypy + 300行制限）
        errors.extend(
            run_linters(
                root=root,
                target_dir=container_dir,
                phase="impl",
                language="python",
                python_bin=sys.executable,
                target_paths=[rel_from_container],
            )
        )
        if errors:
            return errors

        # 3. 対応する単体テストの Green チェック
        unit_test_path = container_dir / "tests" / "unit" / f"test_{slug}.py"
        if unit_test_path.exists():
            errors.extend(
                _run_pytest_green(
                    container_dir, unit_test_path, "単体テスト",
                    target_rel_path=rel_from_container,
                )
            )
            if errors:
                return errors

        # 4. エントリポイント実装時は API 結合テストの Green チェックまで一気通貫で検証
        if role == "entrypoint":
            api_test_path = container_dir / "tests" / "integration" / "test_api.py"
            if api_test_path.exists():
                errors.extend(
                    _run_pytest_green(
                        container_dir, api_test_path, "API結合テスト",
                        target_rel_path=rel_from_container,
                    )
                )
    finally:
        if existed and backup is not None:
            target_path.write_text(backup, encoding="utf-8")
        elif target_path.exists():
            target_path.unlink()

    return errors


def run_final_verification(
    root: Path,
    log_fn: Callable[[str], None] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """07_verify: マニフェスト配下の全コンテナに対して最終検証（構文・スタブ残存・Linter・全pytest）を実行する。"""
    def _log(msg: str) -> None:
        if log_fn:
            log_fn(msg)

    manifest_path = root / "output" / "specs" / "04_c4" / "stubs" / "manifest.yaml"
    if not manifest_path.exists():
        return {"status": "FAIL"}, [f"マニフェストが見つかりません: {manifest_path}"]

    manifest = read_structured(manifest_path) or {}
    containers = manifest.get("containers") or []
    all_errors: list[str] = []
    container_reports: list[dict[str, Any]] = []

    for c in containers:
        c_slug = str(c.get("container_slug", "")).strip()
        c_dir = root / str(c.get("container_dir", "")).strip()
        pkg_name = str(c.get("package_name", "app")).strip() or "app"
        c_errors: list[str] = []

        _log(f"[Container: {c_slug}] 最終検証開始 -> {c_dir.relative_to(root).as_posix()}")

        # 1. スタブ残存チェック（app/ 配下）
        pkg_dir = c_dir / pkg_name
        py_files = sorted(pkg_dir.rglob("*.py")) if pkg_dir.exists() else []
        for py_file in py_files:
            try:
                tree = ast.parse(py_file.read_text(encoding="utf-8"))
            except SyntaxError as e:
                c_errors.append(f"[{c_slug}] 構文エラー ({py_file.name}): {e}")
                continue
            if _has_not_implemented_raise(tree):
                c_errors.append(
                    f"[{c_slug}] {py_file.relative_to(c_dir).as_posix()} に NotImplementedError が残っています"
                )

        # 2. 全ファイル py_compile チェック（app/ + tests/）
        tests_dir = c_dir / "tests"
        compile_targets = py_files + (sorted(tests_dir.rglob("*.py")) if tests_dir.exists() else [])
        _log(f"  [検証 1/3] py_compile 構文チェック ({len(compile_targets)} ファイル)")
        for py_file in compile_targets:
            res_c = subprocess.run(
                [sys.executable, "-m", "py_compile", str(py_file)],
                cwd=str(c_dir),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if res_c.returncode != 0:
                c_errors.append(f"[{c_slug}] py_compile 失敗 ({py_file.name}): {res_c.stderr.strip()}")

        # 3. 本番パッケージに対する Linter チェック（impl: ruff + mypy + 300行制限）
        _log(f"  [検証 2/3] Linter チェック (phase=impl, target={pkg_name})")
        lint_errs = run_linters(
            root=root,
            target_dir=c_dir,
            phase="impl",
            language="python",
            python_bin=sys.executable,
            target_paths=[pkg_name],
        )
        c_errors.extend(f"[{c_slug}] {e}" for e in lint_errs)

        # 4. 全テスト実行（単体＋結合）
        _log("  [検証 3/3] pytest 全テスト実行 (unit + integration)")
        res_pt = subprocess.run(
            [sys.executable, "-m", "pytest", "-v", "--tb=short", "tests"],
            cwd=str(c_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        pytest_summary = (res_pt.stdout or "").strip().splitlines()
        for ln in pytest_summary[-15:]:
            _log(f"    {ln}")
        if res_pt.returncode != 0:
            combined = (res_pt.stdout + "\n" + res_pt.stderr).strip()
            c_errors.append(f"[{c_slug}] pytest 全件実行が失敗しました (exit={res_pt.returncode}):\n{combined[-2000:]}")

        container_reports.append(
            {
                "container_slug": c_slug,
                "status": "PASS" if not c_errors else "FAIL",
                "checked_files": len(compile_targets),
                "pytest_exit_code": res_pt.returncode,
                "pytest_tail": pytest_summary[-5:],
                "error_count": len(c_errors),
            }
        )
        all_errors.extend(c_errors)

    report = {
        "level": "FINAL_VERIFICATION_REPORT",
        "status": "PASS" if not all_errors else "FAIL",
        "containers": container_reports,
    }
    return report, all_errors