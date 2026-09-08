from ae_knowledge_mcp.ingest.chunker import chunk_document
from ae_knowledge_mcp.model import Document


def _doc(body, title="T"):
    return Document(doc_id="x:en-US:t", source="x", lang="en-US", title=title, body_md=body, breadcrumb=["A", "B"])


def test_heading_paths_without_h1():
    body = "intro " * 50 + "\n\n## 1. Install\n" + "x " * 150 + "\n\n### 1.1 Gradle\n" + "y " * 150 + "\n\n## 2. Init\n" + "z " * 150
    chunks = chunk_document(_doc(body))
    paths = [c.heading_path for c in chunks]
    assert "T > 1. Install > 1.1 Gradle" in paths
    assert "T > 2. Init" in paths  # sibling H2 replaces, not nests
    assert chunks[0].body_md.startswith("# T\n_A > B_")


def test_long_section_split_keeps_fences():
    code = "```python\n" + "\n".join(f"line {i}" for i in range(400)) + "\n```"
    body = "## Code\n\n" + code + "\n\npara " * 50
    chunks = chunk_document(_doc(body), max_chars=1500)
    assert len(chunks) >= 3
    for c in chunks:
        assert c.body_md.count("```") % 2 == 0, "every piece must be re-fenced"
        assert len(c.body_md) <= 1600
    assert "line 399" in "".join(c.body_md for c in chunks)


def test_long_table_repeats_header():
    rows = "\n".join(f"| e{i} | {'d' * 60} |" for i in range(80))
    body = "## Events\n\n| name | desc |\n| --- | --- |\n" + rows
    chunks = chunk_document(_doc(body), max_chars=1500)
    assert len(chunks) > 2
    for c in chunks[1:]:
        assert "| name | desc |" in c.body_md


def test_tiny_sections_merge():
    body = "## A\nshort\n\n## B\nalso short\n\n## C\n" + "long " * 100
    chunks = chunk_document(_doc(body))
    assert len(chunks) == 1
    assert "short" in chunks[0].body_md and "long" in chunks[0].body_md
