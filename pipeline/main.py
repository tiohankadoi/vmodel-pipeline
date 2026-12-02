import argparse
import os
import shutil
from pathlib import Path
import yaml
from pipeline import run_stage
from stage_resolver import clear_stage_outputs, inspect_stage_state, load_options, resolve_dist_dir
from stub_generator import restore_app_stubs

ROOT = Path(__file__).resolve().parent.parent


def _find_stage_index(stage_paths: list[Path], stage_id: str) -> int:
    for idx, sp in enumerate(stage_paths):
        if sp.stem == stage_id:
            return idx
    raise RuntimeError(f"ステージ '{stage_id}' が config/stages に見つかりません")


def _prepare_mode(stage_paths: list[Path], mode: str) -> int:
    if mode == "restart":
        specs_dir = ROOT / "output" / "specs"
        if specs_dir.exists():
            shutil.rmtree(specs_dir)
        dist_dir = resolve_dist_dir(ROOT, load_options(ROOT))
        if dist_dir.exists():
            shutil.rmtree(dist_dir)
        print("[Mode] restart: output/specs と dist を初期化して C1 から再実行します", flush=True)
        return 0

    if mode == "from_stub":
        start_idx = _find_stage_index(stage_paths, "04_c4_3_generate_stubs")
        dist_dir = resolve_dist_dir(ROOT, load_options(ROOT))
        if dist_dir.exists():
            shutil.rmtree(dist_dir)
        stubs_dir = ROOT / "output" / "specs" / "04_c4" / "stubs"
        if stubs_dir.exists():
            shutil.rmtree(stubs_dir)
        for sp in stage_paths[start_idx:]:
            clear_stage_outputs(ROOT, sp)
        print(
            "[Mode] from_stub: C1〜C4-2 の仕様書を固定し、スタブ生成 (04_c4_3) から再実行します",
            flush=True,
        )
        return start_idx

    if mode == "from_impl":
        start_idx = _find_stage_index(stage_paths, "06_impl_code")
        dist_dir = resolve_dist_dir(ROOT, load_options(ROOT))
        restored = restore_app_stubs(ROOT, dist_dir)
        for sp in stage_paths[start_idx:]:
            clear_stage_outputs(ROOT, sp)
        print(
            f"[Mode] from_impl: 仕様書・テストを固定し、app/*.py ({len(restored)} 件) をスタブへ復元して 06_impl_code から再実行します",
            flush=True,
        )
        return start_idx

    if mode == "back":
        passed_indices: list[int] = []
        first_pending_idx: int | None = None
        for idx, sp in enumerate(stage_paths):
            st = inspect_stage_state(ROOT, sp)
            if st == "PASS":
                passed_indices.append(idx)
            elif st == "PENDING":
                first_pending_idx = idx
                break

        if not passed_indices:
            print("[Mode] back: さかのぼれる完了済みステージがないため、先頭から実行します", flush=True)
            return 0

        rollback_idx = passed_indices[-1]
        print(
            f"[Mode] back: 1つ前のステージ '{stage_paths[rollback_idx].stem}' からやり直します"
            + (f"（停止箇所: {stage_paths[first_pending_idx].stem}）" if first_pending_idx is not None else ""),
            flush=True,
        )
        for sp in stage_paths[rollback_idx:]:
            clear_stage_outputs(ROOT, sp)
        return 0

    print("[Mode] resume: PASS 済みステージをスキップし、停止箇所から再開します", flush=True)
    return 0


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--mode",
        choices=["resume", "back", "restart", "from_stub", "from_impl"],
        default="resume",
    )
    args = parser.parse_args()

    guide = (ROOT / "config" / "guide.md").read_text(encoding="utf-8")
    roles = yaml.safe_load((ROOT / "config" / "roles.yaml").read_text(encoding="utf-8"))
    max_retry = int(os.getenv("MAX_RETRY", "3"))
    stage_paths = sorted((ROOT / "config" / "stages").glob("*.yaml"))

    start_idx = _prepare_mode(stage_paths, args.mode)

    total = len(stage_paths)
    for idx, stage_path in enumerate(stage_paths, start=1):
        if idx - 1 < start_idx:
            print(f"\n>>> [{idx}/{total}] {stage_path.stem} (固定仕様のためスキップ)", flush=True)
            continue
        print(f"\n>>> [{idx}/{total}] {stage_path.stem}", flush=True)
        run_stage(ROOT, stage_path, guide, roles, max_retry, resume=True)

    print("\n全ステージが正常に完了しました。", flush=True)


if __name__ == "__main__":
    main()