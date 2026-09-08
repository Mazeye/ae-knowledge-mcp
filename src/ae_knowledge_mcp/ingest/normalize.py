"""Post-render normalisation shared by all sources."""

from __future__ import annotations

import re

from ..model import Document, detect_lang

_CONTAINER_OPEN = re.compile(r"^\s*:::\s*(tip|warning|danger|info|note|caution|details)\b\s*(.*)$", re.IGNORECASE)
_CONTAINER_CLOSE = re.compile(r"^\s*:::\s*$")
_LABEL = {"tip": "Tip", "warning": "Warning", "danger": "Danger", "info": "Info", "note": "Note", "caution": "Caution", "details": "Details"}


def normalize_containers(md: str) -> str:
    """Turn VuePress-style `::: tip` containers into blockquotes."""
    out: list[str] = []
    in_box = False
    for line in md.split("\n"):
        m = _CONTAINER_OPEN.match(line)
        if m:
            label = _LABEL.get(m.group(1).lower(), m.group(1).title())
            title = m.group(2).strip()
            out.append(f"> **{label}**" + (f" {title}" if title else ""))
            in_box = True
            continue
        if in_box and _CONTAINER_CLOSE.match(line):
            in_box = False
            out.append("")
            continue
        if in_box:
            out.append(("> " + line) if line.strip() else ">")
        else:
            out.append(line)
    return "\n".join(out)


_MULTI_BLANK = re.compile(r"\n{3,}")


def normalize_document(doc: Document) -> Document:
    body = normalize_containers(doc.body_md)
    body = _MULTI_BLANK.sub("\n\n", body).strip() + "\n"
    doc.body_md = body
    if not doc.title.strip():
        m = re.search(r"^#\s+(.+)$", body, re.MULTILINE)
        doc.title = m.group(1).strip() if m else doc.doc_id.rsplit(":", 1)[-1]
    if doc.lang == "auto":
        doc.lang = detect_lang(doc.title + "\n" + body)
    doc.tags = [t for t in dict.fromkeys(t.strip() for t in doc.tags) if t]
    return doc
