"""Third-party MIT knowledge: wdd817/thinkingdata-mcp endpoint catalog + npm thinkingai-*-mcp knowledge modules."""

from __future__ import annotations

import io
import json
import logging
import re
import shutil
import subprocess
import tarfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from ..model import Document, detect_lang, make_doc_id
from ..render.md_clean import clean_markdown
from ..render.obj_md import obj_to_markdown
from .base import FetchReport, Source
from .gitutil import ensure_repo

log = logging.getLogger(__name__)

_ENDPOINT = re.compile(
    r"\{\s*name:\s*\"(?P<name>[^\"]+)\",\s*title:\s*\"(?P<title>[^\"]*)\",\s*category:\s*\"(?P<category>[^\"]*)\",\s*"
    r"method:\s*\"(?P<method>\w+)\",\s*path:\s*\"(?P<path>[^\"]+)\"(?:,\s*contentType:\s*\"(?P<ct>[^\"]*)\")?"
    r"(?:,\s*description:\s*\"(?P<desc>(?:[^\"\\]|\\.)*)\")?(?:,\s*docUrl:\s*`(?P<doc>[^`]*)`)?",
    re.DOTALL,
)


class ThirdPartyMcpSource(Source):
    def __init__(self, *a: Any, **kw: Any):
        super().__init__(*a, **kw)
        self.repo_dir = self.cache_dir / "repo"
        self.npm_dir = self.cache_dir / "npm"
        self.sha: str | None = None

    # ------------------------------------------------------------------ fetch
    def fetch(self) -> FetchReport:
        prov: dict[str, Any] = {"fetched_at": None if self.offline else time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        if self.cfg.repo:
            self.sha = ensure_repo(self.cfg.repo.url, self.cfg.repo.ref, self.repo_dir, offline=self.offline)
            prov["repo"] = {"url": self.cfg.repo.url, "ref": self.cfg.repo.ref, "commit": self.sha}
        self.npm_dir.mkdir(parents=True, exist_ok=True)
        prov["npm"] = []
        for pkg in self.cfg.npm:
            dest = self.npm_dir / f"{pkg.name}@{pkg.version}"
            if not dest.exists() and not self.offline:
                self._fetch_npm(pkg.name, pkg.version, dest)
            if dest.exists():
                dumped = self._dump_js_knowledge(dest)
                prov["npm"].append({"name": pkg.name, "version": pkg.version, "knowledge_modules": dumped,
                                    "url": f"https://www.npmjs.com/package/{pkg.name}/v/{pkg.version}"})
        self._provenance = prov
        return self.report

    def _fetch_npm(self, name: str, version: str, dest: Path) -> None:
        with self.http() as client:
            meta = client.get(f"https://registry.npmjs.org/{name}/{version}")
            meta.raise_for_status()
            tarball = meta.json()["dist"]["tarball"]
            log.info("downloading %s", tarball)
            data = client.get(tarball).content
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tf:
            safe = [m for m in tf.getmembers() if m.name.startswith("package/") and ".." not in m.name]
            tf.extractall(dest, members=safe, filter="data")
        self.report.fetched += 1

    def _dump_js_knowledge(self, pkg_dir: Path) -> list[str]:
        """Run node to JSON.stringify exports of src/knowledge/*.js -> knowledge.json (cached)."""
        out_path = pkg_dir / "knowledge.json"
        files = sorted((pkg_dir / "package" / "src" / "knowledge").glob("*.js")) if (pkg_dir / "package" / "src" / "knowledge").exists() else []
        if not files:
            files = sorted(p for p in (pkg_dir / "package").rglob("*.js") if "knowledge" in p.parts and "node_modules" not in p.parts)
        if out_path.exists() or not files:
            return [f.stem for f in files]
        node = shutil.which("node")
        script = Path(__file__).resolve().parents[3] / "scripts" / "dump_js_exports.mjs"
        if not node or not script.exists():
            log.warning("node or dump script missing; skipping JS knowledge in %s", pkg_dir)
            return []
        try:
            r = subprocess.run([node, str(script), *map(str, files)], check=True, capture_output=True, text=True, timeout=120)
            out_path.write_text(r.stdout)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            log.warning("node dump failed for %s: %s", pkg_dir, getattr(exc, "stderr", exc))
        return [f.stem for f in files]

    # -------------------------------------------------------------- documents
    def documents(self) -> Iterator[Document]:
        yield from self._repo_documents()
        yield from self._npm_documents()

    def _repo_documents(self) -> Iterator[Document]:
        if not self.repo_dir.exists():
            return
        base = self.cfg.repo.url.removesuffix(".git") if self.cfg.repo else ""
        ref = self.sha or (self.cfg.repo.ref if self.cfg.repo else "main")
        catalog = self.repo_dir / "src" / "catalog.ts"
        if catalog.exists():
            text = catalog.read_text(encoding="utf-8", errors="replace")
            by_cat: dict[str, list[dict[str, str]]] = {}
            for m in _ENDPOINT.finditer(text):
                by_cat.setdefault(m.group("category") or "misc", []).append(m.groupdict())
            for cat, rows in by_cat.items():
                lines = [f"# TE Open API endpoints: {cat}", "", f"Source: unofficial catalog from {base} (MIT).", "",
                         "| name | method | path | title | description |", "| --- | --- | --- | --- | --- |"]
                for r in rows:
                    desc = (r.get("desc") or "").replace("\\\"", '"').replace("|", "\\|")
                    lines.append(f"| {r['name']} | {r['method']} | `{r['path']}` | {r['title']} | {desc} |")
                yield Document(
                    doc_id=make_doc_id(self.name, "en-US", f"thinkingdata-mcp/openapi/{cat}"), source=self.name, lang="en-US",
                    version=ref[:12], title=f"TE Open API: {cat} endpoints", body_md="\n".join(lines) + "\n",
                    breadcrumb=["thinkingdata-mcp", "Open API"], url=f"{base}/blob/{ref}/src/catalog.ts",
                    tags=["tp-mcp", "open-api", cat], meta={"endpoints": len(rows)},
                )
        for rel in ("docs/endpoints.md", "README.md"):
            p = self.repo_dir / rel
            if p.exists():
                body = clean_markdown(p.read_text(encoding="utf-8", errors="replace"))
                title = _first_heading(body) or rel
                yield Document(
                    doc_id=make_doc_id(self.name, detect_lang(body), f"thinkingdata-mcp/{rel}"), source=self.name,
                    lang=detect_lang(body), version=ref[:12], title=f"thinkingdata-mcp: {title}", body_md=body,
                    breadcrumb=["thinkingdata-mcp"], url=f"{base}/blob/{ref}/{rel}", tags=["tp-mcp", "open-api"],
                )

    def _npm_documents(self) -> Iterator[Document]:
        if not self.npm_dir.exists():
            return
        for pkg_dir in sorted(self.npm_dir.iterdir()):
            kj = pkg_dir / "knowledge.json"
            if not kj.exists():
                continue
            name, _, version = pkg_dir.name.rpartition("@")
            family = "taxonomy" if "taxonomy" in name else "analytics" if "analytics" in name else name
            try:
                data = json.loads(kj.read_text())
            except json.JSONDecodeError:
                continue
            for file, exports in data.items():
                if not isinstance(exports, dict) or "__error" in exports:
                    continue
                module = Path(file).stem
                if not exports:
                    continue
                payload = exports if len(exports) > 1 else next(iter(exports.values()))
                title = f"{name}: {module.replace('-', ' ')}"
                body = obj_to_markdown(payload, title)
                yield Document(
                    doc_id=make_doc_id(self.name, "ko-KR", f"{name}/{module}"), source=self.name, lang=detect_lang(body, "ko-KR"),
                    version=version, title=title, body_md=body, breadcrumb=[name, "knowledge"],
                    url=f"https://www.npmjs.com/package/{name}/v/{version}", tags=["tp-mcp", family, module],
                    meta={"npm": name, "module": module},
                )


def _first_heading(md: str) -> str | None:
    m = re.search(r"^#\s+(.+?)\s*$", md, re.MULTILINE)
    return m.group(1).strip() if m else None
