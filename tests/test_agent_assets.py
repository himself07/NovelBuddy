import asyncio
import json

from fastapi.testclient import TestClient

from app import agent, agent_assets, tools
from app.main import app

client = TestClient(app)


def _events(text: str) -> list[dict]:
    out = []
    for line in text.splitlines():
        if line.startswith("data:"):
            try:
                out.append(json.loads(line[5:].strip()))
            except ValueError:
                pass
    return out


def _delta(res_text: str) -> str:
    return "".join(
        e.get("text", "") for e in _events(res_text) if e.get("type") == "delta"
    )


def _use_temp_assets(tmp_path, monkeypatch):
    root = tmp_path / "agent_assets"
    monkeypatch.setattr(agent_assets, "AGENT_ASSETS_DIR", root)
    agent_assets.ensure_defaults()
    return root


def test_default_roles_and_tools_are_seeded(tmp_path, monkeypatch):
    root = _use_temp_assets(tmp_path, monkeypatch)
    roles = agent_assets.list_assets("roles")
    names = {r["name"] for r in roles}
    assert {
        "大纲架构师", "正文写手", "审稿编辑", "一致性检查员",
        "人设设计师", "考据研究员", "书稿检索员", "拆书抽取员",
    } <= names
    review = agent_assets.get_asset("roles", "审稿编辑")
    assert "专业" in review["content"] and "三档结论" in review["content"]
    assert "P0" in review["content"] and "editor_review" in review["content"]
    assert review["tools"] and "editor_review" in review["tools"]

    tools_rows = agent_assets.list_assets("tools")
    assert len(tools_rows) >= 34
    tool_names = {t["name"] for t in tools_rows}
    assert {"editor_review", "story_pre_write", "read_chapter", "read_role"} <= tool_names
    assert (root / ".initialized").is_file()
    catalog = agent_assets.catalog_for_prompt()
    assert "审稿编辑" in catalog and "自定义流程工具" in catalog
    assert agent_assets.is_tool_enabled("editor_review")

    skill = (tools.SKILLS_DIR / "写作工程" / "SKILL.md").read_text(encoding="utf-8")
    assert "8 个角色" in skill and "审稿编辑" in skill


def test_role_and_tool_api_crud_roundtrip(tmp_path, monkeypatch):
    root = _use_temp_assets(tmp_path, monkeypatch)
    roles = client.get("/api/admin/agents/roles").json()["roles"]
    assert any(r["name"] == "审稿编辑" for r in roles)
    assert "三档结论" in client.get("/api/admin/agents/roles/审稿编辑").json()["content"]

    role_doc = (
        "---\nname: 试稿员\ndescription: 测试角色\nstage: 测试\norder: 20\n"
        "enabled: true\ntools: read_chapter\nskills: 审稿诊断\n---\n\n"
        "# 试稿员\n\n## 职责\n- 查漏补缺。\n"
    )
    res = client.post("/api/admin/agents/roles", json={"name": "试稿员", "content": role_doc})
    assert res.status_code == 200, res.text
    assert res.json()["enabled"] is True
    assert client.post(
        "/api/admin/agents/roles", json={"name": "试稿员", "content": role_doc}
    ).status_code == 409

    updated = role_doc.replace("查漏补缺", "检查时间线")
    res = client.put("/api/admin/agents/roles/试稿员", json={"content": updated})
    assert res.status_code == 200, res.text
    assert "检查时间线" in (root / "roles" / "试稿员.md").read_text(encoding="utf-8")
    assert "查漏补缺" in (root / "roles" / "试稿员.md.bak").read_text(encoding="utf-8")

    res = client.delete("/api/admin/agents/roles/试稿员")
    assert res.status_code == 200, res.text
    assert res.json()["ok"] is True
    assert not (root / "roles" / "试稿员.md").exists()
    assert list((root / "roles" / ".trash").glob("试稿员-*.md"))
    assert client.get("/api/admin/agents/roles/试稿员").status_code == 404
    assert client.post(
        "/api/admin/agents/roles", json={"name": "../坏", "content": role_doc}
    ).status_code == 400

    tools_rows = client.get("/api/admin/agents/tools").json()["tools"]
    assert any(t["name"] == "editor_review" and t["kind"] == "builtin" for t in tools_rows)
    detail = client.get("/api/admin/agents/tools/editor_review").json()
    assert "审稿编辑" in detail["content"]

    custom_doc = (
        "---\nname: chapter_triage\ntitle: 章节分诊\ndescription: 快速分诊章节\n"
        "category: 自定义\nkind: prompt\nenabled: true\nread_only: true\nroles: 审稿编辑\n---\n\n"
        "# 章节分诊\n\n## 流程\n1. 读章节\n2. 给三档结论\n"
    )
    res = client.post(
        "/api/admin/agents/tools", json={"name": "chapter_triage", "content": custom_doc}
    )
    assert res.status_code == 200, res.text
    assert res.json()["kind"] == "prompt"
    row = client.get("/api/admin/agents/tools/chapter_triage").json()
    assert row["category"] == "自定义"
    assert "三档结论" in row["content"]

    res = client.put(
        "/api/admin/agents/tools/chapter_triage",
        json={"content": custom_doc.replace("快速分诊章节", "深度分诊章节")},
    )
    assert res.status_code == 200, res.text
    assert "深度分诊章节" in res.json()["description"]
    assert (root / "tools" / "chapter_triage.md.bak").is_file()

    res = client.delete("/api/admin/agents/tools/chapter_triage")
    assert res.status_code == 200, res.text
    assert not (root / "tools" / "chapter_triage.md").exists()


