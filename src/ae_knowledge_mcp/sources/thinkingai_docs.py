"""docs.thinkingai.cn / docs.thinkingai.io (Docusaurus) -> documents.

Successor of docs-v2: since 2026-10 the SDK / integration guides and the product manual live here, in four languages.

- Page list: `{site}/{lang}/sitemap.xml` (flat `{area}/{page}` paths; area is `manual` or `integration`).
- Content:   `{site}/{lang}/md/{area}/{page}.md` (clean Markdown with a small front-matter block), fetched with
             conditional GET (ETag) so rebuilds only download changed pages.
- Hierarchy: the Docusaurus sidebar (category labels + order), read best-effort from the site's JS bundles. If that
             fails the pages are still indexed, just flat and without breadcrumbs.
- Version:   `{site}/llms.txt` states the current manual version ("version 6.1, latest"); integration guides are
             unversioned.

zh is the source language. The site publishes no per-page update time, so translation freshness is approximated
from each Markdown file's HTTP `Last-Modified` (the deploy only re-uploads changed files): a translation whose file
is more than a day older than its zh page counts as stale; a translation that is a verbatim copy of the zh page
counts as missing.
"""

from __future__ import annotations

import asyncio
import email.utils
import json
import logging
import re
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx

from ..model import Document, make_doc_id
from ..render.frontmatter import split_frontmatter
from .base import FetchReport, Source

log = logging.getLogger(__name__)

SOURCE_LANG = "zh-CN"
# site language code -> knowledge-base language
LANG_MAP = {"zh": "zh-CN", "en": "en-US", "ja": "ja-JP", "ko": "ko-KR"}
DEFAULT_SITES = {"zh": "https://docs.thinkingai.cn", "en": "https://docs.thinkingai.io",
                 "ja": "https://docs.thinkingai.io", "ko": "https://docs.thinkingai.io"}
AREA_TITLES = {"manual": "Product manual", "integration": "Integration guides"}
STALE_AFTER_MS = 86_400_000  # translation file older than zh by more than a day
_DAY_MS = 86_400_000

_LOC = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>")
_VERSION = re.compile(r"\(version\s+([0-9][\w.]*)\s*,\s*latest\)", re.IGNORECASE)
_SCRIPT = re.compile(r'<script[^>]+src="([^"]*(?:runtime~main|/main)\.[0-9a-f]+\.js)"')


