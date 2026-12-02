import json
from pathlib import Path

from ae_knowledge_mcp.config import Defaults, SourceConfig
from ae_knowledge_mcp.sources.thinkingai_docs import (
    ThinkingAIDocsSource,
    _parse_json_chunk,
    _walk_sidebar,
)

LM_OLD = "Mon, 05 Oct 2026 06:07:21 GMT"
LM_NEW = "Thu, 15 Oct 2026 10:40:04 GMT"


def test_parse_json_chunk_handles_js_escapes():
    payload = {"label": "AE CLI · 설치", "q": 'say "hi"', "apos": "it's", "path": "a\\b"}
    lit = json.dumps(payload, ensure_ascii=True).replace("\\u00b7", "\\xb7").replace("\\", "\\\\")
    lit = lit.replace("\\\\xb7", "\\xb7").replace("'", "\\'")
    js = f"\"use strict\";(self.x=self.x||[]).push([[\"1\"],{{69182(e){{e.exports=JSON.parse('{lit}')}}}}]);"
    assert _parse_json_chunk(js) == payload


def test_walk_sidebar_builds_crumbs_parents_and_order():
    items = [{"type": "category", "label": "数据接入", "href": "/zh/integration/installation_menu", "items": [
        {"type": "category", "label": "Android", "href": "/zh/integration/android_sdk_installation", "items": [
            {"type": "link", "label": "进阶指南", "href": "/zh/integration/android_sdk_advanced"}]}]}]
    out: dict = {}
    _walk_sidebar(items, "integration", "zh", [], None, out, 0)
    assert out["integration/installation_menu"] == {"crumb": [], "parent": None, "order": 0}
    assert out["integration/android_sdk_installation"]["parent"] == "integration/installation_menu"
    adv = out["integration/android_sdk_advanced"]
    assert adv["crumb"] == ["数据接入", "Android"] and adv["parent"] == "integration/android_sdk_installation"


def _write(root: Path, sl: str, page: str, body: str, lm: str) -> None:
    f = root / sl / f"{page}.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(f'---\ntitle: "{page.split("/")[1]}"\nurl: https://x/{sl}/{page}\nlang: {sl}\n---\n\n{body}\n')
    (root / sl / f"{page}.meta.json").write_text(json.dumps({"etag": "e", "last_modified": lm}))


def test_documents_translation_status(tmp_path):
    src = ThinkingAIDocsSource("thinkingai-docs", SourceConfig(langs=["zh", "en"]), Defaults(cache_dir=tmp_path), offline=True)
    root = tmp_path / "thinkingai-docs"
    pages = ["manual/fresh", "manual/stale", "manual/copy"]
    for sl in ("zh", "en"):
        (root / sl).mkdir(parents=True, exist_ok=True)
        (root / sl / "pages.json").write_text(json.dumps(pages))
        (root / sl / "sidebar.json").write_text(json.dumps({"manual/fresh": {"crumb": ["分析"], "parent": None, "order": 0}}))
    _write(root, "zh", "manual/fresh", "# 新鲜\n\n内容", LM_OLD)
    _write(root, "en", "manual/fresh", "# Fresh\n\ncontent", LM_OLD)
    _write(root, "zh", "manual/stale", "# 过期\n\n新内容", LM_NEW)
    _write(root, "en", "manual/stale", "# Stale\n\nold content", LM_OLD)
    _write(root, "zh", "manual/copy", "# 隐私\n\n中文原文", LM_OLD)
    _write(root, "en", "manual/copy", "# 隐私\n\n中文原文", LM_OLD)  # untranslated placeholder
    (root / "provenance.json").write_text(json.dumps({"version": "6.1"}))
    docs = {d.doc_id: d for d in src.documents()}

    assert "thinkingai-docs:en-US:copy" not in docs  # placeholder skipped; zh page stands in
    zh_copy = docs["thinkingai-docs:zh-CN:copy"]
    assert zh_copy.meta["translation_status"] == {"en-US": "missing"}
    assert docs["thinkingai-docs:zh-CN:stale"].meta["translation_status"] == {"en-US": "stale by 10 days"}
    en_stale = docs["thinkingai-docs:en-US:stale"].meta
    assert en_stale["stale_by_days"] == 10 and en_stale["authoritative_doc_id"] == "thinkingai-docs:zh-CN:stale"
    fresh = docs["thinkingai-docs:en-US:fresh"]
    assert fresh.meta["translation"] == "current" and fresh.version == "6.1"
    assert docs["thinkingai-docs:zh-CN:fresh"].title == "分析 - fresh"  # generic title qualified by sidebar parent
