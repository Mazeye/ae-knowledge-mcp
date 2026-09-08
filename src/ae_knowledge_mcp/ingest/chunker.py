"""Heading-aware Markdown chunking."""

from __future__ import annotations

import re

from ..model import Chunk, Document, slugify

_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")


def _split_sections(md: str, max_level: int = 3) -> list[tuple[list[str], str]]:
    """Split into (heading_stack, body) sections. Headings deeper than max_level stay inline."""
    sections: list[tuple[list[str], list[str]]] = [([], [])]
    stack: list[tuple[int, str]] = []  # (level, title) — relative nesting, works without an H1
    in_fence = False
    fence_tok = ""
    for line in md.split("\n"):
        fm = _FENCE.match(line)
        if fm:
            tok = fm.group(1)
            if not in_fence:
                in_fence, fence_tok = True, tok
            elif tok == fence_tok:
                in_fence = False
            sections[-1][1].append(line)
            continue
        if in_fence:
            sections[-1][1].append(line)
            continue
        hm = _HEADING.match(line)
        if hm and len(hm.group(1)) <= max_level:
            level = len(hm.group(1))
            title = hm.group(2).replace("**", "").strip()
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            sections.append(([t for _, t in stack], [line]))
            continue
        sections[-1][1].append(line)
    return [(h, "\n".join(b).strip()) for h, b in sections if "\n".join(b).strip()]


def _split_long(body: str, max_chars: int) -> list[str]:
    """Split a section body at paragraph boundaries; never inside a fence; tables keep their header."""
    if len(body) <= max_chars:
        return [body]
    blocks: list[str] = []
    cur: list[str] = []
    in_fence = False
    fence_tok = ""
    for line in body.split("\n"):
        fm = _FENCE.match(line)
        if fm:
            tok = fm.group(1)
            if not in_fence:
                in_fence, fence_tok = True, tok
            elif tok == fence_tok:
                in_fence = False
        if not in_fence and not line.strip() and cur:
            blocks.append("\n".join(cur))
            cur = []
            continue
        cur.append(line)
    if cur:
        blocks.append("\n".join(cur))

    pieces: list[str] = []
    acc = ""
    for blk in blocks:
        if len(blk) > max_chars and _TABLE_ROW.match(blk.split("\n")[0]):
            if acc:
                pieces.append(acc)
                acc = ""
            pieces.extend(_split_table(blk, max_chars))
            continue
        if len(blk) > max_chars:
            if acc:
                pieces.append(acc)
                acc = ""
            pieces.extend(_split_code_or_paragraph(blk, max_chars))
            continue
        if acc and len(acc) + len(blk) + 2 > max_chars:
            pieces.append(acc)
            acc = blk
        else:
            acc = f"{acc}\n\n{blk}" if acc else blk
    if acc:
        pieces.append(acc)
    return pieces


def _split_code_or_paragraph(blk: str, max_chars: int) -> list[str]:
    """Split an oversized block. Fenced code is split on line boundaries and every piece is re-fenced."""
    lines = blk.split("\n")
    fm = _FENCE.match(lines[0])
    if fm and len(lines) > 2:
        opener = lines[0]
        closer = lines[-1] if _FENCE.match(lines[-1]) else fm.group(1)
        body_lines = lines[1:-1] if _FENCE.match(lines[-1]) else lines[1:]
        out: list[str] = []
        cur: list[str] = []
        size = len(opener) + len(closer) + 2
        for ln in body_lines:
            if cur and size + len(ln) + 1 > max_chars:
                out.append("\n".join([opener, *cur, closer]))
                cur, size = [], len(opener) + len(closer) + 2
            cur.append(ln)
            size += len(ln) + 1
        if cur:
            out.append("\n".join([opener, *cur, closer]))
        return out
    # plain paragraph: split on sentence-ish boundaries, else hard
    out = []
    start = 0
    while start < len(blk):
        end = min(len(blk), start + max_chars)
        if end < len(blk):
            cut = max(blk.rfind(". ", start, end), blk.rfind("。", start, end), blk.rfind("\n", start, end))
            if cut > start + max_chars // 2:
                end = cut + 1
        out.append(blk[start:end].strip())
        start = end
    return [o for o in out if o]


def _split_table(table: str, max_chars: int) -> list[str]:
    lines = table.split("\n")
    header = lines[:2] if len(lines) > 1 and _TABLE_SEP.match(lines[1]) else lines[:1]
    rows = lines[len(header):]
    out: list[str] = []
    cur = list(header)
    size = sum(len(x) + 1 for x in cur)
    for r in rows:
        if size + len(r) + 1 > max_chars and len(cur) > len(header):
            out.append("\n".join(cur))
            cur = list(header)
            size = sum(len(x) + 1 for x in cur)
        cur.append(r)
        size += len(r) + 1
    if len(cur) > len(header):
        out.append("\n".join(cur))
    return out or [table]


def chunk_document(doc: Document, max_chars: int = 1500, min_chars: int = 200) -> list[Chunk]:
    sections = _split_sections(doc.body_md)
    # merge tiny sections into the next one
    merged: list[tuple[list[str], str]] = []
    carry: list[tuple[list[str], str]] = []
    for heads, body in sections:
        if len(body) < min_chars:
            carry.append((heads, body))
            continue
        if carry:
            body = "\n\n".join(b for _, b in carry) + "\n\n" + body
            heads = carry[0][0] if not heads else heads
            carry = []
        merged.append((heads, body))
    if carry:
        if merged:
            h, b = merged[-1]
            merged[-1] = (h, b + "\n\n" + "\n\n".join(x for _, x in carry))
        else:
            merged.append((carry[0][0], "\n\n".join(b for _, b in carry)))

    chunks: list[Chunk] = []
    crumb = " > ".join(doc.breadcrumb) if doc.breadcrumb else ""
    for heads, body in merged:
        if heads and heads[0].strip().lower() == doc.title.strip().lower():
            heads = heads[1:]
        heading_path = " > ".join([doc.title, *heads]) if heads else doc.title
        anchor = slugify(heads[-1]) if heads else None
        for piece in _split_long(body, max_chars):
            if not chunks:
                head = f"# {doc.title}\n" + (f"_{crumb}_\n\n" if crumb else "\n")
                piece = head + piece if not piece.startswith("# ") else (f"_{crumb}_\n\n" if crumb else "") + piece
            chunks.append(Chunk(doc_id=doc.doc_id, ordinal=len(chunks), heading_path=heading_path, anchor=anchor, body_md=piece))
    if not chunks:
        chunks.append(Chunk(doc_id=doc.doc_id, ordinal=0, heading_path=doc.title, anchor=None, body_md=f"# {doc.title}\n"))
    return chunks
