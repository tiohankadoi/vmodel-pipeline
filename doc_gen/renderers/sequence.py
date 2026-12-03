from __future__ import annotations

from typing import Any


def build_sequence_diagram(dyn: dict[str, Any]) -> str:
    """C3 Dynamic の spec.yaml から決定論的に Mermaid sequenceDiagram を生成する。"""
    participants = dyn.get("participants", [])
    flows = dyn.get("flows", [])
    if not flows:
        return ""

    lines = ["sequenceDiagram", "    autonumber"]
    for p in participants:
        pid = p.get("id", "")
        pname = p.get("name", pid)
        if pid:
            lines.append(f"    participant {pid} as {pname}")

    first_id = participants[0].get("id") if participants else None
    last_id = participants[-1].get("id") if participants else None
    normal_colors = ["rgb(240, 240, 240)", "rgb(230, 238, 245)"]

    for idx, flow in enumerate(flows):
        kind = flow.get("kind", "normal")
        color = "rgb(255, 225, 225)" if kind == "error" else normal_colors[idx % len(normal_colors)]
        req_ref = flow.get("requirement_ref", "")
        title = f"{req_ref}: {flow.get('name', '')}".strip(": ")

        lines.append("")
        lines.append(f"    rect {color}")
        if first_id and last_id:
            lines.append(f"    Note over {first_id}, {last_id}: {title}")

        call_stack: list[tuple[str, str]] = []
        for step in flow.get("steps", []):
            src = str(step.get("from", ""))
            dst = str(step.get("to", ""))
            action = str(step.get("action", "")).replace("\n", " ")

            arrow = "->>"
            reverse_idx = next(
                (i for i in range(len(call_stack) - 1, -1, -1) if call_stack[i] == (dst, src)),
                None,
            )
            if reverse_idx is not None:
                arrow = "-->>"
                call_stack = call_stack[:reverse_idx]
            else:
                caller_idx = next(
                    (i for i in range(len(call_stack) - 1, -1, -1) if call_stack[i][0] == dst),
                    None,
                )
                if caller_idx is not None:
                    arrow = "-->>"
                    call_stack = call_stack[:caller_idx]
                else:
                    call_stack.append((src, dst))

            lines.append(f"    {src} {arrow} {dst}: {action}")
        lines.append("    end")

    return "```mermaid\n" + "\n".join(lines) + "\n```\n"