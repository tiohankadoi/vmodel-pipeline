from __future__ import annotations

from pathlib import Path
from typing import Any

from io_store import read_structured
from linter_runner import load_naming_conventions
from spec_loader import load_project_blueprint
from stage_resolver import load_options, resolve_dist_dir


def _read_text_item(path: Path, display_path: str, purpose: str) -> dict[str, Any] | None:
    if not path.exists():
        return None
    return {
        "path": display_path,
        "purpose": purpose,
        "content": path.read_text(encoding="utf-8"),
    }


def _read_yaml_item(path: Path, display_path: str, purpose: str) -> dict[str, Any] | None:
    if not path.exists():
        return None
    return {
        "path": display_path,
        "purpose": purpose,
        "content": read_structured(path),
    }


def _naming_item(root: Path) -> dict[str, Any]:
    return {
        "path": "slice://naming_conventions/python",
        "purpose": "対象言語で遵守すべき命名規約（Ruff N ルール対応）",
        "content": load_naming_conventions(root, language="python"),
    }


def _container_stubs(
    root: Path, container_slug: str, dist_dir: Path, slugs: set[str] | None = None
) -> list[dict[str, Any]]:
    bp = load_project_blueprint(root, container_slug=container_slug)
    cb = bp.containers.get(container_slug)
    if not cb:
        return []
    items: list[dict[str, Any]] = []
    container_dir = dist_dir / container_slug
    for f in cb.files:
        if slugs is not None and f.slug not in slugs:
            continue
        stub_path = container_dir / f.file_path
        item = _read_text_item(
            stub_path,
            f"stub://{container_slug}/{f.file_path}",
            f"生成済みスタブの実コード（{f.slug} / role={f.role}。import先・関数名・引数・型はこれに厳密一致させること）",
        )
        if item:
            items.append(item)
    return items


def build_test_context_slices(
    root: Path,
    slice_name: str,
    target_item: dict[str, Any],
) -> list[dict[str, Any]]:
    """05_test 系ステージ向けの最小コンテキストスライスを組み立てる。"""
    c_slug = str(target_item.get("container_slug", "")).strip()
    options = load_options(root)
    dist_dir = resolve_dist_dir(root, options)
    plan_path = root / "output" / "specs" / "05_test" / c_slug / "plan" / "spec.yaml"
    conftest_path = dist_dir / c_slug / "tests" / "conftest.py"

    items: list[dict[str, Any]] = [_naming_item(root)]

    if slice_name == "test_plan":
        for p, disp, purpose in (
            (root / "input" / "req.yaml", "input/req.yaml", "原本の機能要件・受け入れ基準（結合テストの網羅元）"),
            (root / "output" / "specs" / "03_c3" / "api_contract" / "spec.yaml", "output/specs/03_c3/api_contract/spec.yaml", "API契約・エラー応答・コンポーネントI/F"),
            (root / "output" / "specs" / "03_c3" / "data_models" / "spec.yaml", "output/specs/03_c3/data_models/spec.yaml", "データモデル・DTO・DBテーブル定義"),
            (root / "output" / "specs" / "04_c4" / c_slug / "file_map" / "spec.yaml", f"output/specs/04_c4/{c_slug}/file_map/spec.yaml", "モジュール一覧と依存関係"),
        ):
            entry = _read_yaml_item(p, disp, purpose)
            if entry:
                items.append(entry)
        items.extend(_container_stubs(root, c_slug, dist_dir))
        return items

    if slice_name == "test_conftest":
        plan = _read_yaml_item(
            plan_path,
            f"output/specs/05_test/{c_slug}/plan/spec.yaml",
            "確定済みのテスト計画（conftest_contract のフィクスチャ名・一時DB差し替え方針に厳密に従うこと）",
        )
        if plan:
            items.append(plan)
        items.extend(_container_stubs(root, c_slug, dist_dir))
        return items

    if slice_name == "test_unit":
        target_slug = str(target_item.get("slug", "")).strip()
        bp = load_project_blueprint(root, container_slug=c_slug)
        cb = bp.containers.get(c_slug)

        plan_data = read_structured(plan_path) if plan_path.exists() else {}
        if isinstance(plan_data, dict):
            items.append(
                {
                    "path": f"slice://test_plan/{target_slug}",
                    "purpose": "このモジュールの単体テスト設計方針と conftest 契約",
                    "content": {
                        "conftest_contract": plan_data.get("conftest_contract"),
                        "target": target_item,
                    },
                }
            )

        conftest = _read_text_item(
            conftest_path,
            f"tests://{c_slug}/tests/conftest.py",
            "確定済みの conftest.py（利用可能なフィクスチャ名と型はここから正確に参照すること）",
        )
        if conftest:
            items.append(conftest)

        if cb:
            fentry = cb.files_by_slug.get(target_slug)
            if fentry:
                # 対象モジュールの C4-2 仕様
                spec_path = (
                    root / "output" / "specs" / "04_c4" / c_slug
                    / "modules" / fentry.component_ref / fentry.slug / "spec.yaml"
                )
                spec_item = _read_yaml_item(
                    spec_path,
                    spec_path.relative_to(root).as_posix(),
                    "テスト対象モジュールの詳細設計仕様（期待される振る舞い・例外・SQLの根拠）",
                )
                if spec_item:
                    items.append(spec_item)

                # 対象モジュール＋直接依存先のスタブ実コード
                needed_slugs = {target_slug} | set(fentry.depends_on)
                items.extend(_container_stubs(root, c_slug, dist_dir, slugs=needed_slugs))
        return items

    if slice_name == "test_integration":
        plan_data = read_structured(plan_path) if plan_path.exists() else {}
        if isinstance(plan_data, dict):
            items.append(
                {
                    "path": "slice://test_plan/integration",
                    "purpose": "結合テストケース一覧と conftest 契約",
                    "content": {
                        "conftest_contract": plan_data.get("conftest_contract"),
                        "integration_test_cases": plan_data.get("integration_test_cases"),
                    },
                }
            )
        conftest = _read_text_item(
            conftest_path,
            f"tests://{c_slug}/tests/conftest.py",
            "確定済みの conftest.py（client フィクスチャ等の定義元）",
        )
        if conftest:
            items.append(conftest)

        for p, disp, purpose in (
            (root / "input" / "req.yaml", "input/req.yaml", "原本の機能要件・受け入れ基準"),
            (root / "output" / "specs" / "03_c3" / "api_contract" / "spec.yaml", "output/specs/03_c3/api_contract/spec.yaml", "エンドポイントURL・HTTPメソッド・ステータスコード・エラー形式"),
            (root / "output" / "specs" / "03_c3" / "data_models" / "spec.yaml", "output/specs/03_c3/data_models/spec.yaml", "リクエスト/レスポンス JSON フィールド定義"),
        ):
            entry = _read_yaml_item(p, disp, purpose)
            if entry:
                items.append(entry)

        items.extend(_container_stubs(root, c_slug, dist_dir))
        return items

    return []