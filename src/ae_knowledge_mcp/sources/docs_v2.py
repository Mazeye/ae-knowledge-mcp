"""docs-v2.thinkingdata.io crawler: branch.json -> {version}/{lan}.json -> {version}/{wikiToken}/index.json"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx

from ..model import Document, make_doc_id
from ..render.lark_blocks import render_page
from .base import FetchReport, Source

log = logging.getLogger(__name__)

_FEISHU_WIKI = re.compile(r"https?://[\w.-]*feishu\.cn/wiki/([A-Za-z0-9]+)")


class DocsV2Source(Source):
    def __init__(self, *a: Any, **kw: Any):
        super().__init__(*a, **kw)
        self.base_url = (self.cfg.base_url or "https://docs-v2.thinkingdata.io/te-doc").rstrip("/")
        self.page_url = self.cfg.page_url or "https://docs-v2.thinkingdata.io/?code={code}&lan={lan}&version={version}"
        self.langs = self.cfg.langs or ["zh-CN", "en-US", "ja-JP", "ko-KR"]
        self.versions = self.cfg.versions or ["latest"]

    # ------------------------------------------------------------- fetch
    def fetch(self) -> FetchReport:
        if self.offline:
            self.report.notes["offline"] = True
            self._load_provenance_from_cache()
            return self.report
        asyncio.run(self._fetch_async())
        return self.report

    async def _fetch_async(self) -> None:
        headers = {"User-Agent": self.defaults.user_agent, "Accept": "application/json"}
        limits = httpx.Limits(max_connections=self.defaults.concurrency)
        async with httpx.AsyncClient(timeout=self.defaults.timeout_s, headers=headers, limits=limits) as client:
            branch = await self._get_json(client, f"{self.base_url}/branch.json")
            (self.cache_dir / "branch.json").write_text(json.dumps(branch, ensure_ascii=False))
            versions = self._resolve_versions(branch)
            self._provenance = {"base_url": self.base_url, "versions": versions, "langs": self.langs, "fetched_at": _now()}
            sem = asyncio.Semaphore(self.defaults.concurrency)
            for version in versions:
                for lan in self.langs:
                    catalog = await self._get_json(client, f"{self.base_url}/{version}/{lan}.json")
                    if not isinstance(catalog, list):
                        self.report.skipped.append(f"catalog {version}/{lan}")
                        continue
                    vdir = self.cache_dir / version / lan
                    vdir.mkdir(parents=True, exist_ok=True)
                    (vdir / "catalog.json").write_text(json.dumps(catalog, ensure_ascii=False))
                    tasks = [self._fetch_page(client, sem, version, lan, e, vdir) for e in catalog if e.get("wikiToken")]
                    await asyncio.gather(*tasks)
                    log.info("docs-v2 %s/%s: %d pages (fetched %d, cached %d, skipped %d)", version, lan, len(catalog),
                             self.report.fetched, self.report.cached, len(self.report.skipped))

    def _resolve_versions(self, branch: Any) -> list[str]:
        names = [b.get("name") for b in branch if isinstance(b, dict)]
        latest = next((b["name"] for b in branch if isinstance(b, dict) and b.get("latest")), names[0] if names else "6.1")
        out = []
        for v in self.versions:
            v = str(v)
            v = latest if v == "latest" else v.lstrip("v")
            if v in names and v not in out:
                out.append(v)
        return out or [latest]

    async def _fetch_page(self, client: httpx.AsyncClient, sem: asyncio.Semaphore, version: str, lan: str,
                          entry: dict[str, Any], vdir: Path) -> None:
        token = entry["wikiToken"]
        target = vdir / f"{token}.json"
        meta_path = vdir / f"{token}.meta.json"
        if target.exists() and meta_path.exists():
            try:
                old = json.loads(meta_path.read_text())
                if old.get("updateTime") == entry.get("updateTime"):
                    self.report.cached += 1
                    return
            except json.JSONDecodeError:
                pass
        async with sem:
            data = await self._get_json(client, f"{self.base_url}/{version}/{token}/index.json", allow_missing=True)
        if not isinstance(data, list):
            self.report.skipped.append(f"{version}/{lan}/{token} ({entry.get('code') or entry.get('name')})")
            return
        target.write_text(json.dumps(data, ensure_ascii=False))
        meta_path.write_text(json.dumps({"updateTime": entry.get("updateTime"), "fetched_at": _now()}))
        self.report.fetched += 1

    async def _get_json(self, client: httpx.AsyncClient, url: str, allow_missing: bool = False) -> Any:
        delay = 1.0
        for attempt in range(self.defaults.retries + 1):
            try:
                r = await client.get(url)
                if r.status_code == 404:
                    if allow_missing:
                        return None
                    raise RuntimeError(f"404 for {url}")
                if r.status_code in (429, 500, 502, 503, 504):
                    raise httpx.HTTPStatusError("retryable", request=r.request, response=r)
                r.raise_for_status()
                text = r.text.lstrip()
                if not text or text[0] == "<":
                    return None  # HTML stub
                return json.loads(text)
            except (httpx.HTTPError, json.JSONDecodeError) as exc:
                if attempt >= self.defaults.retries:
                    log.warning("giving up on %s: %s", url, exc)
                    return None
                await asyncio.sleep(delay)
                delay *= 2
        return None

    def _load_provenance_from_cache(self) -> None:
        bp = self.cache_dir / "branch.json"
        if bp.exists():
            versions = self._resolve_versions(json.loads(bp.read_text()))
        else:
            versions = sorted(p.name for p in self.cache_dir.iterdir() if p.is_dir()) if self.cache_dir.exists() else []
        self._provenance = {"base_url": self.base_url, "versions": versions, "langs": self.langs, "fetched_at": None}

    # --------------------------------------------------------- documents
    def documents(self) -> Iterator[Document]:
        if not self.cache_dir.exists():
            return
        wanted_versions = self._provenance.get("versions") or [v.lstrip("v") for v in self.versions if v != "latest"]
        for vdir in sorted(p for p in self.cache_dir.iterdir() if p.is_dir()):
            version = vdir.name
            if wanted_versions and version not in wanted_versions:
                continue
            catalogs: dict[str, list[dict[str, Any]]] = {}
            for ldir in sorted(p for p in vdir.iterdir() if p.is_dir()):
                lan = ldir.name
                if lan not in self.langs:
                    continue
                cat_path = ldir / "catalog.json"
                if cat_path.exists():
                    catalogs[lan] = json.loads(cat_path.read_text())
            # zh-CN is the single source of truth; every other language is a translated mirror of it.
            by_lang_code: dict[str, dict[str, dict[str, Any]]] = {
                lan: {e["code"]: e for e in cat if e.get("code") and e.get("wikiToken")} for lan, cat in catalogs.items()
            }
            for lan, catalog in catalogs.items():
                yield from self._documents_for(version, lan, catalog, vdir / lan, by_lang_code)

    def _documents_for(self, version: str, lan: str, catalog: list[dict[str, Any]], ldir: Path,
                       by_lang_code: dict[str, dict[str, dict[str, Any]]] | None = None) -> Iterator[Document]:
        by_lang_code = by_lang_code or {}
        by_token = {e["wikiToken"]: e for e in catalog if e.get("wikiToken")}
        order = {e["wikiToken"]: i for i, e in enumerate(catalog) if e.get("wikiToken")}
        # doc ids: code unless empty/duplicate -> wikiToken
        seen_codes: set[str] = set()
        key_of: dict[str, str] = {}
        for e in catalog:
            tok = e.get("wikiToken")
            if not tok:
                continue
            code = (e.get("code") or "").strip()
            if code and code not in seen_codes:
                seen_codes.add(code)
                key_of[tok] = code
            else:
                key_of[tok] = tok
        token_to_url = {tok: self._page_url(by_token[tok], lan, version) for tok in by_token}

        def rewrite(url: str) -> str:
            m = _FEISHU_WIKI.search(url)
            if m and m.group(1) in token_to_url:
                return token_to_url[m.group(1)]
            return url

        for e in catalog:
            tok = e.get("wikiToken")
            if not tok:
                continue
            page_path = ldir / f"{tok}.json"
            if not page_path.exists():
                continue
            try:
                blocks = json.loads(page_path.read_text())
            except json.JSONDecodeError:
                continue
            body = render_page(blocks, link_rewriter=rewrite)
            crumb = self._breadcrumb(e, by_token)
            parent_tok = e.get("parentWikiToken")
            parent_id = make_doc_id(self.name, lan, key_of[parent_tok]) if parent_tok in by_token else None
            title = (e.get("name") or key_of[tok]).strip()
            if not body.strip():
                body = f"# {title}\n\n_(This page is a section index; see its child pages.)_\n"
            top = crumb[0] if crumb else title
            meta: dict[str, Any] = {"wikiToken": tok, "id": e.get("id"), "order": order.get(tok), "type": e.get("type")}
            meta.update(self._translation_meta(lan, e, by_lang_code))
            yield Document(
                doc_id=make_doc_id(self.name, lan, key_of[tok]),
                source=self.name, lang=lan, version=version, title=title, body_md=body,
                breadcrumb=crumb, url=token_to_url[tok], updated_at=e.get("updateTime"),
                tags=[top, "docs"], code=(e.get("code") or None), parent_id=parent_id, meta=meta,
            )

    def _translation_meta(self, lan: str, e: dict[str, Any], by_lang_code: dict[str, dict[str, dict[str, Any]]]) -> dict[str, Any]:
        """zh-CN pages carry a translation-status table; translated pages point back at the authoritative zh page."""
        code = (e.get("code") or "").strip()
        if not code or not by_lang_code:
            return {}
        zh = by_lang_code.get(SOURCE_LANG, {}).get(code)
        if lan == SOURCE_LANG:
            status: dict[str, str] = {}
            for other, table in sorted(by_lang_code.items()):
                if other == SOURCE_LANG:
                    continue
                status[other] = _status(e.get("updateTime"), (table.get(code) or {}).get("updateTime")) if code in table else "missing"
            return {"translation_status": status, "authoritative": True}
        if zh is None:
            return {"translation": "no zh-CN source", "authoritative": False}
        st = _status(zh.get("updateTime"), e.get("updateTime"))
        return {
            "translation": st, "authoritative": False, "stale_by_days": _stale_days(zh.get("updateTime"), e.get("updateTime")),
            "authoritative_doc_id": make_doc_id(self.name, SOURCE_LANG, code), "zh_updated_at": zh.get("updateTime"),
        }

    def _page_url(self, e: dict[str, Any], lan: str, version: str) -> str:
        code = (e.get("code") or "").strip()
        if code:
            return self.page_url.format(code=code, lan=lan, version=version)
        return self.page_url.format(code="", lan=lan, version=version) + f"&wikiToken={e.get('wikiToken')}"

    @staticmethod
    def _breadcrumb(e: dict[str, Any], by_token: dict[str, dict[str, Any]]) -> list[str]:
        crumb: list[str] = []
        cur = e.get("parentWikiToken")
        guard = 0
        while cur in by_token and guard < 20:
            crumb.append((by_token[cur].get("name") or "").strip())
            cur = by_token[cur].get("parentWikiToken")
            guard += 1
        return [c for c in reversed(crumb) if c]


SOURCE_LANG = "zh-CN"
_DAY_MS = 86_400_000


def _stale_days(zh_ts: int | None, other_ts: int | None) -> int:
    if not zh_ts or not other_ts or other_ts >= zh_ts:
        return 0
    return max(1, round((zh_ts - other_ts) / _DAY_MS))


def _status(zh_ts: int | None, other_ts: int | None) -> str:
    d = _stale_days(zh_ts, other_ts)
    return "current" if d == 0 else f"stale by {d} days"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
