"""ae-knowledge-mcp: read-only ThinkingData / AE knowledge base served over MCP."""

__version__ = "0.1.0"


def main() -> None:
    import sys

    from .cli import main as _main

    sys.exit(_main())
