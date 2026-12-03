from __future__ import annotations

import argparse
from pathlib import Path

from doc_gen.loader import load_spec_bundle
from doc_gen.renderers import render_all_docs


def main() -> None:
    parser = argparse.ArgumentParser(description="C1〜C4 YAML 仕様書から章別 Markdown ドキュメントを生成します。")
    parser.add_argument("--req", type=Path, default=Path("input/req.yaml"), help="要件定義 YAML のパス")
    parser.add_argument("--specs", type=Path, default=Path("output/specs"), help="仕様書ルートディレクトリ")
    parser.add_argument("--out", type=Path, default=Path("output/docs"), help="Markdown 出力先ディレクトリ")
    args = parser.parse_args()

    bundle = load_spec_bundle(req_path=args.req, specs_dir=args.specs)
    docs = render_all_docs(bundle)

    args.out.mkdir(parents=True, exist_ok=True)
    for rel_path, content in docs.items():
        target = args.out / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="\n")
        print(f"[doc_gen] generated: {target.as_posix()}")


if __name__ == "__main__":
    main()