"""docs.apps.thinkingai.io/llms-full.txt (Korean full-text docs) -> documents."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Iterator

from ..model import Document, make_doc_id
from ..render.frontmatter import split_frontmatter
from .base import FetchReport, Source

log = logging.getLogger(__name__)

_RECORD = re.compile(r"^---\nurl:\s*(?P<url>\S+)\ntitle:\s*(?P<title>.*)\ncategory:\s*(?P<category>.*)\n---\n", re.MULTILINE)


class AppsLlmsFullSource(Source):
    def fetch(self) -> FetchReport:
        target = self.cache_dir / "llms-full.txt"
        if self.offline:
            self._provenance = {"url": self.cfg.url, "fetched_at": None, "cached": target.exists()}
            return self.report
        assert self.cfg.url
        with self.http() as client, client.stream("GET", self.cfg.url) as r:
            r.raise_for_status()
            with open(target, "wb") as fh:
                fh.writelines(r.iter_bytes())
        self.report.fetched = 1
        self._provenance = {"url": self.cfg.url, "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                            "bytes": target.stat().st_size}
        return self.report

    def documents(self) -> Iterator[Document]:
        target = self.cache_dir / "llms-full.txt"
        if not target.exists():
            return
        text = target.read_text(encoding="utf-8", errors="replace")
        base = (self.cfg.url or "https://docs.apps.thinkingai.io/llms-full.txt").rsplit("/", 1)[0]
        lang = self.cfg.lang or "ko-KR"
        matches = list(_RECORD.finditer(text))
        seen: set[str] = set()
        for i, m in enumerate(matches):
            start = m.end()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            body = text[start:end]
            fm, body = split_frontmatter(body.lstrip("\n"))  # second (Docusaurus) front-matter block
            body = body.strip()
            url_path = m.group("url").strip()
            title = (m.group("title") or fm.get("title") or "").strip() or url_path.rsplit("/", 1)[-1]
            category = (m.group("category") or "").strip()
            key = "/".join(url_path.strip("/").split("/")[-2:]) or f"rec{i}"
            if key in seen:
                key = f"{key}-{i}"
            seen.add(key)
            if not body:
                continue
            if not body.startswith("#"):
                body = f"# {title}\n\n{body}"
            yield Document(
                doc_id=make_doc_id(self.name, lang, key), source=self.name, lang=lang, version=None, title=title,
                body_md=body + "\n", breadcrumb=[c for c in [category] if c], url=f"{base}{url_path}",
                tags=["apps-docs", category or "general"], meta={"category": category, "slug": fm.get("slug")},
            )
