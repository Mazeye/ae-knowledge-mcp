"""Harvest the pure-knowledge Markdown from the ae-cli repository (or a local install)."""

from __future__ import annotations

import fnmatch
import logging
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from ..model import Document, GlossaryTerm, detect_lang, make_doc_id
from ..render.frontmatter import split_frontmatter
from ..render.md_clean import clean_markdown
from .base import FetchReport, Source
from .gitutil import ensure_repo

log = logging.getLogger(__name__)

_GLOSSARY_HEADING = re.compile(r"^##+\s+Terminology Glossary\s*$", re.MULTILINE)
_TABLE_ROW = re.compile(r"^\|(.+)\|\s*$")
_INLINE_TERMS = re.compile(r"^>\s*\*\*Terminology\*\*\s*:\s*(.+)$", re.MULTILINE)
_RULING_MARKERS = ("never", "⚠️", "not a valid", "do not", "don't", "incorrect", "wrong", "禁止", "不要")

SKILL_TAGS = {
    "ae-data-integration-helper": ["sdk-faq", "sdk", "integration"],
    "ae-experiment-design": ["ab-testing", "experiment", "methodology"],
    "ae-experiment-insight": ["ab-testing", "experiment", "methodology"],
    "ae-generate-tracking-plan": ["tracking-plan", "methodology"],
    "ae-generate-tracking-code": ["sdk", "tracking-code", "logbus2"],
    "ae-community": ["community", "methodology"],
    "ae-analysis": ["analysis", "models"],
    "ae-data-integration": ["data-import", "ue-mapping"],
}


class AeCliSource(Source):
    def __init__(self, *a: Any, **kw: Any):
        super().__init__(*a, **kw)
        self.root: Path | None = None
        self.extra_skills: Path | None = None
        self.sha: str | None = None

    # ------------------------------------------------------------------ fetch
    def fetch(self) -> FetchReport:
        if self.cfg.local_path:
            self.root = Path(self.cfg.local_path).expanduser()
            if self.cfg.extra_skills_dir:
                self.extra_skills = Path(self.cfg.extra_skills_dir).expanduser()
            self._provenance = {"local_path": str(self.root), "fetched_at": None}
            return self.report
        if not self.cfg.repo:
            raise ValueError("ae-cli source needs `repo` or `local_path`")
        dest = self.cache_dir / "repo"
        self.sha = ensure_repo(self.cfg.repo.url, self.cfg.repo.ref, dest, offline=self.offline)
        self.root = dest
        self._provenance = {"repo": self.cfg.repo.url, "ref": self.cfg.repo.ref, "commit": self.sha, "fetched_at": _now()}
        return self.report

    # -------------------------------------------------------------- documents
    def _iter_files(self) -> Iterator[tuple[Path, str]]:
        """Yield (absolute_path, repo_relative_path) for files matching include and not exclude."""
        assert self.root is not None
        roots: list[tuple[Path, str]] = [(self.root, "")]
        if self.extra_skills and self.extra_skills.exists():
            roots.append((self.extra_skills, "skills/"))
        seen: set[str] = set()
        for base, prefix in roots:
            for pat in self.cfg.include:
                pat_local = pat[len("skills/"):] if prefix and pat.startswith("skills/") else pat
                if prefix and not pat.startswith("skills/"):
                    continue
                for p in sorted(base.glob(pat_local)):
                    if not p.is_file():
                        continue
                    rel = prefix + p.relative_to(base).as_posix()
                    if rel in seen or any(fnmatch.fnmatch(rel, ex) for ex in self.cfg.exclude):
                        continue
                    seen.add(rel)
                    yield p, rel

    def documents(self) -> Iterator[Document]:
        if self.root is None:
            self.fetch()
        for path, rel in self._iter_files():
            text = path.read_text(encoding="utf-8", errors="replace")
            if path.suffix == ".py":
                yield self._python_doc(rel, text)
                continue
            fm, body = split_frontmatter(text)
            body = clean_markdown(body)
            title = _first_heading(body) or str(fm.get("topic") or fm.get("name") or path.stem)
            skill = _skill_name(rel)
            tags = ["ae-cli", *(SKILL_TAGS.get(skill, [skill] if skill else []))]
            if rel.startswith("tracking-plan-template/"):
                industry = re.split(r"埋点模板|_v\d|埋点示例|官方模板", path.stem)[0].strip("_ ") or path.stem
                tags = ["ae-cli", "tracking-plan", "template", industry]
                lang = "zh-CN"
            elif rel.startswith("wiki/te-docs/synthesis/"):
                tags = ["ae-cli", "wiki-synthesis", "sdk"]
                lang = "en-US"
            else:
                lang = detect_lang(body[:6000])
                if _has_mixed(body):
                    lang = "mixed"
            crumb = [p for p in rel.split("/")[:-1]]
            yield Document(
                doc_id=make_doc_id(self.name, lang, rel), source=self.name, lang=lang, version=(self.sha or "local")[:12],
                title=title, body_md=body, breadcrumb=crumb, url=self._url(rel), tags=tags,
                meta={"relpath": rel, "skill": skill, "frontmatter": {k: v for k, v in fm.items() if k in ("topic", "name", "sources")}},
            )

    def _python_doc(self, rel: str, text: str) -> Document:
        m = re.search(r'"""(.*?)"""', text, re.DOTALL)
        doc = (m.group(1).strip() if m else "").split("\n")[0]
        funcs = re.findall(r"^def\s+(\w+)\(", text, re.MULTILINE)
        title = Path(rel).stem.replace("_", " ").title()
        body = f"# {title}\n\n{doc}\n\nFunctions: {', '.join(funcs)}\n\n```python\n{text}\n```\n"
        skill = _skill_name(rel)
        return Document(
            doc_id=make_doc_id(self.name, "en-US", rel), source=self.name, lang="en-US", version=(self.sha or "local")[:12],
            title=title, body_md=body, breadcrumb=rel.split("/")[:-1], url=self._url(rel),
            tags=["ae-cli", "script", *SKILL_TAGS.get(skill, [])], meta={"relpath": rel, "skill": skill},
        )

    def _url(self, rel: str) -> str | None:
        if self.cfg.repo:
            base = self.cfg.repo.url.removesuffix(".git")
            return f"{base}/blob/{self.sha or self.cfg.repo.ref}/{rel}"
        return None

    # --------------------------------------------------------------- glossary
    def glossary_terms(self) -> Iterator[GlossaryTerm]:
        if self.root is None:
            self.fetch()
        assert self.root is not None
        for rel in self.cfg.glossary_from:
            p = self.root / rel
            if not p.exists() and self.extra_skills and rel.startswith("skills/"):
                p = self.extra_skills / rel[len("skills/"):]
            if not p.exists():
                continue
            yield from _parse_glossary_table(p.read_text(encoding="utf-8", errors="replace"), rel)
        # inline "> **Terminology**: 中文 = english | ..." lines in reference docs become alias groups
        for path, rel in self._iter_files():
            if path.suffix != ".md":
                continue
            for m in _INLINE_TERMS.finditer(path.read_text(encoding="utf-8", errors="replace")):
                for pair in m.group(1).split("|"):
                    if "=" not in pair:
                        continue
                    zh, en = (x.strip() for x in pair.split("=", 1))
                    en = re.sub(r"\s*\(.*?\)\s*$", "", en)
                    if 1 < len(zh) <= 20 and 2 < len(en) <= 60:
                        yield GlossaryTerm(term_id=f"aecli:{_slug(en)}", term_zh=zh, term_en=en, sources=[rel])


