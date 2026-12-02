from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from io_store import read_structured
from linter_runner import run_linters
from spec_loader import load_project_blueprint
from validator import extract_block, check_japanese_comments

# スタブ未実装（NotImplementedError）以外の、テストコード側の明確な欠陥を示すパターン
_TEST_CODE_BUG_PATTERNS = (
    re.compile(r"\bSyntaxError\b"),
    re.compile(r"\bIndentationError\b"),
    re.compile(r"\bImportError\b"),
    re.compile(r"\bModuleNotFoundError\b"),
    re.compile(r"\bNameError\b"),
    re.compile(r"\bAttributeError\b"),
    re.compile(r"\bTypeError\b"),
    re.compile(r"fixture '[^']+' not found"),
)


def _find_container_dir(target_path: Path) -> Path:
    for parent in target_path.parents:
        if parent.name == "tests":
            return parent.parent
    return target_path.parent


def _check_test_ast(code: str, is_unit_test: bool = False) -> list[str]:
    """テストコード特有の致命的ミス（monkeypatch.setattr の引数形式誤り等）を AST で検出する。"""
    errors: list[str] = []
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return errors

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr == "setattr":
            if (
                len(node.args) >= 3
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                target_str = node.args[0].value
                attr_hint = (
                    node.args[1].value
                    if isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str)
                    else "属性名"
                )
                errors.append(
                    f"{node.lineno}行目: monkeypatch.setattr の第1引数に文字列 '{target_str}' を渡した 3 引数呼び出しは "
                    f"TypeError になります。モジュール本体を渡す 3 引数形式（例: monkeypatch.setattr(mod, '{attr_hint}', value)）"
                    f"または 2 引数形式（例: monkeypatch.setattr('{target_str}.{attr_hint}', value)）に修正してください"
                )
    
    if is_unit_test and "TestClient" not in code:
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            arg_names = {a.arg for a in node.args.args}
            if "client" in arg_names:
                continue
            for sub in ast.walk(node):
                if (
                    isinstance(sub, ast.Call)
                    and isinstance(sub.func, ast.Attribute)
                    and sub.func.attr == "json"
                    and not sub.args
                    and isinstance(sub.func.value, ast.Name)
                    and sub.func.value.id in {"response", "res", "resp"}
                ):
                    errors.append(
                        f"{sub.lineno}行目: 単体テストで `{sub.func.value.id}.json()` が呼ばれています。"
                        "FastAPI の JSONResponse には .json() メソッドが存在しないため、"
                        "`json.loads(response.body)` を使用してください"
                    )

    return errors


def analyze_test_plan(
    root: Path,
    data: dict[str, Any],
    target_item: dict[str, Any] | None = None,
) -> list[str]:
    """05_test_1_plan の静的検証（file_map との整合・全機能要件の網羅）。"""
    errors: list[str] = []
    c_slug = str(data.get("container_slug", "")).strip() or str((target_item or {}).get("container_slug", "")).strip()
    bp = load_project_blueprint(root, container_slug=c_slug)
    cb = bp.containers.get(c_slug)

    known_slugs = set(cb.files_by_slug.keys()) if cb else set()
    seen_targets: set[str] = set()
    unit_targets = data.get("unit_test_targets") or []
    if not unit_targets:
        errors.append("unit_test_targets は 1 件以上定義してください")

    for idx, t in enumerate(unit_targets):
        if not isinstance(t, dict):
            errors.append(f"unit_test_targets[{idx}] はマッピングである必要があります")
            continue
        slug = str(t.get("slug", "")).strip()
        if not slug:
            errors.append(f"unit_test_targets[{idx}].slug が空です")
            continue
        if slug in seen_targets:
            errors.append(f"unit_test_targets に slug '{slug}' が重複しています")
        seen_targets.add(slug)
        if known_slugs and slug not in known_slugs:
            errors.append(
                f"unit_test_targets[{idx}].slug '{slug}' が file_map に存在しません（定義済み: {sorted(known_slugs)}）"
            )
        if not (t.get("test_cases") or []):
            errors.append(f"unit_test_targets[{idx}] ('{slug}') の test_cases が空です")

    # req.yaml の全機能要件が integration_test_cases で網羅されているか
    req_path = root / "input" / "req.yaml"
    if req_path.exists():
        req_data = read_structured(req_path) or {}
        req_ids = {
            str(fr.get("id", "")).strip()
            for fr in (req_data.get("functional_requirements") or [])
            if isinstance(fr, dict) and fr.get("id")
        }
        covered_ids = {
            str(tc.get("requirement_ref", "")).strip()
            for tc in (data.get("integration_test_cases") or [])
            if isinstance(tc, dict) and tc.get("requirement_ref")
        }
        missing_frs = sorted(req_ids - covered_ids)
        if missing_frs:
            errors.append(
                f"req.yaml の機能要件が integration_test_cases から漏れています: {missing_frs}"
            )

    return errors