class ThinkingAIDocsSource(Source):
    def __init__(self, *a: Any, **kw: Any):
        super().__init__(*a, **kw)
        opts = self.cfg.options or {}
        self.sites: dict[str, str] = {**DEFAULT_SITES, **(opts.get("sites") or {})}
        self.site_langs: list[str] = [s for s in (self.cfg.langs or list(LANG_MAP)) if s in LANG_MAP]
        self.areas: list[str] = list(opts.get("areas") or AREA_TITLES)

    # ------------------------------------------------------------- fetch
    def fetch(self) -> FetchReport:
        if self.offline:
            self.report.notes["offline"] = True
            self._load_provenance()
            return self.report
        asyncio.run(self._fetch_async())
        return self.report

    async def _fetch_async(self) -> None:
        headers = {"User-Agent": self.defaults.user_agent}
        limits = httpx.Limits(max_connections=self.defaults.concurrency)
        async with httpx.AsyncClient(timeout=self.defaults.timeout_s, headers=headers, limits=limits,
                                     follow_redirects=True) as client:
            llms = await self._get(client, f"{self.sites['zh']}/llms.txt")
            m = _VERSION.search(llms.text) if llms is not None and llms.status_code == 200 else None
            version = m.group(1) if m else None
            sem = asyncio.Semaphore(self.defaults.concurrency)
            page_counts: dict[str, int] = {}
            for sl in self.site_langs:
                ldir = self.cache_dir / sl
                ldir.mkdir(parents=True, exist_ok=True)
                pages = await self._sitemap(client, sl)
                if not pages:
                    self.report.skipped.append(f"sitemap {sl}")
                    continue
                (ldir / "pages.json").write_text(json.dumps(pages, ensure_ascii=False))
                page_counts[sl] = len(pages)
                try:
                    sidebar = await self._sidebar(client, sl)
                except (RuntimeError, ValueError, KeyError, AttributeError, httpx.HTTPError) as exc:  # best-effort
                    log.warning("thinkingai-docs %s: sidebar unavailable (%s); indexing flat", sl, exc)
                    sidebar = {}
                    self.report.notes.setdefault("sidebar_unavailable", []).append(sl)
                (ldir / "sidebar.json").write_text(json.dumps(sidebar, ensure_ascii=False))
                await asyncio.gather(*(self._fetch_page(client, sem, sl, p) for p in pages))
                log.info("thinkingai-docs %s: %d pages (fetched %d, cached %d, skipped %d)", sl, len(pages),
                         self.report.fetched, self.report.cached, len(self.report.skipped))
        self._provenance = {"sites": {sl: self.sites[sl] for sl in self.site_langs}, "version": version,
                            "versions": [version] if version else [], "pages": page_counts, "fetched_at": _now()}
        (self.cache_dir / "provenance.json").write_text(json.dumps(self._provenance, ensure_ascii=False))

    async def _sitemap(self, client: httpx.AsyncClient, sl: str) -> list[str]:
        r = await self._get(client, f"{self.sites[sl]}/{sl}/sitemap.xml")
        if r is None or r.status_code != 200:
            return []
        prefix = f"{self.sites[sl]}/{sl}/"
        out: list[str] = []
        for loc in _LOC.findall(r.text):
            if not loc.startswith(prefix):
                continue
            path = loc[len(prefix):].strip("/")
            if path.count("/") == 1 and path.split("/")[0] in self.areas and path not in out:
                out.append(path)
        return out

    async def _fetch_page(self, client: httpx.AsyncClient, sem: asyncio.Semaphore, sl: str, path: str) -> None:
        target = self.cache_dir / sl / f"{path}.md"
        meta_path = self.cache_dir / sl / f"{path}.meta.json"
        old: dict[str, Any] = {}
        if target.exists() and meta_path.exists():
            try:
                old = json.loads(meta_path.read_text())
            except json.JSONDecodeError:
                old = {}
        extra = {"If-None-Match": old["etag"]} if old.get("etag") else {}
        async with sem:
            r = await self._get(client, f"{self.sites[sl]}/{sl}/md/{path}.md", extra)
        if r is not None and r.status_code == 304:
            self.report.cached += 1
            return
        if r is None or r.status_code != 200 or "markdown" not in r.headers.get("content-type", ""):
            self.report.skipped.append(f"{sl}/{path} ({r.status_code if r is not None else 'error'})")
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(r.text, encoding="utf-8")
        meta_path.write_text(json.dumps({"etag": r.headers.get("etag"), "last_modified": r.headers.get("last-modified"),
                                         "fetched_at": _now()}))
        self.report.fetched += 1

    async def _get(self, client: httpx.AsyncClient, url: str, headers: dict[str, str] | None = None) -> httpx.Response | None:
        delay = 1.0
        for attempt in range(self.defaults.retries + 1):
            try:
                r = await client.get(url, headers=headers)
                if r.status_code in (429, 500, 502, 503, 504):
                    raise httpx.HTTPStatusError("retryable", request=r.request, response=r)
                return r
            except httpx.HTTPError as exc:
                if attempt >= self.defaults.retries:
                    log.warning("giving up on %s: %s", url, exc)
                    return None
                await asyncio.sleep(delay)
                delay *= 2
        return None

    # ----------------------------------------------------------- sidebar
    async def _sidebar(self, client: httpx.AsyncClient, sl: str) -> dict[str, dict[str, Any]]:
        """page path -> {"crumb": [category labels], "parent": page path | None, "order": int}."""
        site = self.sites[sl]
        home = await self._get(client, f"{site}/{sl}/manual/README")
        if home is None or home.status_code != 200:
            raise RuntimeError("no manual/README page")
        scripts = {("runtime" if "runtime~main" in s else "main"): s for s in _SCRIPT.findall(home.text)}
        if set(scripts) != {"runtime", "main"}:
            raise RuntimeError("bundle scripts not found")
        main_js = (await self._get(client, _abs(site, scripts["main"]))).text  # type: ignore[union-attr]
        runtime_js = (await self._get(client, _abs(site, scripts["runtime"]))).text  # type: ignore[union-attr]
        base = _abs(site, scripts["main"]).rsplit("/", 1)[0]
        out: dict[str, dict[str, Any]] = {}
        order = 0
        for area in self.areas:
            m = re.search(r'\b\w+\.e\("(\d+)"\)[^\]]*?"@generated/docusaurus-plugin-content-docs/' + re.escape(area)
                          + r'/p/' + re.escape(sl) + r'-' + re.escape(area) + r'-[0-9a-f]+\.json"', main_js)
            if not m:
                raise RuntimeError(f"no sidebar chunk for {area}")
            chunk = m.group(1)
            maps = re.findall(r'[{,]' + chunk + r':"([0-9a-f]+)"', runtime_js)
            if not maps:
                raise RuntimeError(f"chunk {chunk} not in runtime map")
            r = None
            # webpack names chunks "<name>.<hash>.js" (two maps) or "<id>.<hash>.js" (one map)
            for name, digest in ([(maps[0], maps[1])] if len(maps) > 1 else []) + [(chunk, maps[-1])]:
                r = await self._get(client, f"{base}/{name}.{digest}.js")
                if r is not None and r.status_code == 200 and "javascript" in r.headers.get("content-type", ""):
                    break
                r = None
            if r is None:
                raise RuntimeError(f"sidebar chunk {chunk} not downloadable")
            data = _parse_json_chunk(r.text)
            for items in (data.get("version", {}).get("docsSidebars") or {}).values():
                order = _walk_sidebar(items, area, sl, [], None, out, order)
        return out

    # --------------------------------------------------------- documents
    def _load_provenance(self) -> None:
        p = self.cache_dir / "provenance.json"
        self._provenance = json.loads(p.read_text()) if p.exists() else {}
        self._provenance["fetched_at"] = None

    def documents(self) -> Iterator[Document]:
        if not self._provenance:
            self._load_provenance()
        version = self._provenance.get("version")
        pages: dict[str, list[str]] = {}
        stamps: dict[str, dict[str, int | None]] = {}
        for sl in self.site_langs:
            pj = self.cache_dir / sl / "pages.json"
            if not pj.exists():
                continue
            pages[sl] = json.loads(pj.read_text())
            stamps[sl] = {p: _last_modified_ms(self.cache_dir / sl / f"{p}.meta.json") for p in pages[sl]}
        bodies: dict[tuple[str, str], tuple[dict[str, Any], str]] = {}
        for sl, plist in pages.items():
            for p in plist:
                f = self.cache_dir / sl / f"{p}.md"
                if f.exists():
                    fm, body = split_frontmatter(f.read_text(encoding="utf-8"))
                    bodies[(sl, p)] = (fm, body.strip())
        # A "translation" whose body is a verbatim copy of the zh page is a placeholder, not a translation.
        # (Script-based language detection is not usable here: English pages quote a lot of Chinese UI text.)
        untranslated = {(sl, p) for (sl, p), (_, body) in bodies.items()
                        if sl != "zh" and body and body == bodies.get(("zh", p), ({}, None))[1]}

        for sl, plist in pages.items():
            lang = LANG_MAP[sl]
            sj = self.cache_dir / sl / "sidebar.json"
            sidebar: dict[str, dict[str, Any]] = json.loads(sj.read_text()) if sj.exists() else {}
            for p in plist:
                if (sl, p) not in bodies or (sl, p) in untranslated:
                    continue  # an untranslated placeholder: the zh-CN page stands in (status "missing")
                fm, body = bodies[(sl, p)]
                area, code = p.split("/", 1)
                title = (fm.get("title") or code).strip()
                if not body:
                    body = f"# {title}\n\n_(This page is a section index; see its child pages.)_"
                elif not body.lstrip().startswith("#"):
                    body = f"# {title}\n\n{body}"
                nav = sidebar.get(p) or {}
                parent = nav.get("parent")
                crumb = list(nav.get("crumb") or []) or [AREA_TITLES.get(area, area)]
                # Many page titles are generic ("Advanced guide", "Release notes"); qualify them with the sidebar
                # parent so the title says which SDK / feature it belongs to.
                if nav.get("crumb") and crumb[-1].lower() not in title.lower():
                    title = f"{crumb[-1]} - {title}"
                meta: dict[str, Any] = {"area": area, "order": nav.get("order"), "freshness_basis": "http-last-modified"}
                meta.update(self._translation_meta(sl, p, pages, stamps, untranslated))
                yield Document(
                    doc_id=make_doc_id(self.name, lang, code), source=self.name, lang=lang,
                    version=version if area == "manual" else None, title=title, body_md=body + "\n",
                    breadcrumb=crumb, url=fm.get("url") or f"{self.sites[sl]}/{sl}/{p}",
                    updated_at=stamps.get(sl, {}).get(p), tags=[crumb[0], "docs", area],
                    code=code, parent_id=make_doc_id(self.name, lang, parent.split("/", 1)[1]) if parent and parent != p else None,
                    meta=meta,
                )

    def _translation_meta(self, sl: str, p: str, pages: dict[str, list[str]], stamps: dict[str, dict[str, int | None]],
                          untranslated: set[tuple[str, str]]) -> dict[str, Any]:
        """zh pages carry a per-language status table; translated pages point back at the authoritative zh page."""
        code = p.split("/", 1)[1]
        zh_ts = stamps.get("zh", {}).get(p)
        if sl == "zh":
            status: dict[str, str] = {}
            for other in self.site_langs:
                if other == "zh":
                    continue
                if p not in stamps.get(other, {}) or (other, p) in untranslated:
                    status[LANG_MAP[other]] = "missing"
                else:
                    status[LANG_MAP[other]] = _status(zh_ts, stamps[other][p])
            return {"translation_status": status, "authoritative": True}
        if p not in stamps.get("zh", {}):
            return {"translation": "no zh-CN source", "authoritative": False}
        days = _stale_days(zh_ts, stamps[sl].get(p))
        st = "current" if days == 0 else f"stale by {days} days"
        return {"translation": st, "authoritative": False, "stale_by_days": days,
                "authoritative_doc_id": make_doc_id(self.name, SOURCE_LANG, code), "zh_updated_at": zh_ts}


