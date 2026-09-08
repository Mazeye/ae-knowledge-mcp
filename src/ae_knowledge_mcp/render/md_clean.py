"""Clean Markdown that carries Lark pseudo-tags or other export artefacts."""

from __future__ import annotations

import re
from urllib.parse import unquote

_IMAGE_TAG = re.compile(r"<image\b[^>]*?token=\"?([A-Za-z0-9]+)\"?[^>]*/?>", re.IGNORECASE)
_SIMPLE_TAGS = re.compile(r"</?(text|string|item|grid|grid_column|sheet|view|callout|quote_container|iframe)\b[^>]*>", re.IGNORECASE)
_PCT_URL = re.compile(r"\((https?%3A%2F%2F[^)\s]+)\)")
_HTML_BR = re.compile(r"<br\s*/?>", re.IGNORECASE)


def clean_markdown(md: str) -> str:
    md = _IMAGE_TAG.sub(lambda m: f"![image](lark://{m.group(1)})", md)
    md = _SIMPLE_TAGS.sub("", md)
    md = _PCT_URL.sub(lambda m: "(" + unquote(m.group(1)) + ")", md)
    md = re.sub(r"\n{3,}", "\n\n", md)
    return md.strip() + "\n"


def strip_html_br_outside_tables(md: str) -> str:
    out = []
    for line in md.split("\n"):
        if line.lstrip().startswith("|"):
            out.append(line)
        else:
            out.append(_HTML_BR.sub(" ", line))
    return "\n".join(out)
