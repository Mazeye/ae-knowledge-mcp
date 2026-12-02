"""Sanity gate for a freshly built knowledge.db: refuse to ship an index that collapsed.

A scheduled sync must never publish an image whose index silently lost a source (API outage, changed
page format, renamed repo path). Floors are deliberately well below the current counts
(2026-11: ~4250 documents, thinkingai-docs ~2980, zh-CN ~780, glossary ~870) so normal churn passes.

Usage: python scripts/check_manifest.py /out/manifest.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

MIN_TOTAL_DOCS = 3000
MIN_ZH_DOCS = 600
MIN_GLOSSARY_TERMS = 400
# Per-source document floors. apps-glossary yields glossary terms, not documents.
MIN_SOURCE_DOCS = {
    "thinkingai-docs": 2400,
    "ae-cli": 40,
    "scenario-skills": 100,
    "apps-docs-ko": 300,
    "tp-mcp": 10,
}


def check(manifest: dict) -> list[str]:
    errors: list[str] = []
    total = manifest.get("documents", 0)
    if total < MIN_TOTAL_DOCS:
        errors.append(f"total documents {total} < {MIN_TOTAL_DOCS}")
    zh = manifest.get("counts_by_lang", {}).get("zh-CN", 0)
    if zh < MIN_ZH_DOCS:
        errors.append(f"zh-CN documents {zh} < {MIN_ZH_DOCS} (zh-CN is the source of truth)")
    terms = manifest.get("glossary_terms", 0)
    if terms < MIN_GLOSSARY_TERMS:
        errors.append(f"glossary terms {terms} < {MIN_GLOSSARY_TERMS}")
    sources = manifest.get("sources", {})
    for name, floor in MIN_SOURCE_DOCS.items():
        if name not in sources:
            errors.append(f"source {name} missing from build")
            continue
        n = sources[name].get("documents", 0)
        if n < floor:
            errors.append(f"source {name}: {n} documents < {floor}")
        skipped = sources[name].get("fetch", {}).get("skipped", [])
        if skipped:
            print(f"warning: {name} skipped {len(skipped)} item(s)", file=sys.stderr)
    return errors


def main(argv: list[str]) -> int:
    path = Path(argv[1] if len(argv) > 1 else "data/manifest.json")
    manifest = json.loads(path.read_text())
    errors = check(manifest)
    summary = {k: manifest.get(k) for k in ("build_time", "documents", "counts_by_lang", "glossary_terms", "docs_versions")}
    print(json.dumps(summary, ensure_ascii=False), file=sys.stderr)
    for e in errors:
        print(f"GATE FAIL: {e}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
