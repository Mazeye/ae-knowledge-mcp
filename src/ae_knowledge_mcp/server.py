"""MCP server: read-only knowledge tools over the baked SQLite index."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, TypedDict

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from starlette.requests import Request
from starlette.responses import JSONResponse

from . import __version__
from .config import SDK_PLATFORMS
from .ingest.glossary import synonym_map_from_rows
from .search.query import SynonymMap
from .search.ranking import search as run_search
from .store import Store

log = logging.getLogger(__name__)

Lang = Literal["zh-CN", "en-US", "ja-JP", "ko-KR"]
Platform = Literal[
    "android", "ios", "macos", "javascript", "unity", "unreal", "cocos", "miniprogram", "minigame", "harmony",
    "react-native", "flutter", "uni-app", "java", "python", "go", "node", "php", "csharp", "c", "cpp", "ruby", "lua",
    "logbus2", "restful", "datax", "filebeat",
]

INSTRUCTIONS = """\
ThinkingData knowledge base (read-only). Covers TE (ThinkingEngine, the analytics platform: event/retention/funnel
models, tracking-plan design, data rules, preset properties), AE (ThinkingAI Agentic Engine: agents, knowledge
bases, engage/dataops), every client/server SDK, LogBus2/DataX/RESTful ingestion, A/B experiment methodology,
industry tracking-plan templates and a 4-language glossary. Sources: official docs at docs.thinkingai.cn / docs.thinkingai.io (zh-CN/en-US/ja-JP/ko-KR),
ThinkingData GitHub knowledge, third-party MIT knowledge.

What this server can NOT do: query customer data, create or edit analytics assets, run experiments, or operate
the AE engine. For that, direct the user to ae-cli or the AE platform UI.

How to use:
1. search_knowledge(query) first. Use `lang` only when the user needs a specific language edition; otherwise the
   ranking already prefers the query's language. Check `match_mode`: "or"/"like" means fuzzy results - rephrase or
   use fewer, more specific terms (>= 3 characters each; product nouns and API names work best).
2. read_document(doc_id) for full text, or read_document(doc_id, section=...) for one heading.
3. lookup_term(term) for terminology; list_topics() to browse; sdk_guide(platform) for SDK questions.

Language rule (important): the product is developed in China. The zh-CN documentation is the ONLY source of
truth; en-US / ja-JP / ko-KR pages are translations produced afterwards and can lag or be missing. Hits carry
`authoritative`, `translation`, `stale_by_days`, `served_lang` / `requested_lang` / `reason`. When a hit is marked
stale or a zh-CN page is served because the requested language is "not translated", base your answer on the zh-CN
content, answer in the user's language, and add one short sentence that the requested-language edition is not yet
synchronised. A "current" translation may be quoted directly (freshness is estimated from publish times). Never treat a non-zh page as more recent than zh-CN.
Terminology follows the same direction: Chinese terms are the anchor, other languages are their translations.

