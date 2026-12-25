import asyncio

from app import db, tools


def test_toolkit_exposes_expected_tools():
    deep = tools.make_toolkit(include_kb=True)
    names = {t["function"]["name"] for t in asyncio.run(deep.get_tool_schemas())}
    assert {"search_beats", "read_beat", "analyze_draft", "plot_outline"} <= names

    fast = tools.make_toolkit(include_kb=False)
    fast_names = {t["function"]["name"] for t in asyncio.run(fast.get_tool_schemas())}
    assert "search_beats" not in fast_names
    assert "plot_outline" in fast_names


def test_search_beats_collects_refs_for_ui(kb_novel_id):
    token = tools.set_context({"last_refs": []})
    try:
        out = tools.search_beats("退婚打脸", precision=3, limit=3)
        assert "打脸" in out
        refs = tools.current_context()["last_refs"]
        assert refs and refs[0]["id"].startswith("beat_")
    finally:
        tools.reset_context(token)


def test_analyze_draft_reads_editor_context():
    token = tools.set_context({
        "draft": "“废物也敢上台？”林骁冷笑。林砚抬手一剑，林骁跪地，全场死寂。",
    })
    try:
        out = tools.analyze_draft()
        assert "爽点" in out
        assert "字" in out
    finally:
        tools.reset_context(token)


def test_plot_outline_has_chapters(kb_novel_id):
    out = tools.plot_outline("废柴少年被退婚后觉醒剑骨", genre="玄幻", chapters=6)
    assert "第1章" in out
    assert "第6章" in out
    assert "可参考的同类爽点" in out


def test_save_inspiration_persists():
    before = _count()
    out = tools.save_inspiration("测试灵感", "压制越具体，反转越爽", "打脸,方法论")
    assert "已存入灵感本" in out
    assert _count() == before + 1


def _count() -> int:
    with db.db() as conn:
        return conn.execute("SELECT COUNT(*) c FROM inspirations").fetchone()["c"]


def test_propose_edit_queues_paragraph_hunks():
    token = tools.set_context({
        "draft": "第一段\n第二段\n第三段",
        "selection": "",
        "pending_edits": [],
    })
    try:
        out = tools.propose_edit("第一段\n第二段改过\n第三段", target="auto", note="收紧第二段")
        assert "已提交" in out
        edits = tools.current_context()["pending_edits"]
        assert len(edits) == 1
        edit = edits[0]
        assert edit["target"] == "draft"
        assert edit["note"] == "收紧第二段"
        assert edit["hunks"][0]["old"] == ["第二段"]
        assert edit["hunks"][0]["new"] == ["第二段改过"]
        assert edit["hunks"][0]["state"] if "state" in edit["hunks"][0] else True
    finally:
        tools.reset_context(token)


def test_propose_edit_prefers_selection():
    token = tools.set_context({
        "draft": "整篇正文\n这里是要改的一段\n结尾",
        "selection": "这里是要改的一段",
        "selection_start": 5,
        "selection_end": 13,
        "pending_edits": [],
    })
    try:
        tools.propose_edit("这里是被改过的一段", target="auto")
        edit = tools.current_context()["pending_edits"][0]
        assert edit["target"] == "selection"
        assert edit["old_text"] == "这里是要改的一段"
        assert edit["range_start"] == 5
        assert edit["range_end"] == 13
    finally:
        tools.reset_context(token)


def test_propose_edit_chapter_target():
    text = "第1章 甲\n正文甲\n\n第2章 乙\n正文乙"
    token = tools.set_context({"draft": text, "pending_edits": []})
    try:
        out = tools.propose_edit("第2章 乙\n正文乙改", target="chapter", chapter=1)
        assert "第 2 章" in out
        edit = tools.current_context()["pending_edits"][0]
        assert edit["target"] == "chapter"
        assert edit["chapter_index"] == 1
        assert edit["old_text"].startswith("第2章 乙")
        assert edit["range_start"] == text.index("第2章 乙")
        assert edit["range_end"] == len(text)
    finally:
        tools.reset_context(token)


