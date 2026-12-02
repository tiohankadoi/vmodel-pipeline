import io
import re
import tokenize
from typing import Any
import yaml
import ast


_JP_CHAR_RE = re.compile(r"[\u3040-\u309F\u30A0-\u30FF\u4E00-\u9FFF]")
_ASCII_ALPHA_RE = re.compile(r"[A-Za-z]")
_TOOL_PRAGMA_PREFIXES = (
    "type:",
    "noqa",
    "pylint:",
    "mypy:",
    "ruff:",
    "pragma:",
    "fmt:",
    "isort:",
    "pyright:",
)


def check_japanese_comments(code: str) -> list[str]:
    """英語のみで書かれた自然文コメントを検出し、静的検証エラーとして返す。"""
    errors: list[str] = []
    try:
        tokens = tokenize.generate_tokens(io.StringIO(code).readline)
        for tok_type, tok_str, (line_no, _), _, _ in tokens:
            if tok_type != tokenize.COMMENT:
                continue
            body = tok_str.lstrip("#").strip()
            if not body:
                continue
            lower_body = body.lower()
            if any(lower_body.startswith(p) for p in _TOOL_PRAGMA_PREFIXES):
                continue
            if _ASCII_ALPHA_RE.search(body) and not _JP_CHAR_RE.search(body):
                errors.append(
                    f"{line_no}行目のコメント '{tok_str}' が英語のみで記述されています。日本語で記述してください"
                )
    except tokenize.TokenError:
        pass
    return errors


def extract_block(text: str, lang: str) -> str | None:
    pattern = rf"```{re.escape(lang)}\s*\n(.*?)```"
    match = re.search(pattern, text, re.DOTALL | re.IGNORECASE)
    return match.group(1).strip() if match else None


def _check_structure(data: Any, tmpl: Any, path: str = "root") -> list[str]:
    errors: list[str] = []
    if isinstance(tmpl, dict):
        if not isinstance(data, dict):
            return [f"{path} はマッピング(dict)である必要があります"]
        for key, tmpl_val in tmpl.items():
            if key not in data:
                errors.append(f"必須キー '{path}.{key}' が不足しています")
            else:
                errors.extend(_check_structure(data[key], tmpl_val, f"{path}.{key}"))
    elif isinstance(tmpl, list):
        if not isinstance(data, list):
            return [f"{path} はリストである必要があります"]
        if len(tmpl) > 0 and len(data) == 0:
            errors.append(f"リスト '{path}' は1件以上の要素が必要です")
        elif len(tmpl) > 0:
            for idx, item in enumerate(data):
                errors.extend(_check_structure(item, tmpl[0], f"{path}[{idx}]"))
    elif isinstance(tmpl, str):
        if data is None or (isinstance(data, str) and not data.strip()):
            errors.append(f"'{path}' が空です。具体的な値を記入してください")
    return errors


def _collect_strings(obj: Any) -> list[str]:
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, list):
        return [s for item in obj for s in _collect_strings(item)]
    if isinstance(obj, dict):
        return [s for val in obj.values() for s in _collect_strings(val)]
    return []


def _has_japanese(text: str) -> bool:
    return bool(re.search(r"[\u3040-\u309f\u30a0-\u30ff\u4e00-\u9fff]", text))


def _validate_diagram(markdown_text: str, diagram_type: str) -> list[str]:
    if diagram_type == "none":
        return []

    if diagram_type == "wireframe":
        if not extract_block(markdown_text, "text"):
            return ["```text コードブロック（ワイヤーフレーム）が見つかりません"]
        return []

    mermaid = extract_block(markdown_text, "mermaid")
    if not mermaid:
        return ["```mermaid コードブロックが見つかりません"]

    errors: list[str] = []
    first_line = next((ln.strip() for ln in mermaid.splitlines() if ln.strip()), "")

    if diagram_type == "graph":
        if not first_line.startswith("graph TD"):
            errors.append(f"Mermaidの1行目は 'graph TD' にしてください（現在: '{first_line}'）")
        if "-->" not in mermaid:
            errors.append("Mermaid図に関係線（-->）が含まれていません")
        if not _has_japanese(mermaid):
            errors.append("Mermaid図のラベル・説明が英語になっています。日本語で記述してください")
    elif diagram_type == "sequence":
        if not first_line.startswith("sequenceDiagram"):
            errors.append(f"Mermaidの1行目は 'sequenceDiagram' にしてください（現在: '{first_line}'）")
        if "->>" not in mermaid and "-->" not in mermaid:
            errors.append("Mermaidシーケンス図にメッセージ矢印（->> 等）が含まれていません")
        if not _has_japanese(mermaid):
            errors.append("Mermaidシーケンス図のラベル・メッセージが英語になっています。日本語で記述してください")
    elif diagram_type == "er":
        if not first_line.startswith("erDiagram"):
            errors.append(f"Mermaidの1行目は 'erDiagram' にしてください（現在: '{first_line}'）")
        if "{" not in mermaid or "}" not in mermaid:
            errors.append("Mermaid ER図にエンティティ定義（{ ... }）が含まれていません")

    return errors


def validate_spec(
    markdown_text: str,
    template_yaml: str,
    diagram_type: str = "graph",
) -> list[str]:
    errors = _validate_diagram(markdown_text, diagram_type)

    yaml_text = extract_block(markdown_text, "yaml")
    if not yaml_text:
        errors.append("```yaml コードブロックが見つかりません")
        return errors

    try:
        data = yaml.safe_load(yaml_text)
    except yaml.YAMLError as e:
        return errors + [f"YAMLの構文エラー: {e}"]

    tmpl = yaml.safe_load(template_yaml)
    errors.extend(_check_structure(data, tmpl))

    values = [s for s in _collect_strings(data) if len(s.strip()) >= 8]
    if values and not any(_has_japanese(s) for s in values):
        errors.append("YAMLの説明文が英語になっています。すべての自然言語の値は日本語で記述してください")

    return errors


def parse_review(text: str) -> tuple[bool, str, list[str]]:
    raw = extract_block(text, "yaml") or text.strip()
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as e:
        return False, "レビュー応答のYAML解析エラー", [f"レビュー応答のYAML解析に失敗しました: {e}"]

    if not isinstance(data, dict):
        return False, "レビュー応答の形式エラー", ["レビュー応答がYAMLオブジェクト形式ではありません"]

    status = str(data.get("status", "")).strip().upper()
    reason = str(data.get("reason", "")).strip()
    issues = data.get("issues") or []
    if not isinstance(issues, list):
        issues = [str(issues)]

    if status == "PASS":
        return True, reason or "レビュー基準を満たしています", []
    return False, reason or "レビュー基準を満たしていません", [str(i) for i in issues] or ["レビューでFAILと判定されました"]


def validate_code(markdown_text: str, max_lines: int = 300) -> list[str]:
    code = extract_block(markdown_text, "python")
    if not code:
        return ["```python コードブロックが見つかりません"]
    errors: list[str] = []
    lines = code.splitlines()
    if len(lines) > max_lines:
        errors.append(f"コードが {len(lines)} 行あり、上限（{max_lines} 行）を超えています")
    try:
        ast.parse(code)
    except SyntaxError as e:
        errors.append(f"Python 構文エラー: {e}")
    return errors