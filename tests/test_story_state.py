import json
import uuid

from fastapi.testclient import TestClient

from app import agent, story_state, tools, workspace
from app.main import app

client = TestClient(app)


def _fresh(content: str = "") -> str:
    nid = "novel_story_" + uuid.uuid4().hex[:8]
    workspace.ensure_workspace(nid, content)
    return nid


def _cleanup(nid: str) -> None:
    workspace.remove_workspace(nid)


def test_tracking_files_are_created_with_workspace():
    nid = _fresh("第1章 初遇\n林砚在演武场被嘲笑。")
    try:
        state_file = story_state.state_path(nid)
        assert state_file.is_file()
        base = workspace.novel_dir(nid) / "追踪"
        for name in story_state.DERIVED_FILES:
            assert (base / name).is_file(), name
        tree = workspace.tree(nid)
        assert "追踪" in tree
        assert any(f["path"] == "追踪/追踪状态.json" for f in tree["追踪"])
        snap = workspace.snapshot(nid)
        assert "追踪/追踪状态.json" in snap
        assert "追踪/作者真相.md" in snap
        # safe_rel accepts the tracking JSON path and keeps it inside 追踪/
        assert workspace.safe_rel("追踪/追踪状态.json") == "追踪/追踪状态.json"
    finally:
        _cleanup(nid)


def test_update_tracking_builds_dual_timeline_and_views():
    nid = _fresh("第1章 初遇\n林砚在演武场被嘲笑，他抬手一剑，对手跪地。")
    try:
        res = story_state.update_tracking(
            nid, 1, "林砚当众反击，众人震惊，但他没有暴露全部底牌。",
            {
                "result": "林砚立威",
                "foreshadow_changes": [{
                    "id": "F001", "summary": "玉佩的来历",
                    "planted_chapter": 1, "planned_resolution_chapter": 5,
                    "status": "已埋", "importance": "高",
                }],
                "timeline_events": [
                    {
                        "id": "E001", "chapter": 1, "story_time": "开春",
                        "objective_fact": "林砚当众击败对手",
                        "reader_knowledge": "林砚出手很快",
                        "reveal_status": "部分揭示", "characters": ["林砚"],
                    },
                    {
                        "id": "E002", "chapter": 1, "story_time": "开春",
                        "objective_fact": "林砚体内藏着剑骨",
                        "reader_knowledge": "",
                        "reveal_status": "未揭示", "reveal_chapter": 5,
                        "characters": ["林砚"],
                    },
                ],
                "constraints": ["林砚暂时不能暴露剑骨"],
                "next_chapter_commitments": ["第2章让长老注意到林砚"],
                "context": {
                    "position": {"story_time": "开春傍晚", "scene": "演武场"},
                    "active_character_names": ["林砚"],
                    "continuity_risks": ["林砚右手受伤未愈"],
                },
                "character_snapshots": {
                    "林砚": {
                        "identity": "外门弟子",
                        "location": "演武场",
                        "goal": "拜入内门",
                        "state": "轻微透支",
                        "abilities_resources": ["半式剑招"],
                        "relationships": ["与长老有旧怨"],
                        "knowledge": ["知道玉佩的样式"],
                        "open_threads": ["玉佩来历"],
                    },
                },
            },
        )
        assert res["last_chapter"] == 1
        state = story_state.ensure_tracking(nid)
        assert state["chapter_records"]["1"]["summary"].startswith("林砚当众反击")
        assert state["chapter_records"]["1"]["body_sha256"]
        assert state["foreshadow"][0]["id"] == "F001"
        assert state["timeline_events"][1]["reveal_status"] == "未揭示"
        assert state["timeline_events"][1]["reveal_chapter"] is None
        assert state["character_snapshots"]["林砚"]["identity"] == "外门弟子"
        assert state["context"]["position"]["story_time"] == "开春傍晚"
        assert state["context"]["recent_chapters"][-1]["chapter"] == 1

        base = workspace.novel_dir(nid) / "追踪"
        context_md = (base / "上下文.md").read_text(encoding="utf-8")
        for heading in (
            "## 当前位置", "## 长期约束", "## 核心角色状态", "## 活跃伏笔",
            "## 近三章速记", "## 下一章承诺", "## 连贯性风险",
        ):
            assert heading in context_md
        assert "林砚" in context_md and "玉佩的来历" in context_md
        assert "F001" in (base / "伏笔.md").read_text(encoding="utf-8")
        char_md = (base / "角色状态.md").read_text(encoding="utf-8")
        assert "## 林砚" in char_md and "外门弟子" in char_md
        truth_md = (base / "作者真相.md").read_text(encoding="utf-8")
        assert "林砚体内藏着剑骨" in truth_md
        assert "林砚当众击败对手" in truth_md
        reader_md = (base / "读者已知.md").read_text(encoding="utf-8")
        assert "林砚出手很快" in reader_md
        assert "林砚体内藏着剑骨" not in reader_md
        assert "未揭示" in reader_md
    finally:
        _cleanup(nid)


