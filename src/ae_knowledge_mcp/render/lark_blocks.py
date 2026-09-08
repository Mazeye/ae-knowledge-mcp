"""Render a Lark/Feishu docx block list (as served by docs-v2 `index.json`) to Markdown.

Block types (Lark Docx API):
  1 page, 2 text, 3..11 heading1..9, 12 bullet, 13 ordered, 14 code, 15 quote, 17 todo,
  19 callout, 22 divider, 23 file, 24 grid, 25 grid_column, 27 image, 31 table, 32 table_cell,
  33 view, 34 quote_container. Unknown types render their children and never raise.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote

HEADING_TYPES = {bt: bt - 2 for bt in range(3, 12)}  # 3 -> h1 ... 11 -> h9
BLOCK_KEY = {
    2: "text", 12: "bullet", 13: "ordered", 14: "code", 15: "quote", 17: "todo", 19: "callout",
}

LinkRewriter = Callable[[str], str]


@dataclass
class RenderCtx:
    by_id: dict[str, dict[str, Any]]
    link_rewriter: LinkRewriter | None = None
    warnings: list[str] = field(default_factory=list)


def render_page(blocks: list[dict[str, Any]], link_rewriter: LinkRewriter | None = None) -> str:
    """Render the whole page. The page block (type 1) is the root; fall back to top-level order."""
    by_id = {b["block_id"]: b for b in blocks if isinstance(b, dict) and "block_id" in b}
    ctx = RenderCtx(by_id=by_id, link_rewriter=link_rewriter)
    page = next((b for b in blocks if b.get("block_type") == 1), None)
    if page is not None:
        lines = _render_children(page, ctx, depth=0)
    else:
        lines = []
        for b in blocks:
            if b.get("parent_id") in by_id:
                continue
            lines.extend(render_block(b, ctx, depth=0))
    return _tidy("\n".join(lines))


def render_block(b: dict[str, Any], ctx: RenderCtx, depth: int) -> list[str]:
    bt = b.get("block_type")
    if bt in HEADING_TYPES:
        level = min(HEADING_TYPES[bt], 6)
        text = render_elements(_elements(b, f"heading{HEADING_TYPES[bt]}"), ctx).replace("**", "")
        return ["", "#" * level + " " + text.strip(), ""] if text.strip() else []
    if bt == 2:
        text = render_elements(_elements(b, "text"), ctx)
        out = [text] if text.strip() else [""]
        out += _render_children(b, ctx, depth + 1)
        return out
    if bt == 12:
        return _render_list_item(b, ctx, depth, "- ")
    if bt == 13:
        seq = str(b.get("ordered", {}).get("style", {}).get("sequence") or "1")
        marker = f"{seq}. " if seq.isdigit() else "1. "
        return _render_list_item(b, ctx, depth, marker)
    if bt == 17:
        done = bool(b.get("todo", {}).get("style", {}).get("done"))
        return _render_list_item(b, ctx, depth, "- [x] " if done else "- [ ] ")
    if bt == 14:
        return _render_code(b, ctx)
    if bt in (15, 34, 19):
        inner = _render_children(b, ctx, depth) if bt != 15 else [render_elements(_elements(b, "quote"), ctx)]
        if bt == 19:
            inner = [render_elements(_elements(b, "callout"), ctx)] + inner
        quoted = [("> " + ln) if ln.strip() else ">" for ln in _tidy("\n".join(inner)).split("\n")]
        return ["", *quoted, ""]
    if bt == 22:
        return ["", "---", ""]
    if bt == 27:
        img = b.get("image", {})
        token = img.get("token", "")
        return ["", f"![image](lark://{token})", ""]
    if bt == 23:
        f = b.get("file", {})
        return [f"[file: {f.get('name', f.get('token', 'attachment'))}]"]
    if bt == 31:
        return _render_table(b, ctx)
    if bt == 32:
        return _render_children(b, ctx, depth)
    if bt in (24, 25, 33, 1):
        return _render_children(b, ctx, depth)
    # unknown: try to find an elements payload, then children
    out: list[str] = []
    for val in b.values():
        if isinstance(val, dict) and "elements" in val:
            text = render_elements(val["elements"], ctx)
            if text.strip():
                out.append(text)
            break
    out += _render_children(b, ctx, depth)
    if bt is not None and not out:
        ctx.warnings.append(f"unrendered block_type={bt}")
    return out


def render_elements(elements: list[dict[str, Any]], ctx: RenderCtx | None = None) -> str:
    parts: list[str] = []
    for el in _merge_runs(elements or []):
        if "text_run" in el:
            parts.append(_render_text_run(el["text_run"], ctx))
        elif "mention_doc" in el:
            md = el["mention_doc"]
            title = md.get("title") or "doc"
            url = _clean_url(md.get("url") or "", ctx)
            parts.append(f"[{title}]({url})" if url else title)
        elif "mention_user" in el:
            parts.append("@user")
        elif "equation" in el:
            parts.append(f"$`{el['equation'].get('content', '').strip()}`$")
        elif "inline_block" in el or "reminder" in el:
            continue
        else:
            # best effort: any nested 'content'
            content = _find_content(el)
            if content:
                parts.append(content)
    return "".join(parts)


# ---------------------------------------------------------------- helpers


def _merge_runs(elements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge consecutive text_run elements that share the same style (avoids **a****b**)."""
    out: list[dict[str, Any]] = []
    for el in elements:
        if "text_run" in el and out and "text_run" in out[-1]:
            prev = out[-1]["text_run"]
            cur = el["text_run"]
            if (prev.get("text_element_style") or {}) == (cur.get("text_element_style") or {}):
                out[-1] = {"text_run": {**prev, "content": prev.get("content", "") + cur.get("content", "")}}
                continue
        out.append(el)
    return out