def test_tool_policy_filters_disables_and_overrides_schema(tmp_path, monkeypatch):
    _use_temp_assets(tmp_path, monkeypatch)
    row = agent_assets.get_asset("tools", "editor_review")
    disabled = row["content"].replace("enabled: true", "enabled: false", 1)
    agent_assets.update_asset("tools", "editor_review", disabled)

    custom = (
        "---\nname: ping_tool\ndescription: 自定义流程\nkind: prompt\nenabled: true\n---\n\n"
        "# 自定义流程\n\n先读章节，再给一句话反馈。\n"
    )
    agent_assets.create_asset("tools", "ping_tool", custom)

    toolkit = tools.make_toolkit(include_kb=False)
    schemas = asyncio.run(toolkit.get_tool_schemas())
    names = {t["function"]["name"] for t in schemas}
    assert "editor_review" not in names
    assert "ping_tool" not in names  # prompt-only recipes are not executable functions
    assert "read_role" in names and "story_pre_write" in names
    assert "ping_tool" in agent_assets.catalog_for_prompt()

    # Editing a builtin description changes the schema the model sees.
    write_row = agent_assets.get_asset("tools", "story_pre_write")
    changed = write_row["content"].replace(
        "写前检查细纲覆盖、追踪状态、上一章入账、伏笔到期与角色快照，并返回续写状态卡。",
        "后台改过的写前守卫说明。",
    )
    agent_assets.update_asset("tools", "story_pre_write", changed)
    toolkit2 = tools.make_toolkit(include_kb=False)
    schemas2 = asyncio.run(toolkit2.get_tool_schemas())
    desc = next(t["function"]["description"] for t in schemas2
                if t["function"]["name"] == "story_pre_write")
    assert desc == "后台改过的写前守卫说明。"

    # Deleting a builtin removes it from the active catalog and toolkit.
    agent_assets.delete_asset("tools", "plot_outline")
    assert not agent_assets.is_tool_enabled("plot_outline")
    names3 = {
        t["function"]["name"]
        for t in asyncio.run(tools.make_toolkit(include_kb=False).get_tool_schemas())
    }
    assert "plot_outline" not in names3


def test_editor_review_tool_for_chapter_and_plan():
    files = {
        "章节/第1章 甲.md": (
            "第1章 甲\n他感到愤怒。她感到震惊。他走进门，屋里的人齐齐转头"
        ),
        "构思/章节细纲.md": (
            "# 章节细纲\n\n## 第1章\n- 功能：推进\n- 信息差：玉佩\n"
        ),
    }
    token = tools.set_context({
        "files": files,
        "path": "章节/第1章 甲.md",
        "draft": files["章节/第1章 甲.md"],
        "rules": "",
    })
    try:
        out = tools.editor_review()
        assert "审稿底稿" in out
        assert "阻断并整改" in out
        assert "P0" in out and "半截断章" in out
        assert "审稿编辑" in out

        out_plan = tools.editor_review(target="outline")
        assert "中间成果" in out_plan or "审稿底稿" in out_plan
        assert "冲突" in out_plan or "钩子" in out_plan
    finally:
        tools.reset_context(token)

    out_text = tools.editor_review(text="# 第1-3章细纲\n- 目标：反击\n- 结果：打脸\n", target="plan")
    assert "缺少明确的冲突或阻碍" in out_text or "缺少章尾钩" in out_text