def test_pre_write_check_blocks_missing_or_template_outline_and_supports_ranges():
    nid = _fresh("第1章 甲\n正文一。")
    try:
        r = story_state.pre_write_check(nid, chapter=1)
        assert r["status"] == "block"
        assert "第1章" in r["blocking"][0]

        workspace.write_file(
            nid, "构思/章节细纲.md",
            "# 章节细纲\n\n## 第4章\n- 功能：\n- 冲突：\n",
        )
        r = story_state.pre_write_check(nid, chapter=4)
        assert r["status"] == "block"

        workspace.write_file(
            nid, "构思/章节细纲.md",
            "# 章节细纲\n\n## 第1-3章 开局\n"
            "- 目标：反击退婚\n- 阻碍：长老施压\n- 结果：立威\n- 代价：暴露一角底牌\n"
            "- 主爽点：当众打脸\n- 断章：神秘来信\n",
        )
        r = story_state.pre_write_check(nid, chapter=2)
        assert r["status"] != "block"
        assert {1, 2, 3} <= set(r["outline_coverage"])
        assert "第1章尚未入账" in " ".join(r["warnings"]) or "尚未入账" in " ".join(r["warnings"])
    finally:
        _cleanup(nid)


def test_guard_warns_unaccounted_chapter_hash_drift_and_overdue_foreshadow():
    nid = _fresh("第1章 甲\n正文一。\n\n第2章 乙\n正文二。")
    try:
        workspace.write_file(
            nid, "构思/章节细纲.md",
            "# 章节细纲\n\n## 第1-3章\n- 目标：打脸\n- 结果：立威\n",
        )
        r = story_state.pre_write_check(nid, chapter=3)
        assert any("尚未入账" in x for x in r["warnings"])

        story_state.update_tracking(nid, 1, "第一章摘要。")
        r = story_state.pre_write_check(nid, chapter=3)
        assert any("第2章尚未入账" in x for x in r["warnings"])

        story_state.update_tracking(
            nid, 2, "第二章摘要。",
            {
                "foreshadow_changes": [{
                    "id": "F001", "summary": "旧信物", "planted_chapter": 1,
                    "planned_resolution_chapter": 2, "status": "已埋",
                }],
            },
        )
        r = story_state.pre_write_check(nid, chapter=3)
        assert any("F001" in x and "仍未回收" in x for x in r["warnings"])
        assert not any("第2章尚未入账" in x for x in r["warnings"])

        workspace.write_file(nid, "章节/第2章 乙.md", "第2章 乙\n改过的正文。")
        r = story_state.pre_write_check(nid, chapter=3)
        assert any("被修改过" in x for x in r["warnings"])
    finally:
        _cleanup(nid)


