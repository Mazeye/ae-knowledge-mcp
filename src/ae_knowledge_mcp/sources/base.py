"""Source adapter contract."""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from ..config import Defaults, SourceConfig
from ..model import Document, GlossaryTerm

log = logging.getLogger(__name__)


@dataclass
class FetchReport:
    fetched: int = 0
    cached: int = 0
    skipped: list[str] = field(default_factory=list)
    notes: dict[str, Any] = field(default_factory=dict)


class Source(ABC):
    name: str = "base"

    def __init__(self, name: str, cfg: SourceConfig, defaults: Defaults, offline: bool = False):
        self.name = name
        self.cfg = cfg
        self.defaults = defaults
        self.offline = offline
        self.cache_dir: Path = defaults.cache_dir / name
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.report = FetchReport()
        self._provenance: dict[str, Any] = {}

    # -- lifecycle -------------------------------------------------------
    @abstractmethod
    def fetch(self) -> FetchReport:
        """Populate the cache from the network / git. Idempotent and incremental."""

    @abstractmethod
    def documents(self) -> Iterator[Document]:
        """Yield documents from the cache only (no network)."""

    def glossary_terms(self) -> Iterator[GlossaryTerm]:
        return iter(())

    def provenance(self) -> dict[str, Any]:
        return {"license": self.cfg.license, **self._provenance}

    # -- helpers ---------------------------------------------------------
    def http(self) -> httpx.Client:
        return httpx.Client(
            timeout=self.defaults.timeout_s,
            headers={"User-Agent": self.defaults.user_agent, "Accept": "application/json, text/plain, */*"},
            follow_redirects=True,
        )

    @property
    def priority(self) -> float:
        return self.cfg.priority