# ---------------------------------------------------------------- helpers
def _walk_sidebar(items: list[dict[str, Any]], area: str, sl: str, crumb: list[str], parent: str | None,
                  out: dict[str, dict[str, Any]], order: int) -> int:
    prefix = f"/{sl}/{area}/"
    for it in items:
        href = it.get("href") or ""
        page = f"{area}/{href[len(prefix):].strip('/')}" if href.startswith(prefix) else None
        if page and page not in out:
            out[page] = {"crumb": list(crumb), "parent": parent, "order": order}
            order += 1
        if it.get("type") == "category":
            label = (it.get("label") or "").strip()
            order = _walk_sidebar(it.get("items") or [], area, sl, [*crumb, label] if label else list(crumb),
                                  page or parent, out, order)
    return order


def _parse_json_chunk(js: str) -> dict[str, Any]:
    """Docusaurus emits `JSON.parse('<json>')` inside a webpack chunk; undo the JS string-literal escaping."""
    m = re.search(r"JSON\.parse\('(.*)'\)\s*\}", js, re.DOTALL)
    if not m:
        raise RuntimeError("no JSON.parse payload")
    return json.loads(json.loads(f'"{_JS_ESCAPE.sub(_js_to_json_escape, m.group(1))}"'))


# one pass over a single-quoted JS string literal: escapes (incl. \xHH and \') and bare double quotes
_JS_ESCAPE = re.compile(r'\\(x[0-9a-fA-F]{2}|.)|"', re.DOTALL)


