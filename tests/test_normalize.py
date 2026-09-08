from ae_knowledge_mcp.ingest.normalize import normalize_containers
from ae_knowledge_mcp.render.md_clean import clean_markdown


def test_containers_to_blockquote():
    md = "::: tip\nRead this\n:::\nafter"
    out = normalize_containers(md)
    assert out.startswith("> **Tip**\n> Read this\n")
    assert "after" in out


def test_clean_pseudo_tags():
    md = '<text underline="true">x</text> <image token="ABC123" /> (https%3A%2F%2Fa.b%2Fc)'
    out = clean_markdown(md)
    assert "<text" not in out and "![image](lark://ABC123)" in out and "(https://a.b/c)" in out
