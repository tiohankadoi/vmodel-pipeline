from __future__ import annotations

import ast
import os
import subprocess
import sys
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from io_store import read_structured
from linter_runner import get_linter_packages, run_linters
from spec_loader import load_library_policy


def _to_list(val: Any) -> list[Any]:
    return val if isinstance(val, list) else []


def _format_imports(raw_imports: list[Any]) -> list[str]:
    lines: list[str] = []
    for imp in raw_imports:
        if not isinstance(imp, dict):
            continue
        mod = str(imp.get("from", "")).strip()
        if not mod:
            continue
        names = [str(n).strip() for n in _to_list(imp.get("names")) if str(n).strip()]
        if names:
            lines.append(f"from {mod} import {', '.join(names)}")
        else:
            lines.append(f"import {mod}")
    return lines


def _format_params(raw_params: list[Any], is_method: bool = False) -> str:
    parts: list[str] = []
    if is_method:
        parts.append("self")
    for p in raw_params:
        if not isinstance(p, dict):
            continue
        pname = str(p.get("name", "")).strip()
        ptype = str(p.get("type", "")).strip()
        if not pname:
            continue
        if is_method and pname == "self":
            continue
        parts.append(f"{pname}: {ptype}" if ptype else pname)
    return ", ".join(parts)


_PATH_EXTENSIONS = {"db", "sqlite", "sqlite3", "json", "yaml", "yml", "txt", "log", "csv", "env"}


def _is_attr_chain(expr: str) -> bool:
    """Settings.db_path のような属性参照式かを判定する（memos.db 等のファイル名は除外）。"""
    if "." not in expr:
        return False
    parts = expr.split(".")
    if not all(p.isidentifier() for p in parts):
        return False
    return parts[-1].lower() not in _PATH_EXTENSIONS


def _format_constant_entry(c: dict[str, Any]) -> tuple[str, bool]:
    """定数定義を (コード行, 末尾配置の式スタブか) で返す。"""
    cname = str(c["name"]).strip()
    ctype = str(c.get("type", "Any")).strip() or "Any"
    raw_val = c.get("value")

    if raw_val is None or (isinstance(raw_val, str) and not raw_val.strip()):
        return f"{cname}: {ctype} = None  # type: ignore[assignment]", False

    if isinstance(raw_val, (int, float, bool, list, dict, tuple)):
        return f"{cname}: {ctype} = {raw_val!r}", False

    s = str(raw_val).strip()
    try:
        ast.literal_eval(s)
        return f"{cname}: {ctype} = {s}", False
    except (ValueError, SyntaxError):
        pass

    # YAML 上でクォートが外れた単純文字列（例: value: "memos.db"）を安全にリテラル化
    is_str_type = ctype in {"str", "str | None", "Optional[str]"}
    if is_str_type and "(" not in s and ")" not in s and not s.isidentifier() and not _is_attr_chain(s):
        return f"{cname}: {ctype} = {s!r}", False

    # 関数呼び出しや未実装スタブ参照（例: create_app(), Settings.db_path）は import 時に実行せず末尾へスタブ配置
    return f"{cname}: {ctype} = None  # type: ignore[assignment]  # stub_init: {s}", True


