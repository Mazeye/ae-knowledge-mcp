"""Command line: build | serve | stats | search | eval."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from .config import BuildConfig, RuntimeSettings


def _setup_logging(level: str, to_stderr: bool = True) -> None:
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        stream=sys.stderr if to_stderr else sys.stdout)


def main(argv: list[str] | None = None) -> int:
    rt = RuntimeSettings.from_env()
    p = argparse.ArgumentParser(prog="ae-knowledge-mcp", description="ThinkingData / AE knowledge base MCP server")
    p.add_argument("--log-level", default=rt.log_level)
    sub = p.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build", help="crawl sources and build knowledge.db")
    b.add_argument("--config", type=Path, default=Path("sources.yaml"))
    b.add_argument("--out", type=Path, default=Path("data/knowledge.db"))
    b.add_argument("--cache", type=Path, default=None, help="override defaults.cache_dir")
    b.add_argument("--only", default=None, help="comma-separated source names")
    b.add_argument("--offline", action="store_true", help="do not touch the network; use cache only")
    b.add_argument("--skip-fetch", action="store_true", help="skip fetch() but still read cache")

    s = sub.add_parser("serve", help="run the MCP server")
    s.add_argument("--db", type=Path, default=rt.db_path)
    s.add_argument("--transport", choices=["stdio", "streamable-http"], default=rt.transport)
    s.add_argument("--host", default=rt.host)
    s.add_argument("--port", type=int, default=rt.port)
    s.add_argument("--allowed-hosts", default=",".join(rt.allowed_hosts))

    st = sub.add_parser("stats", help="print knowledge.db statistics")
    st.add_argument("--db", type=Path, default=rt.db_path)

    q = sub.add_parser("search", help="debug: run a search against knowledge.db")
    q.add_argument("query")
    q.add_argument("--db", type=Path, default=rt.db_path)
    q.add_argument("--lang", default=None)
    q.add_argument("--source", default=None)
    q.add_argument("--limit", type=int, default=8)

    e = sub.add_parser("eval", help="run golden questions against knowledge.db")
    e.add_argument("--db", type=Path, default=rt.db_path)
    e.add_argument("--questions", type=Path, default=Path("data/golden_questions.yaml"))

    args = p.parse_args(argv)
    _setup_logging(args.log_level, to_stderr=True)

    if args.cmd == "build":
        from .ingest.build import build

        cfg = BuildConfig.load(args.config)
        if args.cache:
            cfg.defaults.cache_dir = args.cache.resolve()
        only = [x.strip() for x in args.only.split(",")] if args.only else None
        manifest = build(cfg, args.out, only=only, offline=args.offline, skip_fetch=args.skip_fetch)
        print(json.dumps({k: manifest[k] for k in ("build_time", "documents", "counts_by_lang", "glossary_terms", "docs_versions")},
                         ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "serve":
        from .server import run

        if not args.db.exists():
            print(f"knowledge db not found: {args.db}", file=sys.stderr)
            return 2
        hosts = [h.strip() for h in args.allowed_hosts.split(",") if h.strip()]
        run(args.db, args.transport, args.host, args.port, hosts)
        return 0

    if args.cmd == "stats":
        from .server import dump_manifest

        print(dump_manifest(args.db))
        return 0

    if args.cmd == "search":
        from .ingest.glossary import synonym_map_from_rows
        from .search.ranking import search
        from .store import Store

        store = Store(args.db, readonly=True)
        syn = synonym_map_from_rows(store.all_glossary())
        res = search(store, args.query, syn=syn, lang=args.lang, source=args.source, limit=args.limit)
        print(json.dumps({"match_mode": res.match_mode, "expanded": res.expanded_terms,
                          "hits": [{k: h[k] for k in ("doc_id", "title", "section", "lang", "score", "snippet")} for h in res.hits]},
                         ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "eval":
        from .ingest.eval import run_eval

        ok = run_eval(args.db, args.questions)
        return 0 if ok else 1

    return 1