def test_chapter_tools_queue_edits():
    text = "第1章 甲\n正文甲\n\n第2章 乙\n正文乙"
    token = tools.set_context({"draft": text, "pending_edits": []})
    try:
        listing = tools.list_chapters()
        assert "[0] 第1章 甲" in listing
        assert "[1] 第2章 乙" in listing
        assert "正文乙" in tools.read_chapter(1)

        tools.add_chapter("第3章 丙", "正文丙", after=-1)
        edit = tools.current_context()["pending_edits"][-1]
        assert edit["new_text"].rstrip().endswith("正文丙")
        assert edit["counts"]["insert"] >= 1

        tools.delete_chapter(0)
        edit = tools.current_context()["pending_edits"][-1]
        assert "第1章 甲" not in edit["new_text"]
    finally:
        tools.reset_context(token)


def test_delete_chapter_refuses_single_chapter():
    token = tools.set_context({"draft": "只有一段正文", "pending_edits": []})
    try:
        out = tools.delete_chapter(0)
        assert "不能删除" in out
        assert tools.current_context()["pending_edits"] == []
    finally:
        tools.reset_context(token)


def test_propose_edit_rejects_empty_editor():
    token = tools.set_context({"draft": "", "selection": "", "pending_edits": []})
    try:
        out = tools.propose_edit("新内容", target="draft")
        assert "没有" in out
        assert tools.current_context()["pending_edits"] == []
    finally:
        tools.reset_context(token)


def test_propose_edit_without_change_reports_noop():
    token = tools.set_context({
        "draft": "不变的一段",
        "selection": "",
        "pending_edits": [],
    })
    try:
        out = tools.propose_edit("不变的一段", target="draft")
        assert "一致" in out
        assert tools.current_context()["pending_edits"] == []
    finally:
        tools.reset_context(token)


def test_read_draft_returns_selection_and_paging():
    draft = "甲" * 3000 + "\n" + "乙" * 100
    token = tools.set_context({"draft": draft, "selection": "选中的内容"})
    try:
        out = tools.read_draft(source="selection")
        assert "选中的内容" in out

        head = tools.read_draft(source="draft", start=0, length=20)
        assert "甲" * 20 in head
        assert "还有" in head  # paging hint

        tail = tools.read_draft(source="draft", start=3000, length=200)
        assert "乙" in tail
    finally:
        tools.reset_context(token)


def test_search_book_and_consistency_tools():
    token = tools.set_context({
        "draft": "第1章 甲\n林砚拔剑。\n\n第2章 乙\n林砚收剑。",
        "rules": "禁用词：邪魅一笑",
    })
    try:
        out = tools.search_book("林砚")
        assert "第1章 甲" in out and "第2章 乙" in out
        assert "没有找到" in tools.search_book("不存在")

        out = tools.consistency_check()
        assert "问题" in out or "没有" in out
    finally:
        tools.reset_context(token)


def test_batch_replace_tool_queues_scoped_edit():
    text = "第1章 甲\n林砚\n\n第2章 乙\n林砚"
    token = tools.set_context({"draft": text, "pending_edits": []})
    try:
        out = tools.batch_replace("林砚", "沈砚", "0")
        assert "已提交" in out
        edit = tools.current_context()["pending_edits"][0]
        assert edit["new_text"].count("沈砚") == 1
        assert edit["new_text"].count("林砚") == 1
        assert "批量替换" in edit["note"]
    finally:
        tools.reset_context(token)


def test_plot_outline_fast_mode_has_no_kb_references(kb_novel_id):
    token = tools.set_context({"mode": "fast"})
    try:
        out = tools.plot_outline("废柴少年被退婚后觉醒剑骨", chapters=5)
        assert "可参考的同类爽点" not in out
    finally:
        tools.reset_context(token)