def _render_module_stub(spec: dict[str, Any]) -> str:
    lines: list[str] = [
        '"""Auto-generated module stub from C4_MODULE_SPEC."""',
        "",
        "from __future__ import annotations",
        "",
    ]

    imp_lines = _format_imports(_to_list(spec.get("imports")))
    if imp_lines:
        lines.extend(imp_lines)
        lines.extend(["", ""])

    # 定数を「上部リテラル定数」と「末尾の式スタブ（app = create_app() 等）」へ分離
    upper_consts: list[str] = []
    deferred_consts: list[str] = []
    emitted_const_names: set[str] = set()
    for c in _to_list(spec.get("constants")):
        if not isinstance(c, dict) or not c.get("name"):
            continue
        cname = str(c["name"]).strip()
        emitted_const_names.add(cname)
        code_line, is_deferred = _format_constant_entry(c)
        if is_deferred:
            deferred_consts.append(code_line)
        else:
            upper_consts.append(code_line)

    if upper_consts:
        lines.extend(upper_consts)
        lines.extend(["", ""])

    # SQL 定数（sql_statements がある場合。constants と同名のものは重複出力しない）
    sqls = [
        s for s in _to_list(spec.get("sql_statements"))
        if isinstance(s, dict) and s.get("name") and s.get("sql")
        and str(s["name"]).strip() not in emitted_const_names
    ]
    for s in sqls:
        sname = str(s["name"]).strip()
        emitted_const_names.add(sname)
        ssql = str(s["sql"]).strip().replace('"""', '\\"\\"\\"')
        lines.append(f'{sname}: str = """{ssql}"""')
    if sqls:
        lines.extend(["", ""])

    # クラス定義
    for cls in _to_list(spec.get("classes")):
        if not isinstance(cls, dict) or not cls.get("name"):
            continue
        cname = str(cls["name"]).strip()
        kind = str(cls.get("kind", "class")).strip()
        bases = [str(b).strip() for b in _to_list(cls.get("bases")) if str(b).strip()]
        if not bases:
            if kind == "pydantic_model":
                bases = ["BaseModel"]
            elif kind == "exception":
                bases = ["Exception"]
            elif kind == "protocol":
                bases = ["Protocol"]

        header = f"class {cname}({', '.join(bases)}):" if bases else f"class {cname}:"
        lines.append(header)

        doc = str(cls.get("doc", "")).strip()
        if doc:
            lines.append(f'    """{doc}"""')

        attrs = [a for a in _to_list(cls.get("attributes")) if isinstance(a, dict) and a.get("name")]
        methods = [m for m in _to_list(cls.get("methods")) if isinstance(m, dict) and m.get("name")]

        for a in attrs:
            aname = str(a["name"]).strip()
            atype = str(a.get("type", "Any")).strip()
            if "default" in a and a["default"] not in (None, ""):
                raw_def = a["default"]
                if isinstance(raw_def, str):
                    s_def = raw_def.strip()
                    try:
                        ast.literal_eval(s_def)
                        default_val = s_def
                    except (ValueError, SyntaxError):
                        default_val = repr(s_def)
                else:
                    default_val = repr(raw_def)
                lines.append(f"    {aname}: {atype} = {default_val}")
            else:
                lines.append(f"    {aname}: {atype}")

        if attrs and methods:
            lines.append("")

        for m in methods:
            mname = str(m["name"]).strip()
            params_str = _format_params(_to_list(m.get("params")), is_method=True)
            ret = str(m.get("returns", "None")).strip() or "None"
            behavior = str(m.get("behavior", "")).strip()
            lines.append(f"    def {mname}({params_str}) -> {ret}:")
            if behavior:
                lines.append(f'        """{behavior}"""')
            lines.append("        raise NotImplementedError")
            lines.append("")

        if not attrs and not methods:
            lines.append("    pass")
            lines.append("")
        elif not methods:
            lines.append("")
        lines.append("")

    # トップレベル関数定義
    for fn in _to_list(spec.get("functions")):
        if not isinstance(fn, dict) or not fn.get("name"):
            continue
        fname = str(fn["name"]).strip()
        params_str = _format_params(_to_list(fn.get("params")), is_method=False)
        ret = str(fn.get("returns", "None")).strip() or "None"
        behavior = str(fn.get("behavior", "")).strip()
        lines.append(f"def {fname}({params_str}) -> {ret}:")
        if behavior:
            lines.append(f'    """{behavior}"""')
        lines.append("    raise NotImplementedError")
        lines.extend(["", ""])

    # 末尾配置の式スタブ定数（関数・クラス定義の後ろへ出力）
    if deferred_consts:
        lines.extend(deferred_consts)
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _resolve_container_dependencies(
    root: Path,
    package_name: str,
    mod_specs: list[dict[str, Any]],
) -> tuple[list[str], list[str], list[str]]:
    """許可リストと Linter 定義から (dependencies, dev_dependencies, errors) を解決する。"""
    policy = load_library_policy(root)
    errors: list[str] = []
    used_external: set[str] = set()

    for spec in mod_specs:
        slug = str(spec.get("slug", ""))
        for imp in _to_list(spec.get("imports")):
            if not isinstance(imp, dict):
                continue
            mod = str(imp.get("from", "")).strip()
            if not mod:
                continue
            top = mod.split(".")[0]
            if top == package_name:
                continue
            if policy.allow_stdlib and top in sys.stdlib_module_names:
                continue
            if mod in policy.external_libraries or top in policy.external_libraries:
                used_external.add(top)
            else:
                errors.append(
                    f"[{slug}] 許可リスト（config/allowed_libraries.yaml）に存在しない外部ライブラリが参照されています: '{mod}'"
                )

    deps = [
        str(meta.get("package", "")).strip()
        for lib_name, meta in policy.external_libraries.items()
        if isinstance(meta, dict)
        and meta.get("package")
        and (bool(meta.get("always_install", False)) or lib_name.split(".")[0] in used_external)
    ]
    dev_deps = [
        str(meta.get("package", "")).strip()
        for meta in policy.dev_libraries.values()
        if isinstance(meta, dict) and meta.get("package")
    ]
    # config/linters.yaml で有効化された Linter パッケージ（ruff, mypy 等）を自動追加
    dev_deps.extend(get_linter_packages(root))

    return (
        [d for d in dict.fromkeys(deps) if d],
        [d for d in dict.fromkeys(dev_deps) if d],
        errors,
    )


