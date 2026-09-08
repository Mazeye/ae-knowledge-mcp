"""zh-CN is the source of truth; other languages are translated mirrors."""

from pathlib import Path

import pytest

from ae_knowledge_mcp.config import Defaults, SourceConfig
from ae_knowledge_mcp.ingest.chunker import chunk_document
from ae_knowledge_mcp.search.ranking import search
from ae_knowledge_mcp.sources.docs_v2 import DocsV2Source
from ae_knowledge_mcp.store import Store

DAY = 86_400_000


def _entry(code, tok, name, ts):
    return {"code": code, "wikiToken": tok, "parentWikiToken": None, "name": name, "updateTime": ts, "type": "docx"}


def _make_source(tmp_path: Path) -> DocsV2Source:
    src = DocsV2Source("docs-v2", SourceConfig(langs=["zh-CN", "en-US", "ja-JP"], versions=["6.1"]),
                       Defaults(cache_dir=tmp_path / "raw"), offline=True)
    blocks = lambda text: [{"block_id": "p", "block_type": 1, "children": ["t"]},
                           {"block_id": "t", "block_type": 2, "parent_id": "p", "text": {"elements": [{"text_run": {"content": text}}]}}]
    import json
    cats = {
        "zh-CN": [_entry("retention", "z1", "留存分析", 100 * DAY), _entry("funnel", "z2", "漏斗分析", 100 * DAY)],
        "en-US": [_entry("retention", "e1", "Retention", 100 * DAY), _entry("funnel", "e2", "Funnel", 60 * DAY)],
        "ja-JP": [_entry("funnel", "j2", "ファネル分析", 100 * DAY)],  # retention not translated
    }
    texts = {"z1": "留存分析 retention リテンション", "z2": "漏斗分析 funnel ファネル", "e1": "Retention analysis text retention",
             "e2": "Funnel analysis text funnel", "j2": "ファネル分析 funnel"}
    for lan, cat in cats.items():
        d = tmp_path / "raw" / "docs-v2" / "6.1" / lan
        d.mkdir(parents=True)
        (d / "catalog.json").write_text(json.dumps(cat, ensure_ascii=False))
        for e in cat:
            (d / f"{e['wikiToken']}.json").write_text(json.dumps(blocks(texts[e["wikiToken"]]), ensure_ascii=False))
    (tmp_path / "raw" / "docs-v2" / "branch.json").write_text(json.dumps([{"name": "6.1", "latest": True}]))
    return src


def test_translation_status_meta(tmp_path):
    docs = {d.doc_id: d for d in _make_source(tmp_path).documents()}
    zh_ret = docs["docs-v2:zh-CN:retention"].meta
    assert zh_ret["authoritative"] is True
    assert zh_ret["translation_status"] == {"en-US": "current", "ja-JP": "missing"}
    zh_fun = docs["docs-v2:zh-CN:funnel"].meta["translation_status"]
    assert zh_fun == {"en-US": "stale by 40 days", "ja-JP": "current"}
    en_fun = docs["docs-v2:en-US:funnel"].meta
    assert en_fun["authoritative"] is False and en_fun["stale_by_days"] == 40
    assert en_fun["authoritative_doc_id"] == "docs-v2:zh-CN:funnel"


@pytest.fixture
def store(tmp_path):
    st = Store(tmp_path / "k.db", readonly=False)
    st.upsert_source("docs-v2", "test", 1.0, {}, None)
    for d in _make_source(tmp_path).documents():
        st.write_document(d, chunk_document(d))
    st.rebuild_fts()
    st.finalize()
    st.close()
    ro = Store(tmp_path / "k.db", readonly=True)
    yield ro
    ro.close()


def test_missing_translation_falls_back_to_zh(store):
    res = search(store, "retention", syn=None, lang="ja-JP", limit=5)
    assert res.hits, "zh-CN page must be served when the ja-JP edition does not exist"
    h = res.hits[0]
    assert h["doc_id"] == "docs-v2:zh-CN:retention" and h["authoritative"] is True
    assert h["served_lang"] == "zh-CN" and h["requested_lang"] == "ja-JP" and h["reason"] == "not translated"


def test_stale_translation_brings_authoritative_zh(store):
    res = search(store, "funnel", syn=None, lang="en-US", limit=5)
    ids = [h["doc_id"] for h in res.hits]
    assert ids[0] == "docs-v2:en-US:funnel" and ids[1] == "docs-v2:zh-CN:funnel"
    en, zh = res.hits[0], res.hits[1]
    assert en["translation"] == "stale by 40 days" and en["authoritative_doc_id"] == "docs-v2:zh-CN:funnel"
    assert zh["authoritative"] is True and "stale" in zh["reason"]


def test_current_translation_has_no_zh_penalty_exemption(store):
    # en retention is current -> zh page is not served as fallback (it may still appear, penalised)
    res = search(store, "retention", syn=None, lang="en-US", limit=5)
    assert res.hits[0]["doc_id"] == "docs-v2:en-US:retention"
    assert "served_lang" not in res.hits[0]


def test_translation_coverage(store):
    cov = store.translation_coverage()
    assert cov["ja-JP"] == {"current": 1, "stale": 0, "missing": 1, "zh_pages": 2}
    assert cov["en-US"] == {"current": 1, "stale": 1, "missing": 0, "zh_pages": 2}
