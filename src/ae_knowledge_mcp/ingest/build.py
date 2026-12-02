"""Build orchestration: sources -> documents -> chunks -> SQLite; manifest.json."""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .. import __version__
from ..config import BuildConfig
from ..model import DOCS_SOURCES, GlossaryTerm
from ..sources import registry
from ..store import Store
from .chunker import chunk_document
from .glossary import merge_glossary
from .normalize import normalize_document

log = logging.getLogger(__name__)


def build(config: BuildConfig, out: Path, *, only: list[str] | None = None, offline: bool = False,
          skip_fetch: bool = False) -> dict[str, Any]:
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(out.suffix + ".tmp")
    for p in (tmp, Path(str(tmp) + "-wal"), Path(str(tmp) + "-shm")):
        if p.exists():
            p.unlink()
    store = Store(tmp, readonly=False)
    reg = registry()
    manifest: dict[str, Any] = {
        "build_time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "tool_version": __version__,
        "sources": {}, "counts_by_lang": {}, "docs_versions": [],
    }
    glossary_terms: list[GlossaryTerm] = []
    for name, scfg in config.sources.items():
        if not scfg.enabled or (only and name not in only):
            continue
        cls = reg.get(name)
        if cls is None:
            log.warning("no adapter registered for source %r; skipping", name)
            continue
        src = cls(name, scfg, config.defaults, offline=offline)
        t0 = time.time()
        if skip_fetch:
            src.offline = True
        src.fetch()
        n_docs = n_chunks = 0
        seen: set[str] = set()
        for doc in src.documents():
            doc = normalize_document(doc)
            if doc.doc_id in seen:
                log.warning("duplicate doc_id %s (skipping later copy)", doc.doc_id)
                continue
            seen.add(doc.doc_id)
            chunks = chunk_document(doc)
            store.write_document(doc, chunks)
            n_docs += 1
            n_chunks += len(chunks)
            if n_docs % 500 == 0:
                store.commit()
                log.info("%s: %d documents so far", name, n_docs)
        glossary_terms.extend(src.glossary_terms())
        prov = src.provenance()
        store.upsert_source(name, scfg.license, scfg.priority, prov, prov.get("fetched_at"))
        store.commit()
        manifest["sources"][name] = {
            "license": scfg.license, "priority": scfg.priority, "provenance": prov, "documents": n_docs, "chunks": n_chunks,
            "fetch": asdict(src.report), "seconds": round(time.time() - t0, 1),
        }
        if name in DOCS_SOURCES and prov.get("versions"):
            manifest["docs_versions"] = sorted({*manifest["docs_versions"], *prov["versions"]})
        log.info("%s: %d documents, %d chunks in %.1fs", name, n_docs, n_chunks, time.time() - t0)

    merged = merge_glossary(glossary_terms, config.glossary_overrides)
    store.write_glossary(merged)
    manifest["glossary_terms"] = len(merged)
    store.rebuild_fts()
    for row in store.conn.execute("SELECT lang, COUNT(*) AS n FROM documents GROUP BY lang"):
        manifest["counts_by_lang"][row["lang"]] = row["n"]
    manifest["documents"] = sum(manifest["counts_by_lang"].values())
    store.set_meta("build_time", manifest["build_time"])
    store.set_meta("tool_version", __version__)
    store.set_meta("docs_versions", manifest["docs_versions"])
    store.set_meta("manifest", manifest)
    store.finalize()
    store.close()
    os.replace(tmp, out)
    manifest_path = out.with_name("manifest.json")
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, default=str))
    log.info("wrote %s (%.1f MB) and %s", out, out.stat().st_size / 1e6, manifest_path)
    return manifest
