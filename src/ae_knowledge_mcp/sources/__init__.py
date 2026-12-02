"""Source registry: name in sources.yaml -> adapter class."""

from __future__ import annotations

from .base import Source


def registry() -> dict[str, type[Source]]:
    from .docs_v2 import DocsV2Source
    from .thinkingai_docs import ThinkingAIDocsSource

    reg: dict[str, type[Source]] = {"thinkingai-docs": ThinkingAIDocsSource, "docs-v2": DocsV2Source}
    try:
        from .ae_cli import AeCliSource

        reg["ae-cli"] = AeCliSource
    except ImportError:
        pass
    try:
        from .scenario_skills import ScenarioSkillsSource

        reg["scenario-skills"] = ScenarioSkillsSource
    except ImportError:
        pass
    try:
        from .apps_glossary import AppsGlossarySource

        reg["apps-glossary"] = AppsGlossarySource
    except ImportError:
        pass
    try:
        from .apps_llms_full import AppsLlmsFullSource

        reg["apps-docs-ko"] = AppsLlmsFullSource
    except ImportError:
        pass
    try:
        from .third_party_mcp import ThirdPartyMcpSource

        reg["tp-mcp"] = ThirdPartyMcpSource
    except ImportError:
        pass
    return reg
