"""Core data model shared by sources, ingest, store and server."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

LANGS = ("zh-CN", "en-US", "ja-JP", "ko-KR")
LANG_MIXED = "mixed"
# Official product documentation sources; their zh-CN pages are the source of truth. First = current site.
DOCS_SOURCES = ("thinkingai-docs", "docs-v2")


@dataclass(slots=True)
class Document:
    doc_id: str
    source: str
    lang: str
    title: str
    body_md: str
    version: str | None = None
    breadcrumb: list[str] = field(default_factory=list)
    url: str | None = None
    updated_at: int | None = None
    tags: list[str] = field(default_factory=list)
    code: str | None = None
    parent_id: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.body_md.encode("utf-8")).hexdigest()


@dataclass(slots=True)
class Chunk:
    doc_id: str
    ordinal: int
    heading_path: str
    anchor: str | None
    body_md: str

    @property
    def char_len(self) -> int:
        return len(self.body_md)


@dataclass(slots=True)
class GlossaryTerm:
    term_id: str
    key: str | None = None
    term_zh: str | None = None
    term_en: str | None = None
    term_ja: str | None = None
    term_ko: str | None = None
    def_zh: str | None = None
    def_en: str | None = None
    def_ja: str | None = None
    def_ko: str | None = None
    ruling: str | None = None
    aliases: list[str] = field(default_factory=list)
    related: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)

    def surface_forms(self) -> list[str]:
        forms = [self.term_zh, self.term_en, self.term_ja, self.term_ko, *self.aliases]
        out: list[str] = []
        for f in forms:
            if f and f.strip() and f.strip() not in out:
                out.append(f.strip())
        return out


_CJK = re.compile(r"[一-鿿]")
_HIRA_KATA = re.compile(r"[぀-ヿ]")
_HANGUL = re.compile(r"[가-힯ᄀ-ᇿ]")


def detect_lang(text: str, default: str = "en-US") -> str:
    """Cheap script-based language detection. Good enough for routing/boosting."""
    if not text:
        return default
    sample = text[:4000]
    if _HANGUL.search(sample):
        return "ko-KR"
    if _HIRA_KATA.search(sample):
        return "ja-JP"
    cjk = len(_CJK.findall(sample))
    if len(sample) < 40:
        return "zh-CN" if cjk >= 1 else default
    latin_words = len(re.findall(r"[A-Za-z]{2,}", sample))
    # Chinese if CJK characters are a meaningful share of the text (English docs often quote a few Chinese terms)
    if cjk >= 8 and cjk * 2 >= latin_words:
        return "zh-CN"
    return default


def slugify(text: str, max_len: int = 80) -> str:
    s = re.sub(r"[^\w一-鿿぀-ヿ가-힯-]+", "-", text.strip().lower())
    s = re.sub(r"-{2,}", "-", s).strip("-")
    return s[:max_len] or "section"


def make_doc_id(source: str, lang: str, key: str) -> str:
    key = key.strip().replace("\\", "/")
    return f"{source}:{lang}:{key}"