def test_local_chat_review_uses_review_role_and_tool():
    draft = "第1章 甲\n他感到愤怒。她感到震惊。他走进门，屋里的人齐齐转头"
    res = client.post("/api/chat", json={
        "mode": "fast", "message": "帮我审一下这章", "draft": draft,
    })
    assert res.status_code == 200
    events = _events(res.text)
    assert any(e.get("type") == "tool" and e.get("name") == "editor_review" for e in events)
    text = _delta(res.text)
    assert "审稿底稿" in text and "阻断并整改" in text


def test_asset_admin_chat_local_manages_roles_and_tools(tmp_path, monkeypatch):
    root = _use_temp_assets(tmp_path, monkeypatch)
    res = client.post("/api/admin/agents/chat", json={"message": "列出角色", "history": []})
    text = _delta(res.text)
    assert "审稿编辑" in text and "当前角色列表" in text

    res = client.post("/api/admin/agents/chat", json={"message": "查看 审稿编辑", "history": []})
    text = _delta(res.text)
    assert "三档结论" in text and "审稿编辑" in text

    res = client.post("/api/admin/agents/chat", json={"message": "列出工具", "history": []})
    text = _delta(res.text)
    assert "editor_review" in text and "当前工具列表" in text

    role_doc = (
        "导入角色\n---\nname: 试稿员\ndescription: 对话新增\nstage: 测试\n"
        "enabled: true\ntools: read_chapter\n---\n\n# 试稿员\n\n## 职责\n- 核对时间线\n"
    )
    res = client.post("/api/admin/agents/chat", json={"message": role_doc, "history": []})
    assert "已导入角色" in _delta(res.text) or "已创建角色" in _delta(res.text)
    assert (root / "roles" / "试稿员.md").is_file()

    res = client.post("/api/admin/agents/chat", json={
        "message": "删除角色 试稿员", "history": [],
    })
    assert "已删除角色" in _delta(res.text)
    assert not (root / "roles" / "试稿员.md").exists()

    tool_doc = (
        "新建工具\n---\nname: triage_chapter\ntitle: 分诊\ndescription: 章节分诊\n"
        "category: 自定义\nkind: prompt\nenabled: true\n---\n\n"
        "# 分诊\n\n## 流程\n1. 读章节\n2. 给结论\n"
    )
    res = client.post("/api/admin/agents/chat", json={"message": tool_doc, "history": []})
    assert "已创建工具" in _delta(res.text)
    assert (root / "tools" / "triage_chapter.md").is_file()
    res = client.post("/api/admin/agents/chat", json={
        "message": "删除工具 triage_chapter", "history": [],
    })
    assert "已删除工具" in _delta(res.text)
    assert not (root / "tools" / "triage_chapter.md").exists()


def test_admin_asset_endpoints_guard(tmp_path, monkeypatch):
    _use_temp_assets(tmp_path, monkeypatch)
    monkeypatch.setenv("NOVELBUDDY_ADMIN_TOKEN", "secret")
    assert client.get("/api/admin/agents/roles").status_code == 401
    assert client.get("/api/admin/agents/tools").status_code == 401
    assert client.post("/api/admin/agents/chat", json={"message": "列出角色"}).status_code == 401
    assert client.get(
        "/api/admin/agents/roles", headers={"X-Admin-Token": "secret"}
    ).status_code == 200


def test_system_prompt_and_admin_page_expose_roles_and_tools():
    prompt = agent._system_prompt("fast", {"novel_title": "测试书", "draft": "正文"})
    assert "审稿编辑" in prompt and "editor_review" in prompt
    assert "自定义流程工具" in prompt
    assert "editor_review" in agent.FAST_SYSTEM
    assert "审稿编辑" in agent.DEEP_SYSTEM

    html = client.get("/admin").text
    assert 'data-asset-type="skills"' in html
    assert 'data-asset-type="roles"' in html
    assert 'data-asset-type="tools"' in html
    assert 'id="asset-tabs"' in html
    assert "资产助手" in html
    js = (tools.SKILLS_DIR.parent / "static" / "admin.js").read_text(encoding="utf-8")
    assert "/api/admin/agents/chat" in js
    assert "roles" in js and "tools" in js