def test_corrupt_tracking_state_is_blocking_and_preserved():
    nid = _fresh("第1章 甲\n正文一。")
    try:
        story_state.state_path(nid).write_text("{坏掉的 json", encoding="utf-8")
        r = story_state.pre_write_check(nid, chapter=1)
        assert r["status"] == "block"
        assert any("损坏" in x for x in r["blocking"])
        base = story_state.state_path(nid).parent
        assert (base / "追踪状态.json.corrupt.bak").read_text(encoding="utf-8") == "{坏掉的 json"
    finally:
        _cleanup(nid)


def test_check_chapter_text_blocks_truncated_and_flags_outline_leak_and_ai_patterns():
    clean = (
        "第1章 甲\n"
        "林砚推门进来，屋里安静了一瞬。\n"
        "长老把茶盏往桌上一放：“坐。”\n"
        "他没有坐，只把剑横在案上。\n"
    )
    clean_report = story_state.check_chapter_text(clean, chapter=1)
    assert clean_report["status"] == "ok", clean_report["issues"]

    truncated = story_state.check_chapter_text("第1章 甲\n他走进门，屋里的人齐齐转头", chapter=1)
    assert truncated["status"] == "block"
    assert any(i["kind"] == "truncated_ending" for i in truncated["issues"])

    leaked = story_state.check_chapter_text(
        "第1章 甲\n本章目标是当众打脸，细纲要求节奏快一点。", chapter=1,
    )
    assert any(i["kind"] == "outline_leak" for i in leaked["issues"])

    rough = story_state.check_chapter_text(
        "第1章 甲\n他感到愤怒。她感到震惊。他感到恐惧。\n"
        "他说...等等——然后——最后——走开了。\n"
        "“没有收盘的引号。\n",
        chapter=1,
    )
    kinds = {i["kind"] for i in rough["issues"]}
    assert "ai_tell" in kinds
    assert "punctuation" in kinds
    assert "ai_dash" in kinds
    assert "quote_unbalanced" in kinds


def test_story_tools_and_skill_resources(monkeypatch):
    nid = _fresh("第1章 甲\n正文甲。")
    try:
        workspace.write_file(
            nid, "构思/章节细纲.md",
            "# 章节细纲\n\n## 第1-2章\n- 目标：立威\n- 结果：打脸\n",
        )
        token = tools.set_context({
            "novel_id": nid,
            "files": workspace.snapshot(nid),
            "path": "",
            "pending_edits": [],
        })
        try:
            listed = tools.list_files()
            assert "追踪/追踪状态.json" in listed

            pre = tools.story_pre_write(2)
            assert "写前检查" in pre and "续写状态卡" in pre
            assert "提醒" in pre or "阻断" in pre

            changes = json.dumps({
                "result": "林砚立威",
                "foreshadow_changes": [{
                    "id": "F001", "summary": "玉佩", "planted_chapter": 1,
                    "planned_resolution_chapter": 5,
                }],
                "timeline_events": [{
                    "chapter": 1, "objective_fact": "林砚出手",
                    "reader_knowledge": "林砚出手", "reveal_status": "已揭示",
                }],
                "character_snapshots": {"林砚": {"identity": "外门弟子"}},
                "context": {"active_character_names": ["林砚"]},
            }, ensure_ascii=False)
            updated = tools.update_story_tracking(1, "第一章摘要：林砚立威。", changes)
            assert "已更新追踪" in updated and "F001" in updated
            assert "追踪/上下文.md" in tools.current_context()["files"]

            post = tools.story_post_check(text=clean_text())
            assert "写后体检" in post and "通过" in post

            bad = tools.story_post_check(text="第1章 甲\n他走进门，屋里的人齐齐转头")
            assert "阻断" in bad and "半截断章" in bad

            # After tracking the only existing chapter, the next-chapter guard passes.
            pre2 = tools.story_pre_write(2)
            assert "通过" in pre2 or "提醒" in pre2
        finally:
            tools.reset_context(token)

        res = tools.list_skill_resources("写作工程")
        assert "references/题材包索引.md" in res
        assert "通用长篇.md" in res
        text = tools.read_skill_resource("写作工程", "references/题材包索引.md")
        assert "题材包索引" in text
        assert "不合法" in tools.read_skill_resource("写作工程", "../SOURCES.md")
    finally:
        _cleanup(nid)


