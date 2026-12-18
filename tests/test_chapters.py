from app import chapters

TEXT = "引子一段。\n\n第1章 起\n　　正文一。\n\n第2章 承\n　　正文二。"


def test_list_chapters_offsets_and_preamble():
    chs = chapters.list_chapters(TEXT)
    assert [c["title"] for c in chs] == ["（卷首）", "第1章 起", "第2章 承"]
    assert [c["index"] for c in chs] == [0, 1, 2]
    assert TEXT[chs[1]["start"]:chs[1]["end"]].startswith("第1章 起")
    assert "正文一" in chs[1]["content"]
    assert TEXT[chs[2]["start"]:chs[2]["end"]].startswith("第2章 承")


def test_list_chapters_without_headings_is_single_chapter():
    chs = chapters.list_chapters("只有一段正文。")
    assert len(chs) == 1
    assert chs[0]["title"] == "全文"
    assert chs[0]["start"] == 0 and chs[0]["end"] == len("只有一段正文。")


def test_empty_text_has_no_chapters():
    assert chapters.list_chapters("") == []
    assert chapters.list_chapters("   \n  ") == []


def test_insert_chapter_appends_and_inserts_midway():
    appended = chapters.insert_chapter(TEXT, "第3章 转", "　　正文三。", after=-1)
    assert appended.index("第2章 承") < appended.index("第3章 转")
    assert appended.rstrip().endswith("正文三。")

    middle = chapters.insert_chapter(TEXT, "插章", "　　插叙。", after=1)
    assert middle.index("第1章 起") < middle.index("插章") < middle.index("第2章 承")


def test_delete_chapter_removes_block_and_refuses_only_chapter():
    deleted = chapters.delete_chapter(TEXT, 1)
    assert "第1章 起" not in deleted
    assert "第2章 承" in deleted
    assert chapters.delete_chapter("只有一段正文", 0) is None


def test_pick_chapters_caps_and_dedupes():
    picked = chapters.pick_chapters(TEXT, [1, 2, 0, 99, 1], max_count=2)
    assert [p["index"] for p in picked] == [1, 2]
    assert picked[0]["content"].strip().startswith("正文一")

    truncated = chapters.pick_chapters("第1章 甲\n" + "字" * 3000, [0], max_chars=100)
    assert truncated[0]["content"].endswith("…")
    assert len(truncated[0]["content"]) <= 101