def _render_pyproject(project_name: str, deps: list[str], dev_deps: list[str]) -> str:
    dep_lines = "\n".join(f'  "{d}",' for d in deps)
    dev_lines = "\n".join(f'  "{d}",' for d in dev_deps)
    return (
        '[build-system]\n'
        'requires = ["setuptools>=68.0"]\n'
        'build-backend = "setuptools.build_meta"\n\n'
        '[project]\n'
        f'name = "{project_name}"\n'
        'version = "0.1.0"\n'
        'requires-python = ">=3.11"\n'
        'dependencies = [\n'
        f'{dep_lines}\n'
        ']\n\n'
        '[project.optional-dependencies]\n'
        'dev = [\n'
        f'{dev_lines}\n'
        ']\n\n'
        '[tool.pytest.ini_options]\n'
        'testpaths = ["tests"]\n'
        'pythonpath = ["."]\n'
    )


def _render_dockerfile(package_name: str) -> str:
    return (
        "FROM python:3.12-slim\n"
        "WORKDIR /workspace\n"
        "COPY pyproject.toml ./\n"
        f"COPY {package_name}/ ./{package_name}/\n"
        'RUN pip install --no-cache-dir -e ".[dev]"\n'
        f'CMD ["uvicorn", "{package_name}.main:app", "--host", "0.0.0.0", "--port", "8000"]\n'
    )


def _render_compose(container_slugs: list[str]) -> str:
    lines = ["services:"]
    for idx, slug in enumerate(container_slugs):
        port = 8000 + idx
        lines.extend(
            [
                f"  {slug}:",
                "    build:",
                f"      context: ./{slug}",
                "    ports:",
                f'      - "{port}:8000"',
            ]
        )
    return "\n".join(lines) + "\n"


def _ensure_venv(dist_dir: Path) -> tuple[str, str]:
    """検証用仮想環境を用意し、(python_bin, pip_bin) を返す。"""
    venv_dir = Path("/tmp/venv") if os.name != "nt" else (dist_dir / ".venv")
    py_bin = venv_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    pip_bin = venv_dir / ("Scripts/pip.exe" if os.name == "nt" else "bin/pip")
    if not py_bin.exists():
        subprocess.run([sys.executable, "-m", "venv", str(venv_dir)], check=True)
    return str(py_bin), str(pip_bin)


