from app.seed import DEMO_TEXT
from app.textproc import (
    cosine,
    fts_query,
    indent_paragraphs,
    local_embedding,
    split_chapters,
    split_scenes,
    tokenize,
    word_count,
)


def test_split_chapters_detects_six_chapters():
    chapters = split_chapters(DEMO_TEXT)
    assert len(chapters) == 6
    assert chapters[0]["title"].startswith("第一章")
    assert chapters[-1]["title"].startswith("第六章")
    assert all(len(c["content"]) > 200 for c in chapters)


def test_split_chapters_without_headings_falls_back():
    chapters = split_chapters("这是一段没有章节标题的正文。" * 300)
    assert len(chapters) >= 1
    assert chapters[0]["title"].startswith("第")


def test_split_scenes_groups_paragraphs():
    chapters = split_chapters(DEMO_TEXT)
    scenes = split_scenes(chapters[0]["content"])
    assert len(scenes) >= 1
    assert all(len(s) > 0 for s in scenes)
    assert max(len(s) for s in scenes) <= 1700


def test_word_count_counts_cjk_and_latin():
    assert word_count("你好世界") == 4
    assert word_count("hello 世界") == 3
    assert word_count("") == 0


def test_indent_paragraphs_is_idempotent():
    text = "第一段\n\n第二段"
    once = indent_paragraphs(text)
    assert once == "　　第一段\n\n　　第二段"
    assert indent_paragraphs(once) == once


def test_tokenize_chinese_and_fts_query():
    tokens = tokenize("林砚当众退婚，全场震惊")
    assert "退婚" in tokens or "震惊" in tokens
    query = fts_query("退婚打脸")
    assert query
    assert " OR " in query


def test_local_embedding_deterministic_and_normalised():
    a = local_embedding("退婚打脸 全场震惊")
    b = local_embedding("退婚打脸 全场震惊")
    assert a == b
    assert abs(cosine(a, b) - 1.0) < 1e-6
    c = local_embedding("拍卖会 夺宝")
    assert 0 <= cosine(a, c) < 0.99