def test_search_beats_respects_selected_kb_books(kb_novel_id):
    token = tools.set_context({"last_refs": [], "kb_novel_ids": [kb_novel_id]})
    try:
        out = tools.search_beats("退婚打脸", precision=3, limit=5)
        assert "命中" in out
        assert "《" in out
    finally:
        tools.reset_context(token)

    token = tools.set_context({"last_refs": [], "kb_novel_ids": ["nonexistent"]})
    try:
        out = tools.search_beats("退婚打脸", precision=3, limit=5)
        assert "命中 0 条" in out
        assert tools.current_context()["last_refs"] == []
    finally:
        tools.reset_context(token)


def test_plot_outline_respects_selected_kb_books(kb_novel_id):
    token = tools.set_context({"mode": "deep", "kb_novel_ids": ["nonexistent"]})
    try:
        out = tools.plot_outline("废柴少年被退婚后觉醒剑骨", genre="玄幻", chapters=4)
        assert "可参考的同类爽点" not in out
    finally:
        tools.reset_context(token)


def test_toolkit_exposes_batch_read_tools():
    deep = tools.make_toolkit(include_kb=True)
    deep_names = {t["function"]["name"] for t in asyncio.run(deep.get_tool_schemas())}
    assert {"read_chapters", "read_files", "read_beats"} <= deep_names
    fast = tools.make_toolkit(include_kb=False)
    fast_names = {t["function"]["name"] for t in asyncio.run(fast.get_tool_schemas())}
    assert {"read_chapters", "read_files"} <= fast_names
    assert "read_beats" not in fast_names


def test_read_chapters_batches_workspace_chapters():
    files = {
        "章节/第1章 甲.md": "第1章 甲\n" + "甲" * 120,
        "章节/第2章 乙.md": "第2章 乙\n" + "乙" * 120,
        "章节/第3章 丙.md": "第3章 丙\n" + "丙" * 120,
    }
    token = tools.set_context({"files": files})
    try:
        out = tools.read_chapters("0-1")
        assert "批量读取 2/2 章" in out
        assert "第1章 甲" in out and "第2章 乙" in out
        assert "第3章 丙" not in out
        assert "章节/第1章 甲.md" in out

        out = tools.read_chapters("1,2", length=60)
        assert "第2章 乙" in out and "第3章 丙" in out
        assert "本章还有" in out and "start=" in out
        assert "部分章节未读完" in out

        bad = tools.read_chapters("99")
        assert "无效或超出范围" in bad
        assert "共 3 章" in bad
    finally:
        tools.reset_context(token)


def test_read_chapters_falls_back_to_editor_draft():
    draft = "第1章 甲\n正文甲\n\n第2章 乙\n正文乙"
    token = tools.set_context({"draft": draft})
    try:
        out = tools.read_chapters("0-1")
        assert "第1章 甲" in out and "正文甲" in out
        assert "第2章 乙" in out and "正文乙" in out
    finally:
        tools.reset_context(token)


def test_read_files_batches_multiple_files_and_folders():
    files = {
        "章节/第1章 甲.md": "第1章 甲\n正文甲",
        "构思/作品大纲.md": "大纲内容一段",
        "构思/章节细纲.md": "细纲内容一段",
        "记忆/人设状态.md": "人设内容一段",
        "记忆/伏笔记录.md": "伏笔内容一段",
    }
    token = tools.set_context({"files": files})
    try:
        out = tools.read_files("构思,记忆/人设状态.md")
        assert "批量读取 3/3 个文件" in out
        assert "作品大纲" in out and "章节细纲" in out and "人设状态" in out
        assert "伏笔记录" not in out

        out = tools.read_files("记忆")
        assert "人设状态" in out and "伏笔记录" in out
        assert "作品大纲" not in out

        out = tools.read_files("构思/不存在.md,构思/作品大纲.md")
        assert "未找到" in out and "不存在.md" in out
        assert "大纲内容一段" in out

        out = tools.read_files("构思/作品大纲.md", start=2, length=3)
        assert "本次读取 2-5 字" in out
        assert "read_files(paths=\"构思/作品大纲.md\", start=5)" in out
    finally:
        tools.reset_context(token)