def _js_to_json_escape(m: re.Match[str]) -> str:
    """Rewrite one JS escape (or a bare double quote) as its JSON-string equivalent."""
    e = m.group(1)
    if e is None:
        return '\\"'
    if len(e) == 3:  # xHH
        return "\\u00" + e[1:]
    if e == "'":
        return "'"
    if e in "\n\r":  # line continuation
        return ""
    if e in 'bfnrtu"\\/':
        return "\\" + e
    return e  # JS drops the backslash of an unknown escape


def _abs(site: str, src: str) -> str:
    return src if src.startswith("http") else f"{site}{src}"


def _last_modified_ms(meta_path: Path) -> int | None:
    try:
        lm = json.loads(meta_path.read_text()).get("last_modified")
        return int(email.utils.parsedate_to_datetime(lm).timestamp() * 1000) if lm else None
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return None


def _stale_days(zh_ts: int | None, other_ts: int | None) -> int:
    if not zh_ts or not other_ts or zh_ts - other_ts <= STALE_AFTER_MS:
        return 0
    return max(1, round((zh_ts - other_ts) / _DAY_MS))


def _status(zh_ts: int | None, other_ts: int | None) -> str:
    d = _stale_days(zh_ts, other_ts)
    return "current" if d == 0 else f"stale by {d} days"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
