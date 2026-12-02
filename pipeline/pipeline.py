import yaml
from pathlib import Path
from io_store import (
    load_inputs_json,
    log,
    log_llm_meta,
    save_outputs,
    unit_is_passed,
    write_status,
)
from llm import ChatResult, chat
from prompt import build_finalize_prompt, build_generate_prompt, build_review_prompt
from stage_resolver import (
    apply_item_vars,
    build_dependency_inputs,
    build_policy_inputs,
    load_options,
    load_stage,
    resolve_diagram_type,
    resolve_dist_dir,
    resolve_for_each,
    resolve_output_paths,
    should_run,
)
from static_analyzer import run_analyzers
from validator import parse_review, validate_code, validate_spec
from stub_generator import generate_project_stubs
from context_slicer import build_context_slices, compact_dependency_inputs
from impl_verifier import run_final_verification


def _finalize_from_thinking(
    trace_path: Path, label: str, system: str, followup: str
) -> ChatResult:
    log(trace_path, f"  [{label}] contentが空のため、思考内容から最終出力のみ清書します")
    res = chat(followup, system=system)
    log_llm_meta(trace_path, f"{label}:清書", res)
    return res


def _run_unit(
    root: Path,
    stage: dict,
    stage_label: str,
    log_dir: Path,
    guide: str,
    roles: dict,
    max_retry: int,
    diagram_type: str = "graph",
    extra_inputs: list[dict] | None = None,
    target_item: dict | None = None,
    resume: bool = True,
) -> None:
    out_dir, artifact_path = resolve_output_paths(root, stage["outputs"])
    if resume and unit_is_passed(out_dir, artifact_path):
        print(f"[{stage_label}] 完了済み（PASS）のためスキップします")
        return

    gen_role = stage.get("generator_role", "architect")
    rev_role = stage.get("reviewer_role", "reviewer")
    log_dir.mkdir(parents=True, exist_ok=True)
    trace_path = log_dir / "trace.log"

    out_dir.mkdir(parents=True, exist_ok=True)
    status_path = out_dir / "status.yaml"
    draft_path = out_dir / "draft.md"

    base_input_defs = stage["inputs"]
    base_inputs_json = load_inputs_json(root, base_input_defs, extra_items=extra_inputs)
    retry_mode = (
        status_path.exists()
        and draft_path.exists()
        and not unit_is_passed(out_dir, artifact_path)
    )
    total_attempts = 1 + max_retry
    input_names = ", ".join(
        [e["path"] for e in (extra_inputs or [])] + [e["path"] for e in base_input_defs]
    )

    log(trace_path, f"=== Stage: {stage_label} (gen={gen_role}, rev={rev_role}, diagram={diagram_type}) ===")
    log(trace_path, f"入力一覧: {input_names}")
    for attempt in range(1, total_attempts + 1):
        gen_input_defs = list(base_input_defs)
        if retry_mode and status_path.exists() and draft_path.exists():
            gen_input_defs.extend(
                [
                    {
                        "path": status_path.relative_to(root).as_posix(),
                        "purpose": "最新の判定結果（FAIL理由と修正すべき指摘事項）",
                    },
                    {
                        "path": draft_path.relative_to(root).as_posix(),
                        "purpose": "前回の生成ドラフト（指摘箇所を修正する対象）",
                    },
                ]
            )
        gen_inputs_json = load_inputs_json(root, gen_input_defs, extra_items=extra_inputs)
        (log_dir / f"try{attempt}_inputs.json").write_text(gen_inputs_json, encoding="utf-8")

        log(trace_path, f"[{attempt}/{total_attempts}] 生成開始 (role={gen_role}, retry={retry_mode})")
        sys_p, usr_p = build_generate_prompt(
            roles[gen_role]["system"], guide, stage, gen_inputs_json,
            is_retry=retry_mode, diagram_type=diagram_type,
        )
        gen_res = chat(usr_p, system=sys_p)
        log_llm_meta(trace_path, "生成応答", gen_res)
        if gen_res.thinking:
            (log_dir / f"try{attempt}_gen_thinking.txt").write_text(
                gen_res.thinking, encoding="utf-8"
            )
        if not gen_res.content.strip() and gen_res.thinking:
            followup = build_finalize_prompt(stage, gen_res.thinking, diagram_type=diagram_type)
            gen_res = _finalize_from_thinking(trace_path, "生成応答", sys_p, followup)

        artifact = gen_res.content
        draft_path.write_text(artifact, encoding="utf-8")
        (log_dir / f"try{attempt}_gen.md").write_text(artifact, encoding="utf-8")

        out_fmt = str(stage.get("output_format", "yaml")).strip().lower()
        if out_fmt == "python":
            errors = validate_code(artifact)
        else:
            errors = validate_spec(artifact, stage.get("template", ""), diagram_type=diagram_type)
        if not errors:
            errors.extend(run_analyzers(root, stage, artifact, target_item=target_item))
        if errors:
            write_status(
                status_path, stage_label, "FAIL", "validation", attempt,
                "機械検証または静的分析でエラーが検出されました", errors,
            )
            log(trace_path, f"[{attempt}/{total_attempts}] 機械検証/静的分析NG ({len(errors)}件) -> status.yaml更新・差し戻し")
            for err in errors:
                log(trace_path, f"  - [検証] {err}")
            retry_mode = True
            continue
        log(trace_path, f"[{attempt}/{total_attempts}] 機械検証/静的分析OK")

        log(trace_path, f"[{attempt}/{total_attempts}] レビュー開始 (role={rev_role})")
        rev_extra = [
            e for e in (extra_inputs or [])
            if not str(e.get("path", "")).startswith("current://")
        ]
        rev_inputs_json = load_inputs_json(root, base_input_defs, extra_items=rev_extra)
        rev_sys, rev_usr = build_review_prompt(
            roles[rev_role]["system"], stage, rev_inputs_json, artifact,
            diagram_type=diagram_type,
        )
        rev_res = chat(rev_usr, system=rev_sys)
        log_llm_meta(trace_path, "レビュー応答", rev_res)
        if rev_res.thinking:
            (log_dir / f"try{attempt}_review_thinking.txt").write_text(
                rev_res.thinking, encoding="utf-8"
            )
        if not rev_res.content.strip() and rev_res.thinking:
            rev_followup = (
                "以下の思考メモはすでに完了しています。これ以上長く思考せず、"
                "status / reason / issues の YAML ブロックのみを日本語で直ちに出力してください。\n\n"
                f"## 思考メモ\n{rev_res.thinking}"
            )
            rev_res = _finalize_from_thinking(trace_path, "レビュー応答", rev_sys, rev_followup)

        review_raw = rev_res.content
        (log_dir / f"try{attempt}_review.yaml").write_text(review_raw, encoding="utf-8")

        if not review_raw.strip():
            write_status(
                status_path, stage_label, "FAIL", "llm_error", attempt,
                "レビュー応答が空でした（LLM応答異常）", [],
            )
            log(trace_path, f"[{attempt}/{total_attempts}] レビュー応答が空のまま終了（LLM応答異常）")
            retry_mode = False
            continue

        passed, reason, issues = parse_review(review_raw)
        if passed:
            saved = save_outputs(root, stage["outputs"], artifact, diagram_type=diagram_type)
            write_status(status_path, stage_label, "PASS", "review", attempt, reason, [])
            if draft_path.exists():
                draft_path.unlink()
            log(trace_path, f"[{attempt}/{total_attempts}] レビューPASS -> 保存: {', '.join(saved)}")
            return

        write_status(status_path, stage_label, "FAIL", "review", attempt, reason, issues)
        log(trace_path, f"[{attempt}/{total_attempts}] レビューNG ({len(issues)}件) -> status.yaml更新・差し戻し")
        for issue in issues:
            log(trace_path, f"  - [レビュー] {issue}")
        retry_mode = True

    log(trace_path, f"FAILED: 上限回数（{total_attempts}回）以内に完了しませんでした")
    raise RuntimeError(f"Stage '{stage_label}' が上限回数（{total_attempts}回）以内に完了しませんでした")