def clean_text() -> str:
    return (
        "第1章 甲\n"
        "林砚推门进来，屋里安静了一瞬。\n"
        "长老把茶盏往桌上一放：“坐。”\n"
        "他没有坐，只把剑横在案上。\n"
    )


def test_story_api_endpoints_and_checkpoint_restores_tracking():
    nid = client.post("/api/novels", json={"title": "追踪接口测试"}).json()["id"]
    try:
        client.put(f"/api/novels/{nid}", json={"content": "第1章 甲\n正文甲。"})
        client.put(f"/api/novels/{nid}/file", json={
            "path": "构思/章节细纲.md",
            "content": "# 章节细纲\n\n## 第1-2章\n- 目标：立威\n- 结果：打脸\n",
        })
        state = client.get(f"/api/novels/{nid}/story-state", params={"chapter": 1}).json()
        assert state["guard"]["chapter"] == 1
        assert state["guard"]["status"] in ("ok", "warn")
        assert state["tracking"]["last_chapter"] == 0
        assert state["state_rel_path"] == "追踪/追踪状态.json"
        assert any(f["path"] == "追踪/追踪状态.json"
                   for f in client.get(f"/api/novels/{nid}/files").json()["tree"]["追踪"])

        res = client.post(f"/api/novels/{nid}/story-tracking", json={
            "chapter": 1,
            "summary": "林砚在演武场立威。",
            "changes": {
                "next_chapter_commitments": ["第2章让长老注意到林砚"],
                "timeline_events": [{
                    "id": "E001", "chapter": 1, "objective_fact": "林砚立威",
                    "reader_knowledge": "林砚立威", "reveal_status": "已揭示",
                }],
            },
        })
        assert res.status_code == 200, res.text
        assert res.json()["last_chapter"] == 1

        context = client.get(f"/api/novels/{nid}/file", params={"path": "追踪/上下文.md"}).json()
        assert "第2章让长老注意到林砚" in context["content"]
        assert "林砚在演武场立威" in context["content"]

        check = client.post(f"/api/novels/{nid}/story-check", json={
            "chapter": 1, "text": "第1章 甲\n他走进门，屋里的人齐齐转头",
        }).json()
        assert check["status"] == "block"
        assert any(i["kind"] == "truncated_ending" for i in check["issues"])

        guard = client.get(f"/api/novels/{nid}/story-state").json()["guard"]
        assert guard["chapter"] == 2
        assert guard["status"] in ("ok", "warn")

        # Checkpoints include and restore 追踪/ files.
        raw = workspace.dump_checkpoint(nid)
        story_state.update_tracking(nid, 1, "被改掉的摘要。")
        assert workspace.load_checkpoint(nid, raw)
        restored = story_state.ensure_tracking(nid)
        assert restored["chapter_records"]["1"]["summary"] == "林砚在演武场立威。"
    finally:
        client.delete(f"/api/novels/{nid}")


def test_agent_context_block_includes_story_guard_and_prompts_reference_workflow():
    block = agent._context_block({
        "mode": "fast",
        "story_guard": {
            "chapter": 2,
            "status": "block",
            "blocking": ["第2章缺少可执行的章节细纲"],
            "warnings": ["第1章尚未入账"],
            "suggestions": ["先补细纲"],
            "status_card": "# 续写上下文\n## 当前位置\n- 场景：演武场",
        },
    })
    assert "写作工程守则" in block
    assert "阻断项" in block
    assert "第2章缺少可执行的章节细纲" in block
    assert "第1章尚未入账" in block
    assert "续写状态卡" in block
    assert "演武场" in block
    assert "story_pre_write" in agent.FAST_SYSTEM
    assert "update_story_tracking" in agent.DEEP_SYSTEM
