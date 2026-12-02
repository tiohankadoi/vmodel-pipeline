_DIAGRAM_HINTS = {
    "none": (
        "図（Mermaid・ワイヤーフレーム）の出力は不要です。"
        "共通ガイドやステージ指示に図の作成指示がある場合も無視し、```yaml コードブロックのみを1つ出力してください。"
    ),
    "sequence": "図のブロックは ```mermaid とし、1行目を `sequenceDiagram` として記述してください（graph TD は使わないこと）。",
    "er": "図のブロックは ```mermaid とし、1行目を `erDiagram` として記述してください（graph TD は使わないこと）。",
    "wireframe": "図のブロックは ```text とし、ASCII ワイヤーフレームを記述してください（Mermaid は使わないこと）。",
}


def build_generate_prompt(
    role_system: str,
    guide: str,
    stage: dict,
    inputs_json: str,
    is_retry: bool = False,
    diagram_type: str = "graph",
) -> tuple[str, str]:
    system = f"{role_system.strip()}\n\n{guide.strip()}"
    criteria = "\n".join(f"- {c}" for c in stage.get("review_criteria", []))
    out_fmt = str(stage.get("output_format", "yaml")).strip().lower()
    tmpl = str(stage.get("template", "")).strip()

    if out_fmt == "python":
        tmpl_section = f"## 出力コードひな形\n```python\n{tmpl}\n```\n\n" if tmpl else ""
        user = (
            f"## 指示\n{stage['instruction'].strip()}\n\n"
            f"## 完了条件\n{criteria}\n\n"
            f"{tmpl_section}"
            "## 出力形式（最優先）\n"
            "YAML や図ではなく、完全な Python ソースコードを ```python コードブロック 1 つだけで出力してください。\n\n"
            "## 入力ファイル一覧（以下の JSON 配列 input_files に含まれる全ファイルを読み込んで反映すること）\n"
            f"```json\n{inputs_json}\n```"
        )
    else:
        user = (
            f"## 指示\n{stage['instruction'].strip()}\n\n"
            f"## 完了条件\n{criteria}\n\n"
            f"## 出力YAMLテンプレート\n```yaml\n{tmpl}\n```\n\n"
            "## 入力ファイル一覧（以下の JSON 配列 input_files に含まれる全ファイルを読み込んで反映すること）\n"
            f"```json\n{inputs_json}\n```"
        )
        if diagram_type in _DIAGRAM_HINTS:
            user += f"\n\n## 図の出力方針（最優先）\n{_DIAGRAM_HINTS[diagram_type]}"

    if is_retry:
        user += (
            "\n\n## 差し戻し修正の指示\n"
            "input_files に含まれる最新の status.yaml（判定結果と指摘事項）と draft.md（前回出力）を確認し、"
            "すべての指摘を解消した完全な成果物を再出力してください。"
        )
    return system, user


def build_review_prompt(
    role_system: str,
    stage: dict,
    inputs_json: str,
    artifact_text: str,
    diagram_type: str = "graph",
) -> tuple[str, str]:
    system = role_system.strip()
    criteria = "\n".join(f"- {c}" for c in stage.get("review_criteria", []))
    user = (
        f"## ステージ指示\n{stage['instruction'].strip()}\n\n"
        f"## レビュー基準\n{criteria}\n\n"
        "## 入力ファイル一覧（以下の JSON 配列 input_files に含まれる全ファイルと照合すること）\n"
        f"```json\n{inputs_json}\n```\n\n"
        f"## レビュー対象成果物\n{artifact_text.strip()}"
    )
    if diagram_type == "none":
        user += (
            "\n\n## レビュー補足（最優先）\n"
            "出力オプションにより図（Mermaid・ワイヤーフレーム）の出力は OFF です。"
            "レビュー基準に図に関する項目があっても対象外として無視し、YAML の内容のみをレビューしてください。"
        )
    return system, user


def build_finalize_prompt(
    stage: dict,
    thinking: str,
    diagram_type: str = "graph",
) -> str:
    out_fmt = str(stage.get("output_format", "yaml")).strip().lower()
    if out_fmt == "python":
        return (
            "以下の思考メモはすでに完了しています。これ以上長く思考せず、"
            "最終的な Python ソースコードだけを ```python コードブロック 1 つで直ちに出力してください。\n\n"
            f"## 思考メモ\n{thinking}"
        )

    hint = _DIAGRAM_HINTS.get(
        diagram_type,
        "図のブロックは ```mermaid とし、1行目を `graph TD` として記述してください。",
    )
    return (
        "以下の思考メモはすでに完了しています。これ以上長く思考せず、"
        "下記のテンプレート構造と図の出力方針に厳密に従って、最終回答だけを日本語で直ちに出力してください。\n\n"
        f"## 図の出力方針（最優先）\n{hint}\n\n"
        f"## 出力YAMLテンプレート（キー名と配列構造を厳守すること）\n```yaml\n{stage['template'].strip()}\n```\n\n"
        f"## 思考メモ\n{thinking}"
    )