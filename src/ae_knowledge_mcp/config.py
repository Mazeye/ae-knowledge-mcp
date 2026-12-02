"""Configuration: sources.yaml (build) and AEK_* environment (runtime)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

Transport = Literal["stdio", "streamable-http"]


class RepoRef(BaseModel):
    url: str
    ref: str = "main"


class NpmRef(BaseModel):
    name: str
    version: str


class Defaults(BaseModel):
    cache_dir: Path = Path("data/raw")
    concurrency: int = 8
    timeout_s: float = 30.0
    retries: int = 3
    user_agent: str = "ae-knowledge-mcp/0.1 (+https://github.com/ThinkingAIAgenticEngine)"


class SourceConfig(BaseModel):
    """One entry under `sources:`. Fields are a union of what each adapter needs."""

    enabled: bool = True
    priority: float = 1.0
    license: str = "unknown"
    # network sources
    base_url: str | None = None
    url: str | None = None
    page_url: str | None = None
    versions: list[str] = Field(default_factory=list)
    langs: list[str] = Field(default_factory=list)
    lang: str | None = None
    # git / npm / local
    repo: RepoRef | None = None
    npm: list[NpmRef] = Field(default_factory=list)
    local_path: Path | None = None
    extra_skills_dir: Path | None = None
    include: list[str] = Field(default_factory=list)
    exclude: list[str] = Field(default_factory=list)
    glossary_from: list[str] = Field(default_factory=list)
    # free-form knobs for adapters
    options: dict[str, Any] = Field(default_factory=dict)


class BuildConfig(BaseModel):
    version: int = 1
    defaults: Defaults = Field(default_factory=Defaults)
    sources: dict[str, SourceConfig] = Field(default_factory=dict)
    glossary_overrides: Path | None = None

    @classmethod
    def load(cls, path: Path) -> BuildConfig:
        with open(path, encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
        cfg = cls.model_validate(raw)
        # resolve relative paths against the config file's directory
        base = path.resolve().parent
        if not cfg.defaults.cache_dir.is_absolute():
            cfg.defaults.cache_dir = (base / cfg.defaults.cache_dir).resolve()
        if cfg.glossary_overrides and not cfg.glossary_overrides.is_absolute():
            cfg.glossary_overrides = (base / cfg.glossary_overrides).resolve()
        return cfg


class RuntimeSettings(BaseModel):
    db_path: Path = Path("data/knowledge.db")
    transport: Transport = "streamable-http"
    host: str = "0.0.0.0"
    port: int = 8000
    log_level: str = "INFO"
    allowed_hosts: list[str] = Field(default_factory=list)

    @classmethod
    def from_env(cls) -> RuntimeSettings:
        env = os.environ
        hosts = [h.strip() for h in env.get("AEK_ALLOWED_HOSTS", "").split(",") if h.strip()]
        return cls(
            db_path=Path(env.get("AEK_DB_PATH", "data/knowledge.db")),
            transport=env.get("AEK_TRANSPORT", "streamable-http"),  # type: ignore[arg-type]
            host=env.get("AEK_HOST", "0.0.0.0"),
            port=int(env.get("AEK_PORT", "8000")),
            log_level=env.get("AEK_LOG_LEVEL", "INFO"),
            allowed_hosts=hosts,
        )


# platform -> official-docs page-name (`code`) prefixes and ae-cli tags. Used by the sdk_guide tool.
SDK_PLATFORMS: dict[str, dict[str, list[str]]] = {
    "android": {"codes": ["android_sdk"], "tags": ["android"]},
    "ios": {"codes": ["ios_sdk"], "tags": ["ios"]},
    "macos": {"codes": ["macos_sdk"], "tags": ["macos"]},
    "javascript": {"codes": ["javascript_sdk", "js_sdk"], "tags": ["javascript", "js"]},
    "unity": {"codes": ["unity_sdk"], "tags": ["unity"]},
    "unreal": {"codes": ["unreal_sdk", "ue_sdk"], "tags": ["unreal"]},
    "cocos": {"codes": ["cocos", "cocoscreator_sdk", "cocos2d"], "tags": ["cocos", "cocoscreator"]},
    "miniprogram": {"codes": ["mp_sdk", "miniprogram", "mini_program", "wechat_mp"], "tags": ["miniprogram"]},
    "minigame": {"codes": ["minigame", "mini_game", "wechat_mg"], "tags": ["minigame"]},
    "harmony": {"codes": ["harmony", "openharmony"], "tags": ["harmony"]},
    "react-native": {"codes": ["react_native", "rn_sdk"], "tags": ["react-native"]},
    "flutter": {"codes": ["flutter_sdk"], "tags": ["flutter"]},
    "uni-app": {"codes": ["uniapp", "uni_app"], "tags": ["uni-app"]},
    "java": {"codes": ["java_sdk"], "tags": ["java"]},
    "python": {"codes": ["python_sdk"], "tags": ["python"]},
    "go": {"codes": ["golang_sdk", "go_sdk"], "tags": ["go", "golang"]},
    "node": {"codes": ["nodejs_sdk", "node_sdk"], "tags": ["node", "nodejs"]},
    "php": {"codes": ["php_sdk"], "tags": ["php"]},
    "csharp": {"codes": ["csharp_sdk", "c_sharp"], "tags": ["csharp"]},
    "c": {"codes": ["c_sdk"], "tags": ["c-sdk", "c"]},
    "cpp": {"codes": ["cpp_sdk", "c++_sdk"], "tags": ["cpp", "c++"]},
    "ruby": {"codes": ["ruby_sdk"], "tags": ["ruby"]},
    "lua": {"codes": ["lua_sdk"], "tags": ["lua"]},
    "logbus2": {"codes": ["logbus"], "tags": ["logbus2", "logbus"]},
    "restful": {"codes": ["restful", "rest_api"], "tags": ["restful"]},
    "datax": {"codes": ["datax"], "tags": ["datax"]},
    "filebeat": {"codes": ["filebeat", "logstash"], "tags": ["filebeat"]},
}