def _verify_container_stubs(
    root: Path,
    dist_dir: Path,
    container_dir: Path,
    package_name: str,
    generated_files: list[str],
    log_fn: Callable[[str], None],
) -> list[str]:
    errors: list[str] = []
    py_bin, _ = _ensure_venv(dist_dir)

    # 1. 構文チェック（py_compile）
    py_paths = [str(container_dir / rel) for rel in generated_files if rel.endswith(".py")]
    if py_paths:
        log_fn(f"  [検証 1/3] py_compile 構文チェック ({len(py_paths)} ファイル)")
        res_comp = subprocess.run(
            [py_bin, "-m", "py_compile"] + py_paths,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if res_comp.returncode != 0:
            errors.append(f"構文エラー ({package_name}): {res_comp.stderr.strip() or res_comp.stdout.strip()}")
            return errors
        log_fn("  [検証 1/3] 構文チェック OK")

    # 2. import 疎通チェック（依存パッケージは初期セットアップで /tmp/venv へ同期済み）
    mod_names = [
        rel[:-3].replace("/", ".")
        for rel in generated_files
        if rel.endswith(".py") and not rel.endswith("__init__.py")
    ]
    log_fn(f"  [検証 2/3] import 疎通チェック: {', '.join(mod_names)}")
    import_script = (
        "import importlib, sys\n"
        "sys.path.insert(0, '.')\n"
        f"for m in {mod_names!r}:\n"
        "    importlib.import_module(m)\n"
    )
    res_imp = subprocess.run(
        [py_bin, "-c", import_script],
        cwd=str(container_dir),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if res_imp.returncode != 0:
        errors.append(f"import 疎通エラー ({package_name}): {res_imp.stderr.strip() or res_imp.stdout.strip()}")
        return errors
    log_fn("  [検証 2/3] import 疎通 OK")

    # 3. config/linters.yaml に基づくスタブフェーズの Linter 実行（自動整形＋規約チェック）
    log_fn("  [検証 3/3] Linter チェック (phase=stub)")
    lint_errors = run_linters(
        root=root,
        target_dir=container_dir,
        phase="stub",
        language="python",
        python_bin=py_bin,
    )
    if lint_errors:
        errors.extend(lint_errors)
    else:
        log_fn("  [検証 3/3] Linter チェック OK")
    return errors


def generate_project_stubs(
    root: Path,
    dist_dir: Path,
    log_fn: Callable[[str], None] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """C4-1 / C4-2 の確定仕様からプロジェクト骨格・スタブを生成し、検証結果を返す。"""
    emit = log_fn or (lambda _msg: None)
    errors: list[str] = []
    containers_manifest: list[dict[str, Any]] = []
    dist_dir.mkdir(parents=True, exist_ok=True)

    fmap_paths = sorted((root / "output" / "specs" / "04_c4").glob("*/file_map/spec.yaml"))
    if not fmap_paths:
        return {}, ["file_map/spec.yaml が見つかりません"]

    for fmap_path in fmap_paths:
        fmap = read_structured(fmap_path) or {}
        c_slug = str(fmap.get("container_slug", "")).strip() or fmap_path.parent.parent.name
        pkg_name = str(fmap.get("package_name", "app")).strip() or "app"
        container_dir = dist_dir / c_slug
        pkg_dir = container_dir / pkg_name
        pkg_dir.mkdir(parents=True, exist_ok=True)
        (container_dir / "tests").mkdir(parents=True, exist_ok=True)

        emit(f"[Container: {c_slug}] スタブ生成開始 -> {container_dir.relative_to(root).as_posix()}")

        # __init__.py を生成
        init_path = pkg_dir / "__init__.py"
        if not init_path.exists():
            init_path.write_text("", encoding="utf-8")

        mod_specs: list[dict[str, Any]] = []
        generated_files: list[str] = []

        for fentry in _to_list(fmap.get("files")):
            if not isinstance(fentry, dict):
                continue
            slug = str(fentry.get("slug", "")).strip()
            cref = str(fentry.get("component_ref", "")).strip()
            rel_path = str(fentry.get("file_path", "")).strip().replace("\\", "/")
            if not slug or not rel_path:
                continue

            spec_path = root / "output" / "specs" / "04_c4" / c_slug / "modules" / cref / slug / "spec.yaml"
            if not spec_path.exists():
                errors.append(f"[{c_slug}] モジュール仕様が見つかりません: {spec_path.relative_to(root).as_posix()}")
                continue

            spec = read_structured(spec_path) or {}
            mod_specs.append(spec)

            out_py = container_dir / rel_path
            out_py.parent.mkdir(parents=True, exist_ok=True)
            out_py.write_text(_render_module_stub(spec), encoding="utf-8")
            generated_files.append(rel_path)

        emit(f"  生成ファイル ({len(generated_files)} 件): {', '.join(generated_files)}")

        deps, dev_deps, dep_errors = _resolve_container_dependencies(root, pkg_name, mod_specs)
        errors.extend(dep_errors)

        (container_dir / "pyproject.toml").write_text(
            _render_pyproject(c_slug.replace("_", "-"), deps, dev_deps),
            encoding="utf-8",
        )
        (container_dir / "Dockerfile").write_text(
            _render_dockerfile(pkg_name),
            encoding="utf-8",
        )

        if not dep_errors:
            errors.extend(
                _verify_container_stubs(root, dist_dir, container_dir, pkg_name, generated_files, emit)
            )

        containers_manifest.append(
            {
                "container_slug": c_slug,
                "container_dir": container_dir.relative_to(root).as_posix(),
                "package_name": pkg_name,
                "dependencies": deps,
                "dev_dependencies": dev_deps,
                "generated_files": generated_files,
            }
        )

    compose_file = "compose.yaml"
    (dist_dir / compose_file).write_text(
        _render_compose([c["container_slug"] for c in containers_manifest]),
        encoding="utf-8",
    )

    manifest = {
        "level": "C4_STUB_MANIFEST",
        "dist_dir": dist_dir.relative_to(root).as_posix(),
        "compose_file": compose_file,
        "containers": containers_manifest,
    }
    return manifest, errors


def _build_from_import_pairs(raw_imports: list[Any]) -> list[tuple[str, str]]:
    """from <mod> import <name> 形式の (mod, name) ペアを抽出する。"""
    pairs: list[tuple[str, str]] = []
    for imp in raw_imports:
        if not isinstance(imp, dict):
            continue
        mod = str(imp.get("from", "")).strip()
        if not mod:
            continue
        for n in _to_list(imp.get("names")):
            name = str(n).strip()
            if name:
                pairs.append((mod, name))
    return pairs


def _normalize_type_expr(type_expr: str, from_pairs: list[tuple[str, str]]) -> str:
    """from import 済みのシンボルに対する冗長なモジュール修飾（例: app.schemas.Memo -> Memo）を除去する。"""
    result = type_expr
    for mod, name in from_pairs:
        result = re.sub(rf"\b{re.escape(mod)}\.{re.escape(name)}\b", name, result)
    return result


def restore_app_stubs(root: Path, dist_dir: Path) -> list[str]:
    """tests/ 等を温存したまま、C4-2 仕様から app/*.py のみをスタブ状態へ復元する。"""
    fmap_paths = sorted((root / "output" / "specs" / "04_c4").glob("*/file_map/spec.yaml"))
    if not fmap_paths:
        raise RuntimeError("output/specs/04_c4/*/file_map/spec.yaml が見つかりません")

    restored: list[str] = []
    for fmap_path in fmap_paths:
        fmap = read_structured(fmap_path) or {}
        c_slug = str(fmap.get("container_slug", "")).strip() or fmap_path.parent.parent.name
        container_dir = dist_dir / c_slug
        if not (container_dir / "tests").exists():
            raise RuntimeError(
                f"{container_dir.relative_to(root).as_posix()}/tests が見つかりません。"
                "先に from_stub モードでスタブとテストを生成してください"
            )

        for fentry in _to_list(fmap.get("files")):
            if not isinstance(fentry, dict):
                continue
            slug = str(fentry.get("slug", "")).strip()
            cref = str(fentry.get("component_ref", "")).strip()
            rel_path = str(fentry.get("file_path", "")).strip().replace("\\", "/")
            if not slug or not rel_path:
                continue

            spec_path = (
                root / "output" / "specs" / "04_c4" / c_slug
                / "modules" / cref / slug / "spec.yaml"
            )
            if not spec_path.exists():
                raise RuntimeError(
                    f"モジュール仕様が見つかりません: {spec_path.relative_to(root).as_posix()}"
                )

            spec = read_structured(spec_path) or {}
            out_py = container_dir / rel_path
            out_py.parent.mkdir(parents=True, exist_ok=True)
            out_py.write_text(_render_module_stub(spec), encoding="utf-8")
            restored.append(f"{c_slug}/{rel_path}")

    return restored