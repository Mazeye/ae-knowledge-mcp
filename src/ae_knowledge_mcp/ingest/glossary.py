"""Merge glossary terms from several sources plus hand-curated overrides."""

from __future__ import annotations

import logging
import re
from pathlib import Path

import yaml

from ..model import GlossaryTerm
from ..search.query import SynonymMap

log = logging.getLogger(__name__)


def _norm(s: str | None) -> str:
    return re.sub(r"[\s\-_/()（）]+", "", (s or "").lower())


def merge_glossary(terms: list[GlossaryTerm], overrides_path: Path | None) -> list[GlossaryTerm]:
    by_key: dict[str, GlossaryTerm] = {}
    index: dict[str, str] = {}  # normalised surface form -> key

    def find_existing(t: GlossaryTerm) -> str | None:
        for f in (t.term_en, t.term_zh, t.key):
            k = index.get(_norm(f))
            if k:
                return k
        return None

    def absorb(t: GlossaryTerm) -> None:
        k = find_existing(t) or t.term_id
        if k in by_key:
            cur = by_key[k]
            for fld in ("term_zh", "term_en", "term_ja", "term_ko", "def_zh", "def_en", "def_ja", "def_ko", "key"):
                if not getattr(cur, fld) and getattr(t, fld):
                    setattr(cur, fld, getattr(t, fld))
            if t.ruling:
                cur.ruling = (cur.ruling + "\n" + t.ruling) if cur.ruling and t.ruling not in cur.ruling else (cur.ruling or t.ruling)
            for a in t.aliases:
                if a and a not in cur.aliases and a not in (cur.term_zh, cur.term_en, cur.term_ja, cur.term_ko):
                    cur.aliases.append(a)
            for r in t.related:
                if r not in cur.related:
                    cur.related.append(r)
            for s in t.sources:
                if s not in cur.sources:
                    cur.sources.append(s)
            t = cur
        else:
            by_key[k] = t
        for f in (t.term_en, t.term_zh, t.term_ja, t.term_ko, t.key, *t.aliases):
            n = _norm(f)
            if n and n not in index:
                index[n] = k

    for t in terms:
        absorb(t)

    if overrides_path and Path(overrides_path).exists():
        raw = yaml.safe_load(Path(overrides_path).read_text(encoding="utf-8")) or {}
        for item in raw.get("terms", []):
            wrong = item.get("wrong_zh", []) or []
            t = GlossaryTerm(
                term_id=item.get("key") or _norm(item.get("term_en")) or _norm(item.get("term_zh")),
                key=item.get("key"), term_zh=item.get("term_zh"), term_en=item.get("term_en"),
                term_ja=item.get("term_ja"), term_ko=item.get("term_ko"), def_zh=item.get("def_zh"), def_en=item.get("def_en"),
                def_ja=item.get("def_ja"), def_ko=item.get("def_ko"),
                ruling=item.get("ruling") or (f"Do not use: {', '.join(wrong)}" if wrong else None),
                aliases=[*(item.get("aliases", []) or []), *wrong], related=item.get("related", []) or [],
                sources=["glossary_overrides"],
            )
            absorb(t)
    out = list(by_key.values())
    log.info("glossary: %d merged terms from %d raw", len(out), len(terms))
    return out


def synonym_map_from_rows(rows: list[dict]) -> SynonymMap:
    syn = SynonymMap()
    for r in rows:
        forms = [r.get("term_zh"), r.get("term_en"), r.get("term_ja"), r.get("term_ko"), *(r.get("aliases") or [])]
        forms = [f for f in forms if f and 2 <= len(f) <= 40 and not _is_wrong_form(f)]
        syn.add_group(forms)
    return syn


def _is_wrong_form(f: str) -> bool:
    return f.endswith("(WRONG)") or f.startswith("!")
