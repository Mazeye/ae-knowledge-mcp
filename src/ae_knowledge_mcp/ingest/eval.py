"""Golden-question evaluation: each question must return an expected doc in the top-N."""

from __future__ import annotations

import fnmatch
import sys
from pathlib import Path

import yaml

from ..search.ranking import search
from ..store import Store
from .glossary import synonym_map_from_rows


def run_eval(db: Path, questions: Path) -> bool:
    store = Store(db, readonly=True)
    syn = synonym_map_from_rows(store.all_glossary())
    items = yaml.safe_load(Path(questions).read_text(encoding="utf-8")) or []
    passed = 0
    for it in items:
        q = it["q"]
        top = int(it.get("top", 3))
        res = search(store, q, syn=syn, lang=it.get("lang"), source=it.get("source"), limit=top)
        ids = [h["doc_id"] for h in res.hits]
        ok = any(fnmatch.fnmatch(i, pat) for i in ids for pat in it["expect_any_of"])
        passed += ok
        mark = "PASS" if ok else "FAIL"
        print(f"[{mark}] {q!r} ({res.match_mode}) -> {ids[:top]}", file=sys.stderr)
    total = len(items)
    rate = passed / total if total else 0
    print(f"{passed}/{total} passed ({rate:.0%})", file=sys.stderr)
    store.close()
    return rate >= 0.9
