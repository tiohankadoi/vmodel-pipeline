from __future__ import annotations

from doc_gen.loader import SpecBundle
from doc_gen.renderers.container import render_container
from doc_gen.renderers.data_api import render_data_and_api
from doc_gen.renderers.overview import render_architecture, render_index, render_requirements
from doc_gen.renderers.test_trace import render_test_and_traceability


def render_all_docs(bundle: SpecBundle) -> dict[str, str]:
    """SpecBundle から出力ファイル群（相対パス -> Markdown 本文）を生成する純粋関数。"""
    container_slugs = sorted(
        set(bundle.c3_backends.keys())
        | set(bundle.c4_file_maps.keys())
        | set(bundle.c4_modules.keys())
    )
    docs: dict[str, str] = {
        "INDEX.md": render_index(bundle, container_slugs),
        "01_requirements.md": render_requirements(bundle),
        "02_architecture.md": render_architecture(bundle),
        "03_data_and_api.md": render_data_and_api(bundle),
        "05_test_and_traceability.md": render_test_and_traceability(bundle),
    }
    for slug in container_slugs:
        docs[f"04_containers/{slug}.md"] = render_container(bundle, slug)
    return docs