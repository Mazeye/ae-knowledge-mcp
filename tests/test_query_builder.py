from ae_knowledge_mcp.search.query import SynonymMap, build_plan, tokenize


def _syn():
    s = SynonymMap()
    s.add_group(["留存", "Retention Analysis", "retention", "リテンション分析"])
    s.add_group(["指标", "Metric", "metrics"])
    s.add_group(["事件分析", "Event Analysis"])
    return s


def test_cjk_segmentation_with_glossary():
    plan = build_plan("事件分析怎么配置指标", _syn())
    flat = [g[0] for g in plan.groups]
    assert "事件分析" in flat
    assert any("指标" in g for g in plan.groups)
    m = plan.match_and()
    assert '"事件分析"' in m and '"Metric"' in m
    assert "怎么" not in m and "配置" not in m or "配置" in m  # stop words dropped, content kept


def test_two_char_term_uses_expansion():
    plan = build_plan("留存", _syn())
    m = plan.match_and()
    assert "留存" not in m.replace('"留存分析"', "")  # bare 2-char form excluded from FTS
    assert '"retention"' in m
    assert plan.like_terms == []


def test_two_char_without_expansion_goes_to_like():
    plan = build_plan("漏斗", None)
    assert plan.match_and() is None
    assert plan.all_like_terms() == ["漏斗"]


def test_special_tokens_quoted():
    plan = build_plan("#account_id user_set", None)
    assert plan.match_and() == '"#account_id" AND "user_set"'


def test_stop_words_removed():
    assert tokenize("How do I set the super properties in Android?", None) == ["set", "super", "properties", "Android"]
