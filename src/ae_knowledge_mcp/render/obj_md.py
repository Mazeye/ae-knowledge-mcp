"""Generic JSON-ish object -> Markdown serialiser (for knowledge shipped as JS object literals)."""

from __future__ import annotations

from typing import Any

_TABLE_KEYS = ("name", "key", "id", "event", "property", "title", "term", "endpoint", "path")


def obj_to_markdown(obj: Any, title: str, depth: int = 2) -> str:
    lines: list[str] = [f"# {title}", ""]
    _emit(obj, lines, depth)
    return "\n".join(lines).strip() + "\n"


def _emit(obj: Any, lines: list[str], depth: int) -> None:
    h = "#" * min(depth, 6)
    if isinstance(obj, dict):
        scalars = {k: v for k, v in obj.items() if not isinstance(v, (dict, list))}
        if scalars:
            for k, v in scalars.items():
                lines.append(f"- **{k}**: {_scalar(v)}")
            lines.append("")
        for k, v in obj.items():
            if isinstance(v, (dict, list)):
                lines.append(f"{h} {k}")
                lines.append("")
                _emit(v, lines, depth + 1)
    elif isinstance(obj, list):
        if obj and all(isinstance(x, dict) for x in obj) and _tabular(obj):
            cols = _columns(obj)
            lines.append("| " + " | ".join(cols) + " |")
            lines.append("|" + " --- |" * len(cols))
            for row in obj:
                lines.append("| " + " | ".join(_scalar(row.get(c, "")) for c in cols) + " |")
            lines.append("")
        else:
            for x in obj:
                if isinstance(x, (dict, list)):
                    _emit(x, lines, depth)
                    lines.append("")
                else:
                    lines.append(f"- {_scalar(x)}")
            lines.append("")
    else:
        lines.append(_scalar(obj))
        lines.append("")


def _tabular(rows: list[dict[str, Any]]) -> bool:
    keys = set().union(*(r.keys() for r in rows))
    if len(keys) > 8:
        return False
    return all(not isinstance(v, (dict, list)) or _short(v) for r in rows for v in r.values())


def _short(v: Any) -> bool:
    return isinstance(v, list) and len(v) <= 8 and all(not isinstance(x, (dict, list)) for x in v)


def _columns(rows: list[dict[str, Any]]) -> list[str]:
    seen: list[str] = []
    for r in rows:
        for k in r:
            if k not in seen:
                seen.append(k)
    order = {k: i for i, k in enumerate(seen)}
    return sorted(seen, key=lambda k: (k.lower() not in _TABLE_KEYS, order[k]))


def _scalar(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, list):
        return ", ".join(_scalar(x) for x in v)
    if isinstance(v, dict):
        return "; ".join(f"{k}={_scalar(x)}" for k, x in v.items())
    s = str(v).replace("\n", "<br>").replace("|", "\\|")
    return s
