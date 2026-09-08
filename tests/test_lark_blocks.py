from ae_knowledge_mcp.render.lark_blocks import render_page


def test_headings_and_lists(lark_pages):
    md = render_page(lark_pages["event_analytics"])
    assert "## How to configure analysis metrics quickly" in md  # heading2 -> ##, bold stripped
    assert "- What are the trends" in md
    assert "![image](lark://" in md


def test_table_and_code(lark_pages):
    md = render_page(lark_pages["data_format"])
    table_lines = [ln for ln in md.split("\n") if ln.startswith("|")]
    assert table_lines, "expected a GFM table"
    assert table_lines[0].count("|") == 5  # 4 columns
    assert "| --- | --- | --- | --- |" in md
    assert "```json" in md or "```java" in md
    assert "---\n" in md  # divider


def test_links_decoded_and_grid(lark_pages):
    md = render_page(lark_pages["android_sdk_installation"])
    assert "https://download.thinkingdata.cn/client/Android/ta_android_sdk_v3.5.0.zip" in md
    assert "%3A%2F%2F" not in md
    assert "`build.gradle`" in md
    assert "### 1.1 Automatic Integration" in md
    assert "1. Download and unzip" in md


def test_link_rewriter(lark_pages):
    md = render_page(lark_pages["android_sdk_installation"], link_rewriter=lambda u: "REWRITTEN" if "feishu.cn/wiki" in u else u)
    assert "(REWRITTEN)" in md


def test_unknown_block_type_does_not_raise():
    blocks = [
        {"block_id": "p", "block_type": 1, "children": ["x", "t"]},
        {"block_id": "x", "block_type": 999, "weird": {"elements": [{"text_run": {"content": "hello"}}]}, "parent_id": "p"},
        {"block_id": "t", "block_type": 2, "text": {"elements": [{"text_run": {"content": "a", "text_element_style": {"bold": True}}},
                                                                {"text_run": {"content": "b", "text_element_style": {"bold": True}}}]}, "parent_id": "p"},
    ]
    md = render_page(blocks)
    assert "hello" in md
    assert "**ab**" in md  # adjacent runs merged
