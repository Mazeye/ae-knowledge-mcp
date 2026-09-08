"""Turn a user query into an FTS5 MATCH expression, with glossary synonym expansion and
sub-trigram fallbacks."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..model import detect_lang

_TOKEN = re.compile(r'"([^"]+)"|([#$\w][\w.\-#$]*(?:/[\w.\-#$]+)*|[一-鿿぀-ヿ가-힯]+)')
_CJK_RUN = re.compile(r"[一-鿿぀-ヿ가-힯]+")
_STOP = {
    "the", "a", "an", "of", "to", "in", "on", "for", "and", "or", "is", "are", "how", "do", "i", "what", "does", "with",
    "怎么", "如何", "什么", "是什么", "怎样", "哪些", "需要", "可以", "一下", "请问", "关于", "的", "了", "吗", "呢", "和", "与",
    "怎么办", "怎么样", "为什么", "有哪些", "能不能", "可以吗", "怎么做", "如何做", "是否", "应该", "为何", "怎么用", "怎么写",
    "怎么配", "多少", "在哪", "在哪里", "哪里", "什么是", "什么时候", "还是", "或者", "以及", "并且", "但是", "然后",
    "について", "ですか", "とは", "する", "方法", "이란", "무엇", "어떻게", "방법",
}


class SynonymMap:
    """Surface form (lower-cased) -> set of equivalent surface forms (all languages + aliases)."""

    def __init__(self) -> None:
        self._forms: dict[str, set[str]] = {}
        self._max_len = 0

    def add_group(self, forms: list[str]) -> None:
        clean = [f.strip() for f in forms if f and f.strip()]
        if len(clean) < 2:
            return
        group = set(clean)
        for f in clean:
            key = f.lower()
            self._forms.setdefault(key, set()).update(group)
            self._max_len = max(self._max_len, len(key))

    def expand(self, term: str) -> list[str]:
        key = term.lower()
        if key in self._forms:
            return sorted(self._forms[key], key=lambda x: (x.lower() != key, x))
        return [term]

    def find_spans(self, text: str) -> list[tuple[int, int, str]]:
        """Longest-match scan over the text; returns (start, end, matched_form)."""
        low = text.lower()
        spans: list[tuple[int, int, str]] = []
        i = 0
        n = len(low)
        while i < n:
            best = None
            for j in range(min(n, i + self._max_len), i + 1, -1):
                cand = low[i:j]
                if cand in self._forms and len(cand.strip()) >= 2:
                    best = (i, j, text[i:j])
                    break
            if best:
                spans.append(best)
                i = best[1]
            else:
                i += 1
        return spans

    def __len__(self) -> int:
        return len(self._forms)


@dataclass
class QueryPlan:
    original: str
    lang_hint: str
    groups: list[list[str]] = field(default_factory=list)   # AND of OR-groups, each entry is a literal term
    like_terms: list[str] = field(default_factory=list)      # sub-trigram terms with no expansion
    expanded: list[str] = field(default_factory=list)       # human-readable expansions applied
    optional: list[bool] = field(default_factory=list)      # per group: original term too short for trigram

    def _quote(self, t: str) -> str:
        return '"' + t.replace('"', '""') + '"'

    def _group_expr(self, g: list[str]) -> str | None:
        terms = [self._quote(t) for t in g if _trigram_ok(t)]
        if not terms:
            return None
        return terms[0] if len(terms) == 1 else "(" + " OR ".join(terms) + ")"

    def match_and(self) -> str | None:
        """AND over groups whose original term is trigram-searchable. Groups born from short (2-char CJK) terms
        only carry glossary expansions, so they must not be required — they are attached as
        `(expansions OR <required anchor>)`, a tautology that still feeds their phrases into bm25 ranking."""
        required: list[str] = []
        optional: list[str] = []
        for g, opt in zip(self.groups, self.optional or [False] * len(self.groups)):
            expr = self._group_expr(g)
            if expr is None:
                continue
            (optional if opt else required).append(expr)
        if not required:
            return " OR ".join(optional) if optional else None
        anchor = required[0] if not required[0].startswith("(") else required[0][1:-1].split(" OR ")[0]
        parts = list(required)
        for expr in optional:
            inner = expr[1:-1] if expr.startswith("(") else expr
            parts.append(f"({inner} OR {anchor})")
        return " AND ".join(parts)

    def match_or(self) -> str | None:
        terms = []
        for g in self.groups:
            terms.extend(self._quote(t) for t in g if _trigram_ok(t))
        return " OR ".join(dict.fromkeys(terms)) if terms else None

    def all_like_terms(self) -> list[str]:
        out = list(self.like_terms)
        for g in self.groups:
            out.extend(t for t in g if not _trigram_ok(t))
        return list(dict.fromkeys(out))


def _trigram_ok(term: str) -> bool:
    return len(term) >= 3


def _segment_cjk(run: str, syn: SynonymMap | None) -> list[str]:
    """Split a CJK run using glossary spans first; leftover pieces become their own terms."""
    if not syn or len(syn) == 0:
        return [run]
    spans = syn.find_spans(run)
    if not spans:
        return [run]
    out: list[str] = []
    pos = 0
    for s, e, form in spans:
        if s > pos:
            out.append(run[pos:s])
        out.append(form)
        pos = e
    if pos < len(run):
        out.append(run[pos:])
    return [p for p in out if p.strip()]


def tokenize(query: str, syn: SynonymMap | None = None) -> list[str]:
    terms: list[str] = []
    for m in _TOKEN.finditer(query):
        phrase, word = m.group(1), m.group(2)
        if phrase:
            terms.append(phrase.strip())
            continue
        if _CJK_RUN.fullmatch(word):
            terms.extend(_segment_cjk(word, syn))
        else:
            terms.append(word)
    out = []
    for t in terms:
        if t.lower() in _STOP:
            continue
        # strip trailing CJK function words from segments
        t2 = t
        for sw in sorted((s for s in _STOP if _CJK_RUN.fullmatch(s)), key=len, reverse=True):
            if len(t2) > len(sw) + 1 and t2.endswith(sw):
                t2 = t2[: -len(sw)]
            if len(t2) > len(sw) + 1 and t2.startswith(sw):
                t2 = t2[len(sw):]
        if t2.strip():
            out.append(t2.strip())
    return list(dict.fromkeys(out))


def build_plan(query: str, syn: SynonymMap | None = None, lang: str | None = None) -> QueryPlan:
    plan = QueryPlan(original=query, lang_hint=lang or detect_lang(query))
    for term in tokenize(query, syn):
        group = syn.expand(term) if syn else [term]
        if len(group) > 1:
            plan.expanded.append(f"{term} -> {', '.join(x for x in group if x.lower() != term.lower())}")
        if len(group) == 1 and not _trigram_ok(term):
            plan.like_terms.append(term)
        else:
            plan.groups.append(group)
            plan.optional.append(not _trigram_ok(term))
    return plan