def run_stage(
    root: Path,
    stage_path: Path,
    guide: str,
    roles: dict,
    max_retry: int,
    resume: bool = True,
) -> None:
    stage = load_stage(stage_path)
    stage_id = stage["id"]
    options = load_options(root)

    can_run, reason = should_run(root, stage, options)
    if not can_run:
        print(f"[{stage_id}] スキップします ({reason})", flush=True)
        return

    if stage.get("executor") == "stub_generator":
        out_yaml = root / stage["outputs"]["yaml"]
        out_dir = out_yaml.parent
        if resume and unit_is_passed(out_dir, out_yaml):
            print(f"[{stage_id}] 完了済み（PASS）のためスキップします", flush=True)
            return

        log_dir = root / "output" / "logs" / stage_id
        log_dir.mkdir(parents=True, exist_ok=True)
        trace_path = log_dir / "trace.log"

        out_dir.mkdir(parents=True, exist_ok=True)
        dist_dir = resolve_dist_dir(root, options)
        log(trace_path, f"=== Stage: {stage_id} (executor=stub_generator, dist={dist_dir.relative_to(root).as_posix()}) ===")

        manifest, errors = generate_project_stubs(
            root, dist_dir, log_fn=lambda msg: log(trace_path, msg)
        )
        manifest_yaml = yaml.safe_dump(manifest, sort_keys=False, allow_unicode=True)
        out_yaml.write_text(manifest_yaml, encoding="utf-8")
        (log_dir / "manifest.yaml").write_text(manifest_yaml, encoding="utf-8")

        status_path = out_dir / "status.yaml"
        if errors:
            write_status(
                status_path, stage_id, "FAIL", "stub_generation", 1,
                "スタブ生成または構文・import 検証でエラーが発生しました", errors,
            )
            log(trace_path, f"FAILED: スタブ検証 NG ({len(errors)}件)")
            for err in errors:
                log(trace_path, f"  - [ERROR] {err}")
            raise RuntimeError(f"Stage '{stage_id}' がスタブ検証で失敗しました")

        write_status(
            status_path, stage_id, "PASS", "stub_generation", 1,
            f"スタブ生成および構文・import 疎通検証に成功しました ({dist_dir.relative_to(root).as_posix()})", [],
        )
        log(trace_path, f"PASS -> {dist_dir.relative_to(root).as_posix()} にプロジェクト骨格とスタブを生成しました")
        return

    if stage.get("executor") == "final_verifier":
        out_yaml = root / stage["outputs"]["yaml"]
        out_dir = out_yaml.parent
        if resume and unit_is_passed(out_dir, out_yaml):
            print(f"[{stage_id}] 完了済み（PASS）のためスキップします", flush=True)
            return

        log_dir = root / "output" / "logs" / stage_id
        log_dir.mkdir(parents=True, exist_ok=True)
        trace_path = log_dir / "trace.log"

        out_dir.mkdir(parents=True, exist_ok=True)
        log(trace_path, f"=== Stage: {stage_id} (executor=final_verifier) ===")

        report, errors = run_final_verification(
            root, log_fn=lambda msg: log(trace_path, msg)
        )
        report_yaml = yaml.safe_dump(report, sort_keys=False, allow_unicode=True)
        out_yaml.write_text(report_yaml, encoding="utf-8")
        (log_dir / "report.yaml").write_text(report_yaml, encoding="utf-8")

        status_path = out_dir / "status.yaml"
        if errors:
            write_status(
                status_path, stage_id, "FAIL", "final_verification", 1,
                "最終統合検証（構文・Linter・pytest）でエラーが発生しました", errors,
            )
            log(trace_path, f"FAILED: 最終統合検証 NG ({len(errors)}件)")
            for err in errors:
                log(trace_path, f"  - [ERROR] {err}")
            raise RuntimeError(f"Stage '{stage_id}' が最終統合検証で失敗しました")

        write_status(
            status_path, stage_id, "PASS", "final_verification", 1,
            "全ファイルの構文・Linter・単体テスト・結合テストがすべて PASS しました", [],
        )
        log(trace_path, "PASS -> 最終統合検証に成功しました")
        return

    diagram_type = resolve_diagram_type(stage, options)
    policy_inputs = build_policy_inputs(stage, options)
    dist_rel = resolve_dist_dir(root, options).relative_to(root).as_posix()

    for_each = stage.get("for_each")
    if not for_each:
        single_stage = dict(stage)
        single_stage["instruction"] = apply_item_vars(
            stage["instruction"], dist_dir=dist_rel
        )
        single_stage["template"] = apply_item_vars(
            stage.get("template", ""), dist_dir=dist_rel
        )
        single_stage["inputs"] = [
            {
                **entry,
                "path": apply_item_vars(entry["path"], dist_dir=dist_rel),
            }
            for entry in stage["inputs"]
        ]
        single_stage["outputs"] = {
            k: apply_item_vars(v, dist_dir=dist_rel)
            for k, v in stage["outputs"].items()
        }
        single_extra = list(policy_inputs) + build_context_slices(root, single_stage, {})
        _run_unit(
            root, single_stage, stage_id, root / "output" / "logs" / stage_id,
            guide, roles, max_retry,
            diagram_type=diagram_type,
            extra_inputs=single_extra or None,
            resume=resume,
        )
        return

    targets = resolve_for_each(root, for_each)
    if not targets:
        print(f"[{stage_id}] for_each の対象が0件のためスキップします")
        return

    for item_id, item_slug, item in targets:
        c_slug = str(item.get("container_slug", "")).strip()
        comp_ref = str(item.get("component_ref", "")).strip()
        f_path = str(item.get("file_path", "")).strip()
        sub_stage = dict(stage)
        sub_stage["instruction"] = apply_item_vars(
            stage["instruction"], item_id, item_slug, c_slug, comp_ref,
            dist_dir=dist_rel, file_path=f_path,
        )
        sub_stage["template"] = apply_item_vars(
            stage.get("template", ""), item_id, item_slug, c_slug, comp_ref,
            dist_dir=dist_rel, file_path=f_path,
        )
        sub_stage["inputs"] = [
            {
                **entry,
                "path": apply_item_vars(
                    entry["path"], item_id, item_slug, c_slug, comp_ref,
                    dist_dir=dist_rel, file_path=f_path,
                ),
            }
            for entry in stage["inputs"]
        ]
        sub_stage["outputs"] = {
            k: apply_item_vars(
                v, item_id, item_slug, c_slug, comp_ref,
                dist_dir=dist_rel, file_path=f_path,
            )
            for k, v in stage["outputs"].items()
        }
        dep_inputs = build_dependency_inputs(root, sub_stage, item)
        if stage.get("compact_dependencies"):
            dep_inputs = compact_dependency_inputs(dep_inputs)
        slice_inputs = build_context_slices(root, sub_stage, item)
        extra = list(policy_inputs) + slice_inputs + dep_inputs + [
            {
                "path": f"target://{item_slug}",
                "purpose": "今回設計を行う対象定義（責務・ファイルパス・依存先はこれに従うこと）",
                "content": item,
            }
        ]
        parts = [p for p in (c_slug, comp_ref, item_slug) if p]
        label = f"{stage_id}/{'/'.join(parts)}"
        log_dir = root / "output" / "logs" / stage_id
        for p in parts:
            log_dir = log_dir / p
        _run_unit(
            root, sub_stage, label, log_dir,
            guide, roles, max_retry,
            diagram_type=diagram_type,
            extra_inputs=extra,
            target_item=item,
            resume=resume,
        )