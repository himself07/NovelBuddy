from app.lint import lint_text, parse_forbidden_words


def test_heading_gap_is_reported():
    issues = lint_text("第1章 甲\n正文。\n\n第3章 乙\n正文。")
    assert any("不连续" in i["title"] for i in issues)


def test_mixed_numeral_style_is_reported():
    issues = lint_text("第1章 甲\n正文。\n\n第二章 乙\n正文。")
    assert any("混用" in i["title"] for i in issues)


def test_duplicate_and_empty_chapter():
    issues = lint_text("第1章 甲\n正文。\n\n第1章 甲\n正文。")
    assert any("重复" in i["title"] for i in issues)
    empty = lint_text("第1章 甲\n\n第2章 乙\n正文。")
    assert any("没有正文" in i["title"] for i in empty)


def test_ascii_quotes_and_ellipsis():
    issues = lint_text('第1章 甲\n他说："走吧..."')
    assert any("直引号" in i["title"] for i in issues)
    assert any("省略号" in i["title"] for i in issues)


def test_long_paragraph_is_reported():
    issues = lint_text("第1章 甲\n" + "字" * 230)
    assert any(i["kind"] == "paragraph" for i in issues)


def test_forbidden_words_from_rules():
    assert parse_forbidden_words("文风：冷峻\n禁用词：邪魅一笑、嘴角勾起") == [
        "邪魅一笑", "嘴角勾起",
    ]
    issues = lint_text("第1章 甲\n他邪魅一笑。", "禁用词：邪魅一笑")
    assert any(i["kind"] == "forbidden" for i in issues)


def test_clean_manuscript_has_no_issues():
    text = "第1章 甲\n　　“走吧。”\n\n第2章 乙\n　　“好。”"
    assert lint_text(text) == []