def _parse_glossary_table(text: str, rel: str) -> Iterator[GlossaryTerm]:
    m = _GLOSSARY_HEADING.search(text)
    if not m:
        return
    section = text[m.end():]
    nxt = re.search(r"^##\s", section, re.MULTILINE)
    if nxt:
        section = section[: nxt.start()]
    for line in section.split("\n"):
        rm = _TABLE_ROW.match(line.strip())
        if not rm:
            continue
        cells = [c.strip() for c in rm.group(1).split("|")]
        if len(cells) < 2 or set(cells[0]) <= set("-: ") or cells[0] in ("中文", "Chinese"):
            continue
        zh_forms = [x.strip() for x in re.split(r"\s*/\s*", cells[0]) if x.strip()]
        en_forms = [x.strip() for x in re.split(r"\s*/\s*", cells[1]) if x.strip()]
        notes = cells[2] if len(cells) > 2 else ""
        ruling = notes if any(k in notes.lower() for k in _RULING_MARKERS) else None
        if not zh_forms or not en_forms:
            continue
        yield GlossaryTerm(
            term_id=f"aecli:{_slug(en_forms[0])}", term_zh=zh_forms[0], term_en=en_forms[0],
            def_en=None if ruling else (notes or None), ruling=ruling,
            aliases=[*zh_forms[1:], *en_forms[1:]], sources=[rel],
        )


def _first_heading(md: str) -> str | None:
    m = re.search(r"^#\s+(.+?)\s*$", md, re.MULTILINE)
    return m.group(1).replace("**", "").strip() if m else None


def _skill_name(rel: str) -> str | None:
    parts = rel.split("/")
    return parts[1] if len(parts) > 1 and parts[0] == "skills" else None


def _has_mixed(body: str) -> bool:
    cjk = len(re.findall(r"[一-鿿]", body))
    latin = len(re.findall(r"[A-Za-z]{3,}", body))
    return cjk > 200 and latin > 400


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")


def _now() -> str:
    import time

    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