def _elements(b: dict[str, Any], key: str) -> list[dict[str, Any]]:
    node = b.get(key)
    if isinstance(node, dict):
        return node.get("elements", []) or []
    return []


def _render_children(b: dict[str, Any], ctx: RenderCtx, depth: int) -> list[str]:
    out: list[str] = []
    for cid in b.get("children", []) or []:
        child = ctx.by_id.get(cid)
        if child is None:
            continue
        out.extend(render_block(child, ctx, depth))
    return out


def _render_list_item(b: dict[str, Any], ctx: RenderCtx, depth: int, marker: str) -> list[str]:
    key = BLOCK_KEY.get(b.get("block_type"), "bullet")
    text = render_elements(_elements(b, key), ctx)
    indent = "  " * depth
    out = [f"{indent}{marker}{text.strip()}"]
    children = _render_children(b, ctx, depth + 1)
    for ln in children:
        out.append(("  " + ln) if ln.strip() and not ln.startswith("  " * (depth + 1)) else ln)
    return out


def _render_code(b: dict[str, Any], ctx: RenderCtx) -> list[str]:
    from .lark_lang import fence_tag

    code = b.get("code", {})
    body = "".join(el.get("text_run", {}).get("content", "") for el in code.get("elements", []) or [])
    body = body.rstrip("\n")
    lang = fence_tag(code.get("style", {}).get("language"))
    fence = "````" if "```" in body else "```"
    return ["", f"{fence}{lang}", body, fence, ""]


def _cell_text(cell: dict[str, Any], ctx: RenderCtx) -> str:
    lines = [ln for ln in _render_children(cell, ctx, depth=0)]
    text = "<br>".join(ln.strip() for ln in _tidy("\n".join(lines)).split("\n") if ln.strip())
    return text.replace("|", "\\|")


def _render_table(b: dict[str, Any], ctx: RenderCtx) -> list[str]:
    table = b.get("table", {})
    prop = table.get("property", {}) or {}
    cells = b.get("children") or table.get("cells") or []
    ncols = int(prop.get("column_size") or 0)
    if ncols <= 0:
        ncols = max(1, len(cells))
    merge = prop.get("merge_info") or []
    texts: list[str] = []
    for i, cid in enumerate(cells):
        cell = ctx.by_id.get(cid)
        txt = _cell_text(cell, ctx) if cell else ""
        if i < len(merge):
            m = merge[i]
            if (m.get("row_span", 1) == 0) or (m.get("col_span", 1) == 0):
                txt = ""  # covered by a merged neighbour
        texts.append(txt)
    rows = [texts[i : i + ncols] for i in range(0, len(texts), ncols)]
    if not rows:
        return []
    rows = [r + [""] * (ncols - len(r)) for r in rows]
    header = rows[0]
    out = ["", "| " + " | ".join(header) + " |", "|" + " --- |" * ncols]
    for r in rows[1:]:
        out.append("| " + " | ".join(r) + " |")
    out.append("")
    return out


def _clean_url(url: str, ctx: RenderCtx | None) -> str:
    if not url:
        return ""
    if "%3A%2F%2F" in url or "%2F" in url:
        url = unquote(url)
    if ctx and ctx.link_rewriter:
        url = ctx.link_rewriter(url)
    return url


def _render_text_run(run: dict[str, Any], ctx: RenderCtx | None) -> str:
    content: str = run.get("content", "")
    if not content:
        return ""
    style = run.get("text_element_style", {}) or {}
    link = style.get("link", {}) or {}
    stripped = content.strip()
    if not stripped:
        return content
    lead = content[: len(content) - len(content.lstrip())]
    trail = content[len(content.rstrip()):]
    txt = stripped
    if style.get("inline_code"):
        txt = f"`{txt}`"
    else:
        if style.get("bold"):
            txt = f"**{txt}**"
        if style.get("italic"):
            txt = f"*{txt}*"
        if style.get("strikethrough"):
            txt = f"~~{txt}~~"
    url = _clean_url(link.get("url", ""), ctx)
    if url:
        txt = f"[{txt}]({url})"
    return f"{lead}{txt}{trail}"


def _find_content(obj: Any) -> str:
    if isinstance(obj, dict):
        if isinstance(obj.get("content"), str):
            return obj["content"]
        for v in obj.values():
            r = _find_content(v)
            if r:
                return r
    return ""


_MULTI_BLANK = re.compile(r"\n{3,}")


def _tidy(md: str) -> str:
    md = _MULTI_BLANK.sub("\n\n", md)
    return md.strip() + "\n" if md.strip() else ""
