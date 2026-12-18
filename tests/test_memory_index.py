from app import memory_index, tools

FILES = {
    "章节/第1章 起.md": "第1章 起\n正文",
    "章节/第10章 承.md": "第10章 承\n正文",
    "构思/作品大纲.md": (
        "# 作品大纲\n## 一句话故事\n少年被退婚后觉醒剑骨。\n## 主线\n复仇与登顶。\n"
    ),
    "构思/章节细纲.md": (
        "# 章节细纲\n## 第10章 承\n- 功能：打脸\n- 冲突：宗门大比\n\n"
        "## 第11章 转\n- 功能：夺宝\n"
    ),
    "构思/作品风格.md": "# 作品风格\n文风：冷峻短句\n",
    "记忆/主角状态.md": (
        "# 主角状态\n- 当前地点：青石镇（第10章）\n- 等级：炼气三层（第10章）\n"
        "- 目标：查清灭门真相\n"
    ),
    "记忆/配角变化.md": (
        "# 配角变化\n张三 | 存活 | 炼气五层 | 敌对 | 被主角击伤（第10章）\n"
        "王五 | 死亡 | 凡人 | 中立 | 早年被杀（第1章）\n"
    ),
    "记忆/伏笔记录.md": (
        "# 伏笔记录\n铜镜 | 第3章 | 第20章 | 未回收\n婚约 | 第1章 | 第5章 | 已回收\n"
    ),
}


def test_parse_records_extracts_entities_and_open_threads():
    records = memory_index.parse_records(FILES)
    friends = [r for r in records if r["file"] == "记忆/配角变化.md"]
    assert any(r["entity"] == "张三" and r["chapter"] == 10 for r in friends)

    foreshadow = [r for r in records if r["file"] == "记忆/伏笔记录.md"]
    assert any(r["open"] and r["entity"] == "铜镜" for r in foreshadow)
    assert any(not r["open"] and "婚约" in r["text"] for r in foreshadow)


def test_build_context_selects_relevant_records():
    ctx = memory_index.build_novel_context(
        FILES, "章节/第10章 承.md", "张三现在什么状态？", ""
    )
    memory_text = "\n".join(m["content"] for m in ctx["memory"])
    assert "张三" in memory_text
    assert "当前地点：青石镇" in memory_text
    assert memory_text.index("张三") < memory_text.index("王五")

    assert ctx["chapter_title"] == "第10章 承"
    assert ctx["prev_tail"] == "第1章 起\n正文"
    assert any("铜镜" in item["text"] for item in ctx["open_threads"])

    outline = "\n".join(item["content"] for item in ctx["planning"])
    assert "少年被退婚后觉醒剑骨" in outline
    assert "宗门大比" in outline
    assert "第11章 转" not in outline


def test_memory_budget_caps_output():
    big = {
        "记忆/事件.md": "# 事件\n" + "\n".join(
            f"第{i}章 | 事件{i} | 结果{i} | 影响{i}" for i in range(1, 200)
        ),
    }
    ctx = memory_index.build_novel_context(big, "", "事件", "", memory_budget=300)
    assert ctx["used_memory_chars"] <= 300
    assert ctx["memory"]


def test_index_marks_filled_files():
    ctx = memory_index.build_novel_context(FILES, "", "设定", "")
    marks = {item["path"]: item["filled"] for item in ctx["memory_index"]}
    assert marks["记忆/主角状态.md"] is True
    assert marks["构思/作品大纲.md"] is True


def test_recall_orders_by_query():
    rows = memory_index.recall(FILES, "铜镜", 3)
    assert rows[0]["text"].startswith("铜镜")


def test_recall_tool_reports_file_and_chapter():
    token = tools.set_context({"files": FILES})
    try:
        out = tools.recall("铜镜")
        assert "记忆/伏笔记录.md" in out
        assert "铜镜" in out
        assert "没有找到" in tools.recall("不存在的东西")
    finally:
        tools.reset_context(token)
