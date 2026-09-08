"""Shallow git clone / update helper shared by repo-backed sources."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)


def ensure_repo(url: str, ref: str, dest: Path, offline: bool = False) -> str | None:
    """Clone (depth 1) or fast-forward `dest` to `ref`. Returns the HEAD sha (or None offline/missing)."""
    dest = Path(dest)
    if offline:
        return head_sha(dest) if (dest / ".git").exists() else None
    if not (dest / ".git").exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        log.info("cloning %s@%s -> %s", url, ref, dest)
        subprocess.run(["git", "clone", "--depth", "1", "--branch", ref, "--single-branch", url, str(dest)],
                       check=True, capture_output=True, text=True)
    else:
        log.info("updating %s@%s", dest, ref)
        subprocess.run(["git", "-C", str(dest), "fetch", "--depth", "1", "origin", ref], check=True, capture_output=True, text=True)
        subprocess.run(["git", "-C", str(dest), "checkout", "-q", "FETCH_HEAD"], check=True, capture_output=True, text=True)
    return head_sha(dest)


def head_sha(dest: Path) -> str | None:
    try:
        r = subprocess.run(["git", "-C", str(dest), "rev-parse", "HEAD"], check=True, capture_output=True, text=True)
        return r.stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None
