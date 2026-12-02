"""SQLite storage: schema, writer, FTS5 search primitives."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .model import Chunk, Document, GlossaryTerm

SCHEMA_VERSION = "1"

DDL = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sources (
  name TEXT PRIMARY KEY, license TEXT, priority REAL NOT NULL DEFAULT 1.0,
  provenance_json TEXT NOT NULL DEFAULT '{}', doc_count INTEGER DEFAULT 0, fetched_at TEXT);
CREATE TABLE IF NOT EXISTS documents (
  doc_id TEXT PRIMARY KEY, source TEXT NOT NULL, lang TEXT NOT NULL, version TEXT, code TEXT,
  title TEXT NOT NULL, breadcrumb TEXT NOT NULL DEFAULT '[]', parent_id TEXT, url TEXT,
  updated_at INTEGER, tags TEXT NOT NULL DEFAULT '[]', meta TEXT NOT NULL DEFAULT '{}',
  body_md TEXT NOT NULL, char_len INTEGER NOT NULL, content_hash TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_documents_parent ON documents(source, lang, parent_id);
CREATE INDEX IF NOT EXISTS idx_documents_code ON documents(code) WHERE code IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_documents_source_lang ON documents(source, lang);
CREATE TABLE IF NOT EXISTS chunks (
  chunk_id INTEGER PRIMARY KEY, doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
  ordinal INTEGER NOT NULL, heading_path TEXT NOT NULL, anchor TEXT, body_md TEXT NOT NULL, char_len INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(doc_id, ordinal);
CREATE VIEW IF NOT EXISTS chunks_view AS
  SELECT c.chunk_id AS chunk_id, d.title AS title, c.heading_path AS heading_path, c.body_md AS body,
         d.tags AS tags, d.lang AS lang, d.source AS source, d.doc_id AS doc_id
  FROM chunks c JOIN documents d ON d.doc_id = c.doc_id;
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
  title, heading_path, body, tags, lang UNINDEXED, source UNINDEXED, doc_id UNINDEXED,
  content='chunks_view', content_rowid='chunk_id', tokenize='trigram case_sensitive 0');
CREATE TABLE IF NOT EXISTS glossary (
  term_id TEXT PRIMARY KEY, key TEXT, term_zh TEXT, term_en TEXT, term_ja TEXT, term_ko TEXT,
  def_zh TEXT, def_en TEXT, def_ja TEXT, def_ko TEXT, ruling TEXT,
  aliases TEXT NOT NULL DEFAULT '[]', related TEXT NOT NULL DEFAULT '[]', sources TEXT NOT NULL DEFAULT '[]');
CREATE VIEW IF NOT EXISTS glossary_view AS
  SELECT rowid AS rowid, term_zh, term_en, term_ja, term_ko, aliases, def_zh, def_en, def_ja, def_ko, term_id FROM glossary;
CREATE VIRTUAL TABLE IF NOT EXISTS glossary_fts USING fts5(
  term_zh, term_en, term_ja, term_ko, aliases, def_zh, def_en, def_ja, def_ko, term_id UNINDEXED,
  content='glossary_view', content_rowid='rowid', tokenize='trigram case_sensitive 0');
"""


@dataclass(slots=True)
class Hit:
    chunk_id: int
    doc_id: str
    title: str
    heading_path: str
    source: str
    lang: str
    version: str | None
    url: str | None
    code: str | None
    bm25: float
    snippet: str
    body_md: str = ""
    meta: dict[str, Any] | None = None
    updated_at: int | None = None


