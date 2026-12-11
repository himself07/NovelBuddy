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


def test_plot_outline_fast_mode_has_no_kb_references(kb_novel_id):
    token = tools.set_context({"mode": "fast"})
    try:
        out = tools.plot_outline("废柴少年被退婚后觉醒剑骨", chapters=5)
        assert "可参考的同类爽点" not in out
    finally:
        tools.reset_context(token)
