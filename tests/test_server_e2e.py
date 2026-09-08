"""End-to-end: build a tiny db from fixtures, run MCPServer in-process, call tools via the MCP client."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ae_knowledge_mcp.ingest.chunker import chunk_document
from ae_knowledge_mcp.ingest.glossary import merge_glossary
from ae_knowledge_mcp.model import Document, GlossaryTerm
from ae_knowledge_mcp.render.lark_blocks import render_page
from ae_knowledge_mcp.server import make_server
from ae_knowledge_mcp.store import Store

FIXTURES = Path(__file__).parent / "fixtures" / "lark"


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "k.db"
    st = Store(path, readonly=False)
    st.upsert_source("docs-v2", "test", 1.0, {"versions": ["6.1"]}, "2026-01-01T00:00:00Z")
    for name in ("event_analytics", "data_format", "android_sdk_installation"):
        body = render_page(json.loads((FIXTURES / f"{name}.json").read_text()))
        d = Document(doc_id=f"docs-v2:en-US:{name}", source="docs-v2", lang="en-US", version="6.1", title=name.replace("_", " ").title(),
                     body_md=body, breadcrumb=["Docs", "Chapter"], url=f"https://docs-v2.thinkingdata.io/?code={name}&lan=en-US&version=6.1",
                     code=name, tags=["docs"] + (["android"] if "android" in name else []))
        st.write_document(d, chunk_document(d))
    st.write_glossary(merge_glossary([GlossaryTerm(term_id="sp", term_zh="公共事件属性", term_en="Super Property", aliases=["超级属性"],
                                                   ruling="Never 超级属性")], None))
    st.set_meta("build_time", "2026-01-01T00:00:00Z")
    st.rebuild_fts()
    st.finalize()
    st.close()
    return path


@pytest.mark.asyncio
async def test_tools_end_to_end(db: Path):
    from mcp.client import Client

    server = make_server(db)
    async with Client(server) as client:
        tools = {t.name for t in (await client.list_tools()).tools}
        assert {"search_knowledge", "read_document", "list_topics", "lookup_term", "sdk_guide", "knowledge_stats"} <= tools

        res = await client.call_tool("search_knowledge", {"query": "super properties android"})
        data = res.structured_content
        assert data["hits"] and data["hits"][0]["doc_id"] == "docs-v2:en-US:android_sdk_installation"
        assert data["hits"][0]["url"].startswith("https://docs-v2")

        res = await client.call_tool("read_document", {"doc_id": "android_sdk_installation", "section": "Super Properties"})
        text = res.content[0].text
        assert text.startswith("**Android Sdk Installation**") and "url: https://docs-v2" in text
        assert "setSuperProperties" in text and "1.1 Automatic Integration" not in text

        res = await client.call_tool("lookup_term", {"term": "超级属性"})
        m = res.structured_content["matches"]
        assert m and m[0]["term_zh"] == "公共事件属性" and m[0]["ruling"].startswith("Never")

        res = await client.call_tool("sdk_guide", {"platform": "android", "topic": "gradle"})
        assert res.structured_content["hits"][0]["doc_id"].endswith("android_sdk_installation")

        res = await client.call_tool("list_topics", {"source": "docs-v2", "lang": "en-US"})
        assert len(res.structured_content["entries"]) == 3

        res = await client.call_tool("knowledge_stats", {})
        assert res.structured_content["documents"] == 3

        res = await client.read_resource("knowledge://docs/docs-v2:en-US:event_analytics")
        assert "is a powerful and flexible model" in res.contents[0].text

        res = await client.call_tool("read_document", {"doc_id": "does-not-exist"})
        assert res.is_error