Answer rules: reply in the user's language and translate quoted source text (many sources are Chinese or Korean).
Cite the `url` of each document you rely on. Prefer the official docs (source "thinkingai-docs", latest version) when sources conflict and say which
version you used. Follow glossary rulings on terminology (e.g. Super Property = 公共事件属性, never 超级属性).
Never invent API names, parameters or defaults that are not in the retrieved text.
"""


# ---------------------------------------------------------------------- types
class HitT(TypedDict, total=False):
    doc_id: str
    title: str
    section: str | None
    source: str
    lang: str
    version: str | None
    url: str | None
    score: float
    snippet: str
    other_langs: list[dict[str, str]]
    authoritative: bool          # True for zh-CN official-docs pages (the source of truth)
    served_lang: str             # set when a zh-CN page stands in for a missing/stale translation
    requested_lang: str | None
    reason: str
    translation: str             # on translated pages: "current" | "stale by N days"
    stale_by_days: int
    authoritative_doc_id: str    # on translated pages: the zh-CN page to trust when content differs


class SearchResultT(TypedDict):
    query: str
    match_mode: str
    expanded_terms: list[str]
    hits: list[HitT]
    hint: str

class TocEntryT(TypedDict, total=False):
    doc_id: str
    title: str
    lang: str
    source: str
    url: str | None
    children_count: int

class TocResultT(TypedDict):
    parent: str | None
    entries: list[TocEntryT]

class GlossaryMatchT(TypedDict, total=False):
    term_id: str
    term_zh: str | None
    term_en: str | None
    term_ja: str | None
    term_ko: str | None
    definition: dict[str, str]
    ruling: str | None
    aliases: list[str]
    related: list[str]
    sources: list[str]

class GlossaryResultT(TypedDict):
    term: str
    matches: list[GlossaryMatchT]


@dataclass
class AppState:
    store: Store
    syn: SynonymMap


def make_server(db_path: Path) -> MCPServer:
    @asynccontextmanager
    async def lifespan(_: MCPServer) -> AsyncIterator[AppState]:
        store = Store(db_path, readonly=True)
        syn = synonym_map_from_rows(store.all_glossary())
        log.info("opened %s (%d glossary surface forms)", db_path, len(syn))
        try:
            yield AppState(store=store, syn=syn)
        finally:
            store.close()

    mcp = MCPServer(
        "ae-knowledge", title="ThinkingData / AE Knowledge Base", version=__version__,
        instructions=INSTRUCTIONS, lifespan=lifespan,
    )

    def state(ctx: Context) -> AppState:
        return ctx.request_context.lifespan_context  # type: ignore[return-value]

    # ------------------------------------------------------------------ tools
    def _search(ctx: Context, query: str, lang: str | None, source: str | None, version: str | None,
                limit: int, code_prefixes: list[str] | None = None) -> SearchResultT:
        st = state(ctx)
        limit = max(1, min(int(limit), 25))
        res = run_search(st.store, query, syn=st.syn, lang=lang, source=source, version=version,
                         code_prefixes=code_prefixes, limit=limit)
        hint = ""
        if not res.hits:
            hint = "No hits. Try fewer / different terms, English API names, or lookup_term for terminology."
        elif res.match_mode != "and":
            hint = f"Fuzzy match ({res.match_mode}); verify relevance via read_document before relying on a hit."
        return SearchResultT(query=res.query, match_mode=res.match_mode, expanded_terms=res.expanded_terms,
                             hits=res.hits, hint=hint)  # type: ignore[typeddict-item]

    @mcp.tool()
    def search_knowledge(query: str, ctx: Context, lang: Lang | None = None,
                         source: Literal["thinkingai-docs", "docs-v2", "ae-cli", "scenario-skills", "apps-docs-ko", "tp-mcp"] | None = None,
                         version: str | None = None, limit: int = 8) -> SearchResultT:
        """Keyword search over ThinkingData TE/AE documentation, SDK FAQs, analytics methodology, tracking-plan
        templates and A/B testing guides. Returns ranked document hits with snippets; call read_document(doc_id) for
        the full text. `lang` filters to one language edition; `source` restricts to one knowledge source;
        `version` restricts product-manual pages to a product version (e.g. "6.1")."""
        return _search(ctx, query, lang, source, version, limit)

    @mcp.tool(structured_output=False)
    def read_document(doc_id: str, ctx: Context, section: str | None = None, max_chars: int = 30000) -> str:
        """Return one document as Markdown. `doc_id` comes from search_knowledge / list_topics (an official-docs page
        name such as "event_analytics" is also accepted). `section` returns only the part under the
        heading whose text contains it. Output starts with a citation header (title, breadcrumb, source, url)."""
        st = state(ctx)
        doc = st.store.get_document(doc_id)
        if doc is None:
            raise ToolError(f"Unknown doc_id {doc_id!r}. Call search_knowledge or list_topics to find valid ids.")
        body: str = doc["body_md"]
        header = _citation_header(doc)
        if section:
            body = _extract_section(body, section)
            if body is None:
                heads = [h["heading_path"] for h in st.store.chunk_headings(doc["doc_id"])]
                raise ToolError(f"No section matching {section!r}. Available: " + " | ".join(dict.fromkeys(heads)))
        max_chars = max(2000, min(int(max_chars), 200000))
        if len(body) > max_chars:
            rest = _headings_after(body, max_chars)
            body = body[:max_chars] + "\n\n…[truncated; remaining sections: " + " | ".join(rest[:30]) + "]"
        return header + "\n\n" + body

    @mcp.tool()
    def list_topics(ctx: Context, source: Literal["thinkingai-docs", "docs-v2", "ae-cli", "scenario-skills", "apps-docs-ko", "tp-mcp"] | None = None,
                    lang: Lang | None = None, parent: str | None = None) -> TocResultT:
        """Browse the table of contents. Without `parent`, returns top-level nodes (official-docs chapters per language,
        ae-cli skill folders, scenario-skill categories). Pass a doc_id as `parent` to list its children."""
        st = state(ctx)
        if parent is None and source is None and lang is None:
            lang = "zh-CN"  # keep the root listing small
        rows = st.store.list_children(source, lang, parent)
        entries = [TocEntryT(doc_id=r["doc_id"], title=r["title"], lang=r["lang"], source=r["source"], url=r["url"],
                             children_count=r["children_count"]) for r in rows]
        return TocResultT(parent=parent, entries=entries)

    @mcp.tool()
    def lookup_term(term: str, ctx: Context, limit: int = 5) -> GlossaryResultT:
        """Look up a ThinkingData term in the 4-language glossary (zh/en/ja/ko). Returns canonical terms,
        definitions, aliases, related terms and usage rulings (e.g. the correct Chinese for "Super Property")."""
        st = state(ctx)
        limit = max(1, min(int(limit), 20))
        q = term.strip()
        rows: list[dict[str, Any]] = []
        if len(q) >= 3:
            rows = st.store.glossary_search('"' + q.replace('"', '""') + '"', limit=limit)
        if len(rows) < limit:
            seen = {r["term_id"] for r in rows}
            rows += [r for r in st.store.glossary_like(q, limit=limit) if r["term_id"] not in seen]
        matches = [GlossaryMatchT(
            term_id=r["term_id"], term_zh=r.get("term_zh"), term_en=r.get("term_en"), term_ja=r.get("term_ja"),
            term_ko=r.get("term_ko"),
            definition={k[4:]: v for k, v in r.items() if k.startswith("def_") and v},
            ruling=r.get("ruling"), aliases=r.get("aliases") or [], related=r.get("related") or [],
            sources=r.get("sources") or [],
        ) for r in rows[:limit]]
        return GlossaryResultT(term=term, matches=matches)

    @mcp.tool()
    def sdk_guide(platform: Platform, ctx: Context, topic: str | None = None, lang: Lang | None = None,
                  limit: int = 8) -> SearchResultT:
        """SDK / ingestion-tool shortcut. Returns the docs and FAQs for one platform (install, init, track,
        user properties, super properties, autotrack, debug, preset properties, release notes). `topic` narrows the
        search, e.g. "super properties", "user_set", "debug mode", "memory"."""
        spec = SDK_PLATFORMS.get(platform)
        if spec is None:
            raise ToolError(f"Unknown platform {platform!r}. Choose one of: {', '.join(SDK_PLATFORMS)}")
        prefixes = [*spec["codes"], *spec["tags"]]
        query = f"{platform} {topic}" if topic else f"{platform} SDK"
        res = _search(ctx, query, lang, None, None, limit, code_prefixes=prefixes)
        if not res["hits"] and topic:
            res = _search(ctx, topic, lang, None, None, limit, code_prefixes=prefixes)
        if not res["hits"]:
            res = _search(ctx, query, lang, None, None, limit)
        return res

    @mcp.tool()
    def knowledge_stats(ctx: Context) -> dict[str, Any]:
        """Describe what this knowledge base contains: sources with license/provenance, document and chunk counts per
        source and language, glossary size, docs version(s), build time, and `translation_coverage` — for each
        language, how many zh-CN (source-of-truth) pages are translated, stale, or missing."""
        return state(ctx).store.stats()

    # -------------------------------------------------------------- resources
    @mcp.resource("knowledge://index", mime_type="text/markdown")
    def index_resource() -> str:
        store = Store(db_path, readonly=True)
        try:
            lines = ["# Knowledge index", ""]
            for s in store.sources():
                lines.append(f"## {s['name']}  ({s['doc_count']} docs, license: {s['license']})")
                for r in store.list_children(s["name"], None, None, limit=60):
                    lines.append(f"- `{r['doc_id']}` {r['title']} [{r['lang']}] ({r['children_count']} children)")
                lines.append("")
            return "\n".join(lines)
        finally:
            store.close()

    @mcp.resource("knowledge://docs/{doc_id}", mime_type="text/markdown")
    def doc_resource(doc_id: str, ctx: Context) -> str:
        st = state(ctx)
        doc = st.store.get_document(doc_id)
        if doc is None:
            raise ToolError(f"Unknown doc_id {doc_id!r}")
        return _citation_header(doc) + "\n\n" + doc["body_md"]

    @mcp.custom_route("/health", methods=["GET"])
    async def health(_: Request) -> JSONResponse:
        try:
            store = Store(db_path, readonly=True)
            n = store.conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
            bt = store.get_meta("build_time")
            store.close()
            return JSONResponse({"status": "ok", "documents": n, "build_time": bt, "version": __version__})
        except Exception as exc:  # noqa: BLE001 - health must never raise
            return JSONResponse({"status": "error", "error": str(exc)}, status_code=500)

    return mcp


# ---------------------------------------------------------------------- helpers

def _citation_header(doc: dict[str, Any]) -> str:
    crumb = " > ".join(doc.get("breadcrumb") or [])
    parts = [f"**{doc['title']}**", f"doc_id: `{doc['doc_id']}`", f"source: {doc['source']}", f"lang: {doc['lang']}"]
    if doc.get("version"):
        parts.append(f"version: {doc['version']}")
    if crumb:
        parts.append(f"path: {crumb}")
    if doc.get("url"):
        parts.append(f"url: {doc['url']}")
    return "  \n".join(parts)


def _extract_section(body: str, section: str) -> str | None:
    import re

    needle = section.strip().lower().replace("**", "")
    lines = body.split("\n")
    start = level = None
    for i, ln in enumerate(lines):
        m = re.match(r"^(#{1,6})\s+(.*)$", ln)
        if m and needle in m.group(2).lower().replace("**", ""):
            start, level = i, len(m.group(1))
            break
    if start is None:
        return None
    end = len(lines)
    for j in range(start + 1, len(lines)):
        m = re.match(r"^(#{1,6})\s+", lines[j])
        if m and len(m.group(1)) <= (level or 6):
            end = j
            break
    return "\n".join(lines[start:end]).strip() + "\n"


def _headings_after(body: str, offset: int) -> list[str]:
    import re

    return [m.group(2).strip() for m in re.finditer(r"^(#{1,6})\s+(.*)$", body[offset:], re.MULTILINE)]


def run(db_path: Path, transport: str, host: str, port: int, allowed_hosts: list[str] | None = None) -> None:
    mcp = make_server(db_path)
    if transport == "stdio":
        mcp.run(transport="stdio")
        return
    from mcp.server.transport_security import TransportSecuritySettings

    if allowed_hosts:
        sec = TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=allowed_hosts,
                                        allowed_origins=[f"http://{h}" for h in allowed_hosts] + [f"https://{h}" for h in allowed_hosts])
    else:
        sec = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    mcp.run(transport="streamable-http", host=host, port=port, json_response=True, transport_security=sec)


def dump_manifest(db_path: Path) -> str:
    store = Store(db_path, readonly=True)
    try:
        return json.dumps(store.stats(), ensure_ascii=False, indent=2, default=str)
    finally:
        store.close()
