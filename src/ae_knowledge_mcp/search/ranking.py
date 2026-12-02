"""Ranking, relaxation ladder and de-duplication on top of Store primitives."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..model import DOCS_SOURCES
from ..store import Hit, Store
from .query import QueryPlan, SynonymMap, build_plan

LANG_PENALTY = 0.55
MIXED_PENALTY = 0.9
MIN_HITS_BEFORE_RELAX = 3
AND_BOOST = 1.5
TITLE_BONUS = 1.6
TITLE_BONUS_PARTIAL = 1.25


@dataclass
class SearchResult:
    query: str
    match_mode: str
    expanded_terms: list[str]
    hits: list[dict[str, Any]] = field(default_factory=list)


SOURCE_LANG = "zh-CN"


def _translation_state(hit: Hit, target_lang: str | None) -> str | None:
    """For a zh-CN docs page: how the `target_lang` edition compares ('current' | 'missing' | 'stale by N days')."""
    if not target_lang or target_lang == SOURCE_LANG or hit.lang != SOURCE_LANG or not hit.meta:
        return None
    return (hit.meta.get("translation_status") or {}).get(target_lang)


def _serves_as_fallback(hit: Hit, target_lang: str | None) -> bool:
    """A zh-CN page stands in for a requested language when that translation is missing or stale."""
    st = _translation_state(hit, target_lang)
    return bool(st) and st != "current"


def _score(hit: Hit, priorities: dict[str, float], lang_hint: str | None, lang_filter: str | None) -> float:
    base = -hit.bm25  # bm25() in FTS5 is negative-better; flip so higher = better
    if base <= 0:
        base = 0.01
    pr = priorities.get(hit.source, 0.8)
    lf = 1.0
    target = lang_filter or lang_hint
    if hit.lang == "mixed":
        lf = MIXED_PENALTY
    elif target and hit.lang != target and not _serves_as_fallback(hit, target):
        lf = LANG_PENALTY  # zh-CN pages whose translation is missing/stale are authoritative: no penalty
    return base * pr * lf


def _title_bonus(hit: Hit, terms: list[str]) -> float:
    """Concept pages whose title carries a query term beat API/reference pages that merely mention it."""
    title = hit.title.lower()
    matched = [t for t in terms if len(t) >= 2 and t in title]
    if not matched:
        return 1.0
    longest = max(len(t) for t in matched)
    return TITLE_BONUS if longest * 2 >= len(title) else TITLE_BONUS_PARTIAL


def search(store: Store, query: str, *, syn: SynonymMap | None, lang: str | None = None, source: str | None = None,
           version: str | None = None, code_prefixes: list[str] | None = None, limit: int = 8) -> SearchResult:
    plan: QueryPlan = build_plan(query, syn, lang)
    priorities = store.source_priorities()
    candidates = limit * 6

    and_match, or_match = plan.match_and(), plan.match_or()
    hits: list[Hit] = []
    mode = "none"
    boost: dict[int, float] = {}
    if and_match:
        # Pass 1: the query's own language (so native pages are never crowded out by expansions);
        # pass 2: every language.
        if not lang and plan.lang_hint:
            hits = store.fts_search(and_match, lang=plan.lang_hint, source=source, version=version, code_prefixes=code_prefixes, limit=candidates)
        native_docs = {h.doc_id for h in hits}
        more = store.fts_search(and_match, lang=lang, source=source, version=version, code_prefixes=code_prefixes, limit=candidates)
        hits += [h for h in more if h.doc_id not in native_docs]
        mode = "and"
        for h in hits:
            boost[h.chunk_id] = AND_BOOST
    if or_match and or_match != and_match and len(hits) < limit:
        extra = store.fts_search(or_match, lang=lang, source=source, version=version, code_prefixes=code_prefixes, limit=candidates)
        seen_docs = {h.doc_id for h in hits}
        extra = [h for h in extra if h.doc_id not in seen_docs]
        if extra:
            hits += extra
            mode = "and+or" if mode == "and" else "or"
    # Chinese is the single source of truth. When the user works in another language, also look at zh-CN pages
    # whose translation into that language is missing or stale, and let them stand in (no language penalty).
    target_lang = lang or plan.lang_hint
    if target_lang and target_lang != SOURCE_LANG and (source is None or source in DOCS_SOURCES) and (and_match or or_match):
        seen_docs = {h.doc_id for h in hits}
        zh_hits = [z for s in ([source] if source else DOCS_SOURCES)
                   for z in store.fts_search(and_match or or_match, lang=SOURCE_LANG, source=s, version=version,
                                             code_prefixes=code_prefixes, limit=candidates)]
        fallback = [h for h in zh_hits if h.doc_id not in seen_docs and _serves_as_fallback(h, target_lang)]
        if fallback:
            hits += fallback
            for h in fallback:
                boost.setdefault(h.chunk_id, AND_BOOST if and_match else 1.0)
    like_terms = plan.all_like_terms()
    if len(hits) < MIN_HITS_BEFORE_RELAX and like_terms:
        extra = store.like_search(like_terms, lang=lang, source=source, limit=candidates)
        seen_docs = {h.doc_id for h in hits}
        extra = [h for h in extra if h.doc_id not in seen_docs]
        if extra:
            hits += extra
            mode = "like" if mode == "none" else f"{mode}+like"

    terms = [t.lower() for g in plan.groups for t in g]
    scored = sorted(
        ((_score(h, priorities, plan.lang_hint, lang) * boost.get(h.chunk_id, 1.0) * _title_bonus(h, terms), h) for h in hits),
        key=lambda x: -x[0],
    )
    out: list[dict[str, Any]] = []
    per_doc: set[str] = set()

    def emit(h: Hit, sc: float, extra: dict[str, Any]) -> None:
        if h.doc_id in per_doc:
            return
        per_doc.add(h.doc_id)
        out.append({
            "doc_id": h.doc_id, "title": h.title, "section": h.heading_path if h.heading_path != h.title else None,
            "source": h.source, "lang": h.lang, "version": h.version, "url": h.url,
            "score": round(sc, 3), "snippet": h.snippet.replace("\n", " ").strip(),
            "other_langs": store.other_langs(h.code, h.source, h.doc_id), **extra,
        })

    for sc, h in scored:
        if len(out) >= limit:
            break
        emit(h, sc, _translation_fields(h, target_lang))
        # a stale translation is always accompanied by its authoritative zh-CN page
        if h.source in DOCS_SOURCES and h.lang != SOURCE_LANG and (h.meta or {}).get("stale_by_days") and len(out) < limit:
            zh = store.doc_by_code(h.code, SOURCE_LANG, h.source)
            if zh is not None:
                emit(zh, round(sc * 0.999, 3), {"authoritative": True, "served_lang": SOURCE_LANG, "requested_lang": target_lang,
                                                 "reason": f"{h.lang} edition is {h.meta.get('translation')}; zh-CN is the source of truth"})
    return SearchResult(query=query, match_mode=mode, expanded_terms=plan.expanded, hits=out)


def _translation_fields(h: Hit, target_lang: str | None) -> dict[str, Any]:
    """Hit annotations describing how this page relates to the zh-CN source of truth."""
    if h.source not in DOCS_SOURCES or not h.meta:
        return {}
    if h.lang == SOURCE_LANG:
        st = _translation_state(h, target_lang)
        if st and st != "current":
            reason = "not translated" if st == "missing" else f"{target_lang} edition is {st}"
            return {"authoritative": True, "served_lang": SOURCE_LANG, "requested_lang": target_lang, "reason": reason}
        return {"authoritative": True}
    fields: dict[str, Any] = {"authoritative": False}
    if h.meta.get("translation"):
        fields["translation"] = h.meta["translation"]
    if h.meta.get("stale_by_days"):
        fields["stale_by_days"] = h.meta["stale_by_days"]
    if h.meta.get("authoritative_doc_id"):
        fields["authoritative_doc_id"] = h.meta["authoritative_doc_id"]
    return fields
