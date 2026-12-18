from app.editops import batch_replace
from app.search import search_text

TEXT = "第1章 甲\n林砚拔剑。\n\n第2章 乙\n林砚收剑。"


def test_search_returns_chapter_and_position():
    results = search_text(TEXT, "林砚")
    assert len(results) == 2
    assert results[0]["chapter_title"] == "第1章 甲"
    assert TEXT[results[0]["position"]:results[0]["position"] + 2] == "林砚"
    assert results[1]["chapter_title"] == "第2章 乙"


def test_search_empty_and_limit():
    assert search_text(TEXT, "") == []
    assert len(search_text(TEXT, "剑", limit=1)) == 1


def test_batch_replace_all_and_scoped():
    new_text, count = batch_replace(TEXT, "林砚", "沈砚")
    assert count == 2
    assert "林砚" not in new_text

    scoped, count = batch_replace(TEXT, "林砚", "沈砚", [1])
    assert count == 1
    assert scoped.startswith("第1章 甲\n林砚")
    assert scoped.endswith("沈砚收剑。")


def test_batch_replace_delete_and_empty_find():
    new_text, count = batch_replace(TEXT, "。", "")
    assert count == 2 and "。" not in new_text
    assert batch_replace(TEXT, "", "x") == (TEXT, 0)