def test_read_beats_batches_multiple_cards(kb_novel_id):
    token = tools.set_context({"last_refs": []})
    try:
        tools.search_beats("退婚打脸", precision=3, limit=2)
        refs = tools.current_context()["last_refs"]
        ids = [r["id"] for r in refs]
        assert ids
        out = tools.read_beats(",".join(ids))
        assert f"批量读取 {len(ids)}/{len(ids)} 张卡片" in out
        assert "没有找到这张卡片" not in out
        assert "---" in out
        assert tools.read_beats("").startswith("beat_ids 不能为空")
    finally:
        tools.reset_context(token)


def test_prompts_guide_batch_reading_and_raise_iteration_room():
    from app import agent

    assert "read_chapters" in agent.FAST_SYSTEM
    assert "read_files" in agent.FAST_SYSTEM
    assert "read_beats" in agent.DEEP_SYSTEM
    assert "批量读取优先" in agent.FAST_SYSTEM
    assert "批量读取优先" in agent.DEEP_SYSTEM
    assert agent.CHAT_MAX_ITERS >= 12


def test_propose_chapter_edits_batches_multiple_chapters_draft():
    text = "第1章 甲\n正文甲\n\n第2章 乙\n正文乙"
    token = tools.set_context({"draft": text, "pending_edits": []})
    try:
        out = tools.propose_chapter_edits(
            '[{"chapter": 0, "new_text": "第1章 甲\\n正文甲改"},'
            ' {"chapter": 1, "new_text": "第2章 乙\\n正文乙改", "note": "只改结尾"}]'
        )
        assert "已提交 2/2 章定向改稿" in out
        assert "记忆/" in out
        edits = tools.current_context()["pending_edits"]
        assert len(edits) == 2
        assert [e["target"] for e in edits] == ["chapter", "chapter"]
        assert [e["chapter_index"] for e in edits] == [0, 1]
        assert edits[0]["old_text"].startswith("第1章 甲")
        assert edits[1]["new_text"].endswith("正文乙改")
        assert edits[1]["note"] == "只改结尾"
    finally:
        tools.reset_context(token)


def test_propose_chapter_edits_uses_workspace_paths_and_mapping():
    files = {
        "章节/第1章 甲.md": "第1章 甲\n正文甲",
        "章节/第2章 乙.md": "第2章 乙\n正文乙",
        "记忆/人设状态.md": "主角：林砚",
    }
    token = tools.set_context({"files": files, "draft": files["章节/第1章 甲.md"], "pending_edits": []})
    try:
        out = tools.propose_chapter_edits('{"1": "第2章 乙\\n正文乙改"}', note="按作者指令改第2章")
        assert "已提交 1/1 章定向改稿" in out
        edit = tools.current_context()["pending_edits"][0]
        assert edit["target"] == "chapter"
        assert edit["path"] == "章节/第2章 乙.md"
        assert edit["file_text"].startswith("第2章 乙")
        assert edit["note"] == "按作者指令改第2章"

        bad = tools.propose_chapter_edits("not-json")
        assert "不是合法 JSON" in bad
        skip = tools.propose_chapter_edits('[{"chapter": 9, "new_text": "x"}]')
        assert "超出范围" in skip
        assert len(tools.current_context()["pending_edits"]) == 1
    finally:
        tools.reset_context(token)


def test_toolkit_and_prompts_expose_targeted_chapter_edits():
    from app import agent

    deep = tools.make_toolkit(include_kb=True)
    names = {t["function"]["name"] for t in asyncio.run(deep.get_tool_schemas())}
    assert "propose_chapter_edits" in names
    assert "定向修改" in agent.FAST_SYSTEM
    assert "propose_chapter_edits" in agent.FAST_SYSTEM
    assert "遵循作者指令" in agent.FAST_SYSTEM
    assert "记忆无需更新" in agent.FAST_SYSTEM