def verify_test_code(
    root: Path,
    stage: dict[str, Any],
    artifact: str,
    mode: str = "test_file",
) -> list[str]:
    """生成されたテストコードを実コンテナ上へ一時配置し、Ruff・pytest収集・Valid Red を検証する。"""
    code = extract_block(artifact, "python")
    if not code:
        return ["```python コードブロックが見つかりません"]

    jp_errors = check_japanese_comments(code)
    if jp_errors:
        return jp_errors

    code_rel = (stage.get("outputs") or {}).get("code", "")
    if not code_rel:
        return ["ステージ定義の outputs.code が設定されていません"]

    is_unit_test = mode == "test_file" and "integration" not in str(code_rel)
    ast_errors = _check_test_ast(code, is_unit_test=is_unit_test)
    if ast_errors:
        return ast_errors
    
    target_path = root / code_rel
    container_dir = _find_container_dir(target_path)
    existed = target_path.exists()
    backup = target_path.read_text(encoding="utf-8") if existed else None

    errors: list[str] = []
    try:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(code.strip() + "\n", encoding="utf-8")

        # 1. Linter チェック（config/linters.yaml の test フェーズ）
        errors.extend(
            run_linters(
                root=root,
                target_dir=container_dir,
                phase="test",
                language="python",
                python_bin=sys.executable,
                target_paths=[target_path.relative_to(container_dir).as_posix()],
            )
        )
        if errors:
            return errors

        # 2. pytest 収集チェック（import エラー・未定義フィクスチャ・構文不備の検出）
        collect_target = str(container_dir / "tests") if mode == "conftest" else str(target_path)
        res_col = subprocess.run(
            [sys.executable, "-m", "pytest", "--collect-only", "-q", collect_target],
            cwd=str(container_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        # conftest 単体時はテスト 0 件（exit code 5）を正常扱いとする
        allowed_codes = {0, 5} if mode == "conftest" else {0}
        if res_col.returncode not in allowed_codes:
            out = (res_col.stdout + "\n" + res_col.stderr).strip()
            errors.append(
                f"pytest テスト収集エラー (exit={res_col.returncode}):\n{out[-1500:]}"
            )
            return errors

        if mode == "conftest":
            return errors

        # 3. テスト実行による Valid Red チェック
        res_run = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "--tb=short", str(target_path)],
            cwd=str(container_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        # exit=0（Pydantic/例外テスト等で全件PASS）は正常
        if res_run.returncode == 0:
            return errors

        combined = (res_run.stdout + "\n" + res_run.stderr).strip()
        if res_run.returncode != 1:
            errors.append(
                f"pytest が異常終了しました (exit={res_run.returncode}):\n{combined[-1500:]}"
            )
            return errors

        # 失敗理由にテストコード側の欠陥（TypeError / AttributeError / NameError / 未定義fixture等）がないか確認
        bug_hits = [p.pattern for p in _TEST_CODE_BUG_PATTERNS if p.search(combined)]
        if bug_hits:
            errors.append(
                "スタブ未実装（NotImplementedError）以外のテストコード起因エラーが検出されました。"
                "スタブの関数名・引数・戻り値・fixture 名を確認して修正してください:\n"
                f"{combined[-1800:]}"
            )
    finally:
        if existed and backup is not None:
            target_path.write_text(backup, encoding="utf-8")
        elif target_path.exists():
            target_path.unlink()

    return errors