from app.diff import build_edit, paragraph_diff


def test_paragraph_diff_pairs_replaced_lines():
    hunks = paragraph_diff("第一段\n第二段\n第三段", "第一段\n第二段改过\n第三段")
    assert len(hunks) == 1
    h = hunks[0]
    assert h["op"] == "replace"
    assert h["old_start"] == 1 and h["old_count"] == 1
    assert h["old"] == ["第二段"] and h["new"] == ["第二段改过"]


def test_paragraph_diff_insert_and_delete():
    hunks = paragraph_diff("A\nB\nC", "A\nB1\nB2\nC")
    assert [h["op"] for h in hunks] == ["replace", "insert"]
    assert hunks[1]["old_start"] == 2
    assert hunks[1]["old"] == [] and hunks[1]["new"] == ["B2"]

    hunks = paragraph_diff("A\nB\nC", "A\nC")
    assert [h["op"] for h in hunks] == ["delete"]
    assert hunks[0]["old"] == ["B"]


def test_paragraph_diff_identical_is_empty():
    assert paragraph_diff("完全一样", "完全一样") == []


def test_paragraph_diff_ids_are_unique():
    hunks = paragraph_diff("A\nB\nC\nD", "A2\nB\nC2\nD")
    ids = [h["id"] for h in hunks]
    assert len(ids) == len(set(ids)) == 2


def test_build_edit_returns_none_when_unchanged():
    assert build_edit("abc", "abc", "draft") is None


def test_build_edit_counts_and_metadata():
    edit = build_edit("一\n二\n三", "一\n二改\n三\n四", "draft", "压缩铺垫")
    assert edit["target"] == "draft"
    assert edit["note"] == "压缩铺垫"
    assert edit["id"].startswith("edit_")
    assert edit["counts"] == {"replace": 1, "insert": 1, "delete": 0}
    assert edit["old_text"] == "一\n二\n三"
    assert edit["new_text"] == "一\n二改\n三\n四"


def test_build_edit_records_range_and_chapter():
    edit = build_edit("二", "二改", "selection", range_start=3, range_end=4)
    assert edit["range_start"] == 3 and edit["range_end"] == 4
    assert "chapter_index" not in edit

    ch = build_edit(
        "第2章 乙\n正文", "第2章 乙\n正文改", "chapter",
        range_start=10, range_end=30, chapter_index=1, chapter_title="第2章 乙",
    )
    assert ch["chapter_index"] == 1
    assert ch["chapter_title"] == "第2章 乙"
    assert ch["range_start"] == 10 and ch["range_end"] == 30

    bad = build_edit("二", "二改", "selection", range_start=4, range_end=3)
    assert "range_start" not in bad
