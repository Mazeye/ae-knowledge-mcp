from pathlib import Path

import pytest

from ae_knowledge_mcp.ingest.chunker import chunk_document
from ae_knowledge_mcp.ingest.glossary import merge_glossary, synonym_map_from_rows
from ae_knowledge_mcp.model import Document, GlossaryTerm
from ae_knowledge_mcp.search.ranking import search
from ae_knowledge_mcp.store import Store

DOCS = [
    ("docs-v2", "zh-CN", "event_analytics", "事件分析", "事件分析模型可以筛选事件数据，快速配置分析指标，支持公式计算付费率。" * 3, "event_analytics"),
    ("docs-v2", "en-US", "event_analytics", "Events", "Event Analysis lets you filter events and configure analysis metrics quickly." * 3, "event_analytics"),
    ("docs-v2", "zh-CN", "retention", "留存分析", "留存分析用于衡量用户在初始行为后回访的比例。" * 3, "retention"),
    ("docs-v2", "en-US", "retention", "Retention Analysis", "Retention analysis measures returning users after an initial event." * 3, "retention"),
    ("docs-v2", "ja-JP", "retention", "リテンション分析", "リテンション分析は初回行動後の再訪率を測定します。" * 3, "retention"),
    ("docs-v2", "en-US", "android_sdk", "Android", "## Super Properties\nCall setSuperProperties to attach properties to every event.\n" * 3, "android_sdk_installation"),
    ("ae-cli", "zh-CN", "faq/android", "Android SDK FAQ", "setSuperProperties 设置公共事件属性，注意不要叫超级属性。" * 3, None),
    ("tp-mcp", "ko-KR", "x", "이벤트 분석", "이벤트 분석 지표 설정" * 5, None),
]


@pytest.fixture
def store(tmp_path: Path):
    st = Store(tmp_path / "k.db", readonly=False)
    for src, prio in (("docs-v2", 1.0), ("ae-cli", 0.9), ("tp-mcp", 0.7)):
        st.upsert_source(src, "test", prio, {}, None)
    for src, lang, key, title, body, code in DOCS:
        d = Document(doc_id=f"{src}:{lang}:{key}", source=src, lang=lang, title=title, body_md=body, code=code, breadcrumb=["root"])
        st.write_document(d, chunk_document(d))
    terms = merge_glossary([
        GlossaryTerm(term_id="a", term_zh="公共事件属性", term_en="Super Property", aliases=["超级属性", "setSuperProperties"],
                     ruling='Never translate "Super Property" as "超级属性"'),
        GlossaryTerm(term_id="b", term_zh="留存", term_en="retention", term_ja="リテンション", aliases=["留存分析", "Retention Analysis"]),
        GlossaryTerm(term_id="c", term_zh="事件分析", term_en="Event Analysis", term_ko="이벤트 분석"),
    ], None)
    st.write_glossary(terms)
    st.rebuild_fts()
    st.commit()
    st.close()
    ro = Store(tmp_path / "k.db", readonly=True)
    yield ro
    ro.close()


def test_title_hit_and_lang_preference(store):
    syn = synonym_map_from_rows(store.all_glossary())
    res = search(store, "事件分析", syn=syn, limit=5)
    assert res.hits[0]["doc_id"] == "docs-v2:zh-CN:event_analytics"
    langs = [h["lang"] for h in res.hits]
    assert "en-US" in langs and "ko-KR" in langs  # cross-language via glossary expansion
    assert res.hits[0]["other_langs"] == [{"lang": "en-US", "doc_id": "docs-v2:en-US:event_analytics"}]


def test_two_char_query_via_expansion(store):
    syn = synonym_map_from_rows(store.all_glossary())
    res = search(store, "留存", syn=syn, limit=5)
    ids = {h["doc_id"] for h in res.hits}
    assert "docs-v2:zh-CN:retention" in ids and "docs-v2:en-US:retention" in ids


def test_two_char_query_like_fallback(store):
    res = search(store, "付费", syn=None, limit=5)
    assert res.match_mode.endswith("like")
    assert res.hits[0]["doc_id"] == "docs-v2:zh-CN:event_analytics"


def test_dedupe_per_doc_and_filters(store):
    syn = synonym_map_from_rows(store.all_glossary())
    res = search(store, "setSuperProperties", syn=syn, limit=5)
    assert len({h["doc_id"] for h in res.hits}) == len(res.hits) == 2
    res = search(store, "setSuperProperties", syn=syn, source="ae-cli", limit=5)
    assert [h["source"] for h in res.hits] == ["ae-cli"]
    res = search(store, "retention", syn=syn, lang="ja-JP", limit=5)
    assert [h["lang"] for h in res.hits] == ["ja-JP"]


def test_glossary_lookup(store):
    rows = store.glossary_search('"Super Property"')
    assert rows and rows[0]["term_zh"] == "公共事件属性"
    assert "超级属性" in rows[0]["aliases"]
    assert store.glossary_like("超级属性")[0]["ruling"].startswith("Never")


def test_get_document_by_code(store):
    d = store.get_document("event_analytics")
    assert d and d["lang"] == "zh-CN"
    assert store.get_document("nope") is None
