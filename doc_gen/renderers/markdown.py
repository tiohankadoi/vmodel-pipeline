from __future__ import annotations

from typing import Any


class Raw(str):
    """すでに Markdown セル向けにエスケープ・整形済みの文字列マーカー。"""


def esc(val: Any) -> str:
    """Markdown テーブルセル向けにエスケープする。"""
    if isinstance(val, Raw):
        return str(val)
    if val is None:
        return "-"
    if isinstance(val, bool):
        return "Yes" if val else "No"
    if isinstance(val, list):
        return ", ".join(esc(v) for v in val) if val else "-"
    text = str(val).replace("|", "\\|").replace("\r\n", "<br>").replace("\n", "<br>")
    return text if text else "-"


def table(headers: list[str], rows: list[list[Any]]) -> str:
    if not rows:
        return "_（定義なし）_\n"
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join(["---"] * len(headers)) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(esc(cell) for cell in row) + " |")
    return "\n".join(lines) + "\n"


def bullets(items: list[Any]) -> str:
    if not items:
        return "_（なし）_\n"
    return "\n".join(f"- {item}" for item in items) + "\n"


def diagram_block(text: str) -> str:
    if not text:
        return ""
    if "```" in text:
        return text + "\n"
    return f"```mermaid\n{text}\n```\n"


def kv_table(mapping: dict[str, Any], labels: dict[str, str] | None = None) -> str:
    rows = [
        [labels.get(k, k) if labels else k, v]
        for k, v in mapping.items()
    ]
    return table(["項目", "内容"], rows)


def render_handoff(title: str, handoff: dict[str, Any]) -> str:
    if not handoff:
        return ""
    out = [f"### {title}\n"]
    if handoff.get("design_focus"):
        out.append(f"- **設計フォーカス:** {handoff['design_focus']}\n")
    for key, heading in [
        ("relevant_constraints", "関連制約"),
        ("decisions_required", "決定事項"),
        ("c2_done_criteria", "完了基準"),
        ("c3_done_criteria", "完了基準"),
        ("c3_5_done_criteria", "完了基準"),
    ]:
        items = handoff.get(key)
        if items:
            out.append(f"\n**{heading}**\n\n{bullets(items)}")
    return "\n".join(out) + "\n"


def nav(back_path: str = "./INDEX.md") -> str:
    return f"[← 目次へ戻る]({back_path})\n"