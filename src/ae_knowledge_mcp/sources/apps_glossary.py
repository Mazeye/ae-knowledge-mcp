"""docs.apps.thinkingai.io glossary API -> GlossaryTerm rows (no documents)."""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Iterator
from typing import Any

from ..model import Document, GlossaryTerm
from .base import FetchReport, Source

log = logging.getLogger(__name__)


class AppsGlossarySource(Source):
    def fetch(self) -> FetchReport:
        target = self.cache_dir / "glossary.json"
        if self.offline:
            self._provenance = {"url": self.cfg.url, "fetched_at": None, "cached": target.exists()}
            return self.report
        assert self.cfg.url
        with self.http() as client:
            r = client.get(self.cfg.url)
            r.raise_for_status()
            data = r.json()
        target.write_text(json.dumps(data, ensure_ascii=False))
        self.report.fetched = len(data.get("terms", [])) if isinstance(data, dict) else 0
        self._provenance = {"url": self.cfg.url, "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                            "terms": self.report.fetched}
        return self.report

    def documents(self) -> Iterator[Document]:
        return iter(())

    def glossary_terms(self) -> Iterator[GlossaryTerm]:
        target = self.cache_dir / "glossary.json"
        if not target.exists():
            return
        data = json.loads(target.read_text())
        terms: list[dict[str, Any]] = data.get("terms", []) if isinstance(data, dict) else data
        for t in terms:
            key = t.get("key") or t.get("id")
            if not key:
                continue
            related = t.get("related_terms") or t.get("related") or []
            if isinstance(related, str):
                related = [x.strip() for x in re.split(r"[,;]", related) if x.strip()]
            yield GlossaryTerm(
                term_id=f"apps:{key}", key=key,
                term_zh=_s(t.get("term_zh")), term_en=_s(t.get("term_en")), term_ja=_s(t.get("term_ja")), term_ko=_s(t.get("term_ko")),
                def_zh=_s(t.get("def_zh")), def_en=_s(t.get("def_en")), def_ja=_s(t.get("def_ja")), def_ko=_s(t.get("def_ko")),
                related=[str(x) for x in related], sources=["docs.apps.thinkingai.io/api/glossary/terms"],
            )


def _s(v: Any) -> str | None:
    if v is None:
        return None
    v = str(v).strip()
    return v or None