class Store:
    """Thin wrapper around sqlite3. One connection per thread (tools run in a threadpool)."""

    def __init__(self, path: Path | str, readonly: bool = True):
        self.path = str(path)
        self.readonly = readonly
        self._local = threading.local()
        if not readonly:
            self._init_schema()

    # ------------------------------------------------------------ connection
    @property
    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            if self.readonly:
                c = sqlite3.connect(f"file:{self.path}?mode=ro&immutable=1", uri=True, check_same_thread=False)
                c.execute("PRAGMA query_only=1")
            else:
                c = sqlite3.connect(self.path, check_same_thread=False)
                c.execute("PRAGMA journal_mode=WAL")
                c.execute("PRAGMA synchronous=NORMAL")
            c.row_factory = sqlite3.Row
            self._local.conn = c
        return c

    def close(self) -> None:
        c = getattr(self._local, "conn", None)
        if c is not None:
            c.close()
            self._local.conn = None

    def _init_schema(self) -> None:
        c = self.conn
        c.executescript(DDL)
        c.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)", (SCHEMA_VERSION,))
        c.commit()

    # ------------------------------------------------------------ writes
    def upsert_source(self, name: str, license: str, priority: float, provenance: dict[str, Any], fetched_at: str | None) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO sources(name, license, priority, provenance_json, fetched_at) VALUES (?,?,?,?,?)",
            (name, license, priority, json.dumps(provenance, ensure_ascii=False), fetched_at),
        )

    def write_document(self, doc: Document, chunks: Iterable[Chunk]) -> None:
        c = self.conn
        c.execute("DELETE FROM chunks WHERE doc_id = ?", (doc.doc_id,))
        c.execute(
            """INSERT OR REPLACE INTO documents(doc_id, source, lang, version, code, title, breadcrumb, parent_id, url,
               updated_at, tags, meta, body_md, char_len, content_hash) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                doc.doc_id, doc.source, doc.lang, doc.version, doc.code, doc.title,
                json.dumps(doc.breadcrumb, ensure_ascii=False), doc.parent_id, doc.url, doc.updated_at,
                json.dumps(doc.tags, ensure_ascii=False), json.dumps(doc.meta, ensure_ascii=False, default=str),
                doc.body_md, len(doc.body_md), doc.content_hash,
            ),
        )
        c.executemany(
            "INSERT INTO chunks(doc_id, ordinal, heading_path, anchor, body_md, char_len) VALUES (?,?,?,?,?,?)",
            [(ch.doc_id, ch.ordinal, ch.heading_path, ch.anchor, ch.body_md, ch.char_len) for ch in chunks],
        )

    def write_glossary(self, terms: Iterable[GlossaryTerm]) -> None:
        self.conn.executemany(
            """INSERT OR REPLACE INTO glossary(term_id, key, term_zh, term_en, term_ja, term_ko, def_zh, def_en, def_ja, def_ko,
               ruling, aliases, related, sources) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (
                    t.term_id, t.key, t.term_zh, t.term_en, t.term_ja, t.term_ko, t.def_zh, t.def_en, t.def_ja, t.def_ko,
                    t.ruling, json.dumps(t.aliases, ensure_ascii=False), json.dumps(t.related, ensure_ascii=False),
                    json.dumps(t.sources, ensure_ascii=False),
                )
                for t in terms
            ],
        )

    def set_meta(self, key: str, value: Any) -> None:
        v = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
        self.conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?,?)", (key, v))

    def rebuild_fts(self) -> None:
        c = self.conn
        c.execute("INSERT INTO chunks_fts(chunks_fts) VALUES ('rebuild')")
        c.execute("INSERT INTO glossary_fts(glossary_fts) VALUES ('rebuild')")
        c.execute("INSERT INTO chunks_fts(chunks_fts) VALUES ('optimize')")
        c.execute("UPDATE sources SET doc_count = (SELECT COUNT(*) FROM documents d WHERE d.source = sources.name)")
        c.commit()

    def finalize(self) -> None:
        c = self.conn
        c.commit()
        c.execute("ANALYZE")
        c.execute("PRAGMA journal_mode=DELETE")
        c.execute("VACUUM")
        c.commit()

    def commit(self) -> None:
        self.conn.commit()

    # ------------------------------------------------------------ reads
    def get_meta(self, key: str, default: Any = None) -> Any:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except (json.JSONDecodeError, TypeError):
            return row["value"]

    def source_priorities(self) -> dict[str, float]:
        return {r["name"]: float(r["priority"]) for r in self.conn.execute("SELECT name, priority FROM sources")}

    def sources(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT name, license, priority, provenance_json, doc_count, fetched_at FROM sources ORDER BY priority DESC")
        return [
            {"name": r["name"], "license": r["license"], "priority": r["priority"], "doc_count": r["doc_count"],
             "fetched_at": r["fetched_at"], "provenance": json.loads(r["provenance_json"] or "{}")}
            for r in rows
        ]

    def fts_search(self, match: str, *, lang: str | None, source: str | None, version: str | None,
                   code_prefixes: list[str] | None = None, limit: int = 50) -> list[Hit]:
        """FTS5 query returning the best-scoring chunk per document."""
        where = ""
        params: dict[str, Any] = {"match": match, "limit": limit}
        if lang:
            where += " AND d.lang = :lang"
            params["lang"] = lang
        if source:
            where += " AND d.source = :source"
            params["source"] = source
        if version:
            where += " AND (d.version = :version OR d.version IS NULL)"
            params["version"] = version
        if code_prefixes:
            ors = []
            for i, p in enumerate(code_prefixes):
                ors.append(f"d.code LIKE :cp{i} OR d.tags LIKE :tp{i} OR d.doc_id LIKE :dp{i}")
                params[f"cp{i}"] = f"{p}%"
                params[f"tp{i}"] = f'%"{p}%'
                params[f"dp{i}"] = f"%{p}%"
            where += " AND (" + " OR ".join(ors) + ")"
        sql = f"""
        WITH scored AS (
          SELECT c.chunk_id, f.doc_id, d.title, c.heading_path, d.source, d.lang, d.version, d.url, d.code, d.meta, d.updated_at,
                 bm25(chunks_fts, 8.0, 3.0, 1.0, 2.0) AS score,
                 snippet(chunks_fts, 2, '[', ']', '…', 28) AS snip
          FROM chunks_fts f
          JOIN chunks c ON c.chunk_id = f.rowid
          JOIN documents d ON d.doc_id = f.doc_id
          WHERE chunks_fts MATCH :match {where}
        ), ranked AS (
          SELECT *, ROW_NUMBER() OVER (PARTITION BY doc_id ORDER BY score) AS rn FROM scored
        )
        SELECT * FROM ranked WHERE rn = 1 ORDER BY score LIMIT :limit
        """
        rows = self.conn.execute(sql, params).fetchall()
        return [
            Hit(chunk_id=r["chunk_id"], doc_id=r["doc_id"], title=r["title"], heading_path=r["heading_path"],
                source=r["source"], lang=r["lang"], version=r["version"], url=r["url"], code=r["code"],
                bm25=float(r["score"]), snippet=r["snip"] or "", meta=_loads(r["meta"]), updated_at=r["updated_at"])
            for r in rows
        ]

    def like_search(self, terms: list[str], *, lang: str | None, source: str | None, limit: int = 200) -> list[Hit]:
        """Fallback for sub-trigram terms: substring scan over chunks. Ranked by title hit, then occurrences."""
        if not terms:
            return []
        conds = []
        params: dict[str, Any] = {"limit": limit}
        for i, t in enumerate(terms):
            conds.append(f"(instr(lower(c.body_md), :t{i}) > 0 OR instr(lower(d.title), :t{i}) > 0)")
            params[f"t{i}"] = t.lower()
        sql = f"""
        SELECT c.chunk_id, c.doc_id, d.title, c.heading_path, d.source, d.lang, d.version, d.url, d.code, c.body_md, d.meta, d.updated_at,
               ({" + ".join(f"(instr(lower(d.title), :t{i}) > 0) * 10 + (instr(lower(c.heading_path), :t{i}) > 0) * 4" for i in range(len(terms)))}) AS score
        FROM chunks c JOIN documents d ON d.doc_id = c.doc_id
        WHERE {" AND ".join(conds)}
        """
        if lang:
            sql += " AND d.lang = :lang"
            params["lang"] = lang
        if source:
            sql += " AND d.source = :source"
            params["source"] = source
        sql += " ORDER BY score DESC, c.char_len ASC LIMIT :limit"
        rows = self.conn.execute(sql, params).fetchall()
        hits = []
        for r in rows:
            body = r["body_md"]
            low = body.lower()
            occurrences = sum(low.count(t.lower()) for t in terms)
            pos = min((low.find(t.lower()) for t in terms if low.find(t.lower()) >= 0), default=0)
            start = max(0, pos - 100)
            snip = body[start : start + 240].replace("\n", " ")
            hits.append(Hit(chunk_id=r["chunk_id"], doc_id=r["doc_id"], title=r["title"], heading_path=r["heading_path"],
                            source=r["source"], lang=r["lang"], version=r["version"], url=r["url"], code=r["code"],
                            bm25=-(float(r["score"]) + occurrences), snippet=snip, meta=_loads(r["meta"]), updated_at=r["updated_at"]))
        return hits

    def get_document(self, doc_id: str) -> dict[str, Any] | None:
        r = self.conn.execute("SELECT * FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
        if r is None:
            # accept docs-v2 code or wikiToken as a convenience
            r = self.conn.execute(
                "SELECT * FROM documents WHERE code = ? OR meta LIKE ? ORDER BY CASE lang WHEN 'zh-CN' THEN 0 WHEN 'en-US' THEN 1 ELSE 2 END LIMIT 1",
                (doc_id, f'%"wikiToken": "{doc_id}"%'),
            ).fetchone()
        return _row_to_doc(r) if r else None

    def doc_by_code(self, code: str | None, lang: str, source: str) -> Hit | None:
        """Lightweight lookup of one language edition of a docs-v2 page (used for zh-CN authoritative fallback)."""
        if not code:
            return None
        r = self.conn.execute(
            """SELECT d.doc_id, d.title, d.source, d.lang, d.version, d.url, d.code, d.meta, d.updated_at, c.chunk_id, c.heading_path, c.body_md
               FROM documents d JOIN chunks c ON c.doc_id = d.doc_id AND c.ordinal = 0
               WHERE d.code = ? AND d.lang = ? AND d.source = ?""",
            (code, lang, source),
        ).fetchone()
        if r is None:
            return None
        return Hit(chunk_id=r["chunk_id"], doc_id=r["doc_id"], title=r["title"], heading_path=r["heading_path"], source=r["source"],
                   lang=r["lang"], version=r["version"], url=r["url"], code=r["code"], bm25=0.0,
                   snippet=r["body_md"][:200].replace("\n", " "), meta=_loads(r["meta"]), updated_at=r["updated_at"])

    def translation_coverage(self) -> dict[str, dict[str, int]]:
        """Per language: how many zh-CN official-docs pages are translated (current), stale, or missing."""
        cov: dict[str, dict[str, int]] = {}
        rows = self.conn.execute(
            "SELECT json_extract(meta, '$.translation_status') AS ts FROM documents WHERE source IN ('thinkingai-docs', 'docs-v2') "
            "AND lang = 'zh-CN' AND ts IS NOT NULL"
        )
        for r in rows:
            try:
                status = json.loads(r["ts"])
            except (json.JSONDecodeError, TypeError):
                continue
            for lang, st in status.items():
                bucket = cov.setdefault(lang, {"current": 0, "stale": 0, "missing": 0, "zh_pages": 0})
                bucket["zh_pages"] += 1
                bucket["missing" if st == "missing" else "stale" if st.startswith("stale") else "current"] += 1
        return cov

    def other_langs(self, code: str | None, source: str, exclude_doc_id: str) -> list[dict[str, str]]:
        if not code:
            return []
        rows = self.conn.execute(
            "SELECT doc_id, lang FROM documents WHERE code = ? AND source = ? AND doc_id != ?", (code, source, exclude_doc_id)
        ).fetchall()
        return [{"lang": r["lang"], "doc_id": r["doc_id"]} for r in rows]

    def chunk_headings(self, doc_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT ordinal, heading_path, anchor, char_len FROM chunks WHERE doc_id = ? ORDER BY ordinal", (doc_id,))
        return [dict(r) for r in rows]

    def list_children(self, source: str | None, lang: str | None, parent_id: str | None, limit: int = 500) -> list[dict[str, Any]]:
        sql = """
        SELECT d.doc_id, d.title, d.lang, d.source, d.code, d.url,
               (SELECT COUNT(*) FROM documents k WHERE k.parent_id = d.doc_id) AS children_count
        FROM documents d WHERE 1=1
        """
        params: list[Any] = []
        if parent_id is None:
            sql += " AND d.parent_id IS NULL"
        else:
            sql += " AND d.parent_id = ?"
            params.append(parent_id)
        if source:
            sql += " AND d.source = ?"
            params.append(source)
        if lang:
            sql += " AND d.lang = ?"
            params.append(lang)
        sql += " ORDER BY d.source, d.lang, COALESCE(json_extract(d.meta, '$.order'), 1e9), d.title LIMIT ?"
        params.append(limit)
        return [dict(r) for r in self.conn.execute(sql, params)]

    def glossary_search(self, match: str, limit: int = 10) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """SELECT g.*, bm25(glossary_fts, 10.0, 10.0, 10.0, 10.0, 6.0, 1.0, 1.0, 1.0, 1.0) AS score
               FROM glossary_fts f JOIN glossary g ON g.rowid = f.rowid
               WHERE glossary_fts MATCH ? ORDER BY score LIMIT ?""",
            (match, limit),
        ).fetchall()
        return [_row_to_term(r) for r in rows]

    def glossary_like(self, term: str, limit: int = 10) -> list[dict[str, Any]]:
        t = f"%{term.lower()}%"
        rows = self.conn.execute(
            """SELECT * FROM glossary WHERE lower(term_zh) LIKE ? OR lower(term_en) LIKE ? OR lower(term_ja) LIKE ?
               OR lower(term_ko) LIKE ? OR lower(aliases) LIKE ? LIMIT ?""",
            (t, t, t, t, t, limit),
        ).fetchall()
        return [_row_to_term(r) for r in rows]

    def all_glossary(self) -> list[dict[str, Any]]:
        return [_row_to_term(r) for r in self.conn.execute("SELECT * FROM glossary")]

    def stats(self) -> dict[str, Any]:
        c = self.conn
        by_source_lang = [
            dict(r) for r in c.execute("SELECT source, lang, COUNT(*) AS docs, SUM(char_len) AS chars FROM documents GROUP BY source, lang ORDER BY source, lang")
        ]
        totals = c.execute("SELECT COUNT(*) AS docs, SUM(char_len) AS chars FROM documents").fetchone()
        chunks = c.execute("SELECT COUNT(*) AS n FROM chunks").fetchone()["n"]
        glossary = c.execute("SELECT COUNT(*) AS n FROM glossary").fetchone()["n"]
        return {
            "documents": totals["docs"], "characters": totals["chars"] or 0, "chunks": chunks, "glossary_terms": glossary,
            "by_source_lang": by_source_lang, "sources": self.sources(),
            "source_language": "zh-CN", "translation_coverage": self.translation_coverage(),
            "build_time": self.get_meta("build_time"), "docs_versions": self.get_meta("docs_versions", []),
            "schema_version": self.get_meta("schema_version"), "tool_version": self.get_meta("tool_version"),
        }


def _loads(v: Any) -> dict[str, Any]:
    try:
        d = json.loads(v or "{}")
        return d if isinstance(d, dict) else {}
    except (json.JSONDecodeError, TypeError):
        return {}


def _row_to_doc(r: sqlite3.Row) -> dict[str, Any]:
    d = dict(r)
    for k in ("breadcrumb", "tags", "meta"):
        try:
            d[k] = json.loads(d.get(k) or ("{}" if k == "meta" else "[]"))
        except json.JSONDecodeError:
            pass
    return d


def _row_to_term(r: sqlite3.Row) -> dict[str, Any]:
    d = dict(r)
    for k in ("aliases", "related", "sources"):
        try:
            d[k] = json.loads(d.get(k) or "[]")
        except json.JSONDecodeError:
            d[k] = []
    d.pop("score", None)
    return d
