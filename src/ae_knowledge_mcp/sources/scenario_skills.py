"""ThinkingAIAgenticEngine/scenario-skills: business-scenario skills with catalog.json + i18n."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

from ..model import Document, detect_lang, make_doc_id
from ..render.frontmatter import split_frontmatter
from ..render.md_clean import clean_markdown
from .base import FetchReport, Source
from .gitutil import ensure_repo

log = logging.getLogger(__name__)


class ScenarioSkillsSource(Source):
    def __init__(self, *a: Any, **kw: Any):
        super().__init__(*a, **kw)
        self.root: Path | None = None
        self.sha: str | None = None

    def fetch(self) -> FetchReport:
        if self.cfg.local_path:
            self.root = Path(self.cfg.local_path).expanduser()
            self._provenance = {"local_path": str(self.root)}
            return self.report
        assert self.cfg.repo, "scenario-skills needs `repo`"
        dest = self.cache_dir / "repo"
        self.sha = ensure_repo(self.cfg.repo.url, self.cfg.repo.ref, dest, offline=self.offline)
        self.root = dest
        self._provenance = {"repo": self.cfg.repo.url, "ref": self.cfg.repo.ref, "commit": self.sha,
                            "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        return self.report

    def _url(self, rel: str) -> str | None:
        if self.cfg.repo:
            return f"{self.cfg.repo.url.removesuffix('.git')}/blob/{self.sha or self.cfg.repo.ref}/{rel}"
        return None

    def documents(self) -> Iterator[Document]:
        if self.root is None:
            self.fetch()
        assert self.root is not None
        catalog: list[dict[str, Any]] = []
        cat_path = self.root / "catalog.json"
        if cat_path.exists():
            try:
                raw = json.loads(cat_path.read_text(encoding="utf-8"))
                catalog = raw if isinstance(raw, list) else raw.get("skills", [])
            except json.JSONDecodeError:
                log.warning("scenario-skills: bad catalog.json")
        by_path: dict[str, dict[str, Any]] = {}
        for e in catalog:
            p = (e.get("path") or "").strip("/")
            if p:
                by_path[p] = e
        version = (self.cfg.repo.ref.split("/")[-1] if self.cfg.repo else None)

        for skill_md in sorted(self.root.rglob("SKILL.md")):
            skill_dir = skill_md.parent
            rel_dir = skill_dir.relative_to(self.root).as_posix()
            entry = by_path.get(rel_dir) or by_path.get(rel_dir.removeprefix("skills/")) or {}
            meta = _load_yaml(skill_dir / "meta.yaml")
            i18n = _load_yaml(skill_dir / "i18n.yaml")
            names = {}
            for lang_key in ("zh", "en", "ja", "ko"):
                n = (entry.get("i18n", {}).get(lang_key, {}) or {}).get("name") or (i18n.get(lang_key, {}) or {}).get("name")
                if n:
                    names[lang_key] = n
            category = entry.get("category") or meta.get("category") or (rel_dir.split("/")[-2] if "/" in rel_dir else "scenario")
            skill_id = entry.get("id") or meta.get("id") or skill_dir.name
            tags = ["scenario", category, *(entry.get("tags") or meta.get("tags") or [])]
            versions = entry.get("cluster_versions") or meta.get("cluster_versions") or ([version] if version else [])
            fm, body = split_frontmatter(skill_md.read_text(encoding="utf-8", errors="replace"))
            body = clean_markdown(body)
            title = names.get("en") or fm.get("name") or _first_heading(body) or skill_id
            if names.get("zh") and names.get("zh") != title:
                body = f"# {title}\n\n_{names['zh']}_\n\n" + body if not body.startswith("# ") else body
            lang = detect_lang(body[:6000])
            parent_doc_id = make_doc_id(self.name, lang, rel_dir + "/SKILL.md")
            yield Document(
                doc_id=parent_doc_id, source=self.name, lang=lang, version=",".join(map(str, versions)) or None,
                title=title, body_md=body, breadcrumb=["scenario-skills", category], url=self._url(rel_dir + "/SKILL.md"),
                tags=[t for t in tags if t], code=skill_id, parent_id=None,
                meta={"skill_id": skill_id, "category": category, "names": names, "relpath": rel_dir + "/SKILL.md"},
            )
            refs = skill_dir / "references"
            if refs.is_dir():
                for ref in sorted(refs.rglob("*.md")):
                    rel = ref.relative_to(self.root).as_posix()
                    rfm, rbody = split_frontmatter(ref.read_text(encoding="utf-8", errors="replace"))
                    rbody = clean_markdown(rbody)
                    rtitle = _first_heading(rbody) or rfm.get("name") or ref.stem
                    rlang = detect_lang(rbody[:6000])
                    yield Document(
                        doc_id=make_doc_id(self.name, rlang, rel), source=self.name, lang=rlang,
                        version=",".join(map(str, versions)) or None, title=f"{title} / {rtitle}", body_md=rbody,
                        breadcrumb=["scenario-skills", category, title], url=self._url(rel), tags=[t for t in tags if t],
                        parent_id=parent_doc_id, meta={"skill_id": skill_id, "category": category, "relpath": rel},
                    )


def _load_yaml(p: Path) -> dict[str, Any]:
    if not p.exists():
        return {}
    try:
        d = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        return d if isinstance(d, dict) else {}
    except yaml.YAMLError:
        return {}


def _first_heading(md: str) -> str | None:
    import re

    m = re.search(r"^#\s+(.+?)\s*$", md, re.MULTILINE)
    return m.group(1).replace("**", "").strip() if m else None
