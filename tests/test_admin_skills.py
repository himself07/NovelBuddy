import json

from fastapi.testclient import TestClient

from app import db, skills_store, tools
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


def _use_temp_skills(tmp_path, monkeypatch):
    root = tmp_path / "skills"
    root.mkdir(parents=True)
    monkeypatch.setattr(skills_store, "SKILLS_DIR", root)
    monkeypatch.setattr(tools, "SKILLS_DIR", root)
    return root


def test_admin_skill_crud_roundtrip(tmp_path, monkeypatch):
    root = _use_temp_skills(tmp_path, monkeypatch)
    content = "---\nname: 测试技能\ndescription: 旧的描述\n---\n\n# 旧内容\n"
    res = client.post("/api/admin/skills", json={"name": "测试技能", "content": content})
    assert res.status_code == 200, res.text
    created = res.json()
    assert created["name"] == "测试技能"
    assert created["description"] == "旧的描述"

    listing = client.get("/api/admin/skills").json()
    assert any(s["name"] == "测试技能" for s in listing["skills"])

    detail = client.get("/api/admin/skills/测试技能").json()
    assert "旧内容" in detail["content"]

    new_content = "---\nname: 测试技能\ndescription: 新的描述\n---\n\n# 新内容\n"
    res = client.put("/api/admin/skills/测试技能", json={"content": new_content})
    assert res.status_code == 200, res.text
    assert "新内容" in (root / "测试技能" / "SKILL.md").read_text(encoding="utf-8")
    assert "旧内容" in (root / "测试技能" / "SKILL.md.bak").read_text(encoding="utf-8")

    # Editing a skill needs valid frontmatter.
    assert client.put("/api/admin/skills/测试技能", json={"content": "无头文件"}).status_code == 400

    res = client.delete("/api/admin/skills/测试技能")
    assert res.status_code == 200, res.text
    assert res.json()["ok"] is True
    assert not (root / "测试技能").exists()
    assert list((root / ".trash").iterdir())
    assert all(s["name"] != "测试技能" for s in client.get("/api/admin/skills").json()["skills"])


def test_admin_skill_import_adds_frontmatter(tmp_path, monkeypatch):
    root = _use_temp_skills(tmp_path, monkeypatch)
    res = client.post("/api/admin/skills/import", json={
        "content": "# 黄金三章\n\n开篇三章要快速建立主角目标和第一波冲突。\n\n## 步骤\n1. 先定钩子\n2. 再定冲突\n",
    })
    assert res.status_code == 200, res.text
    skill = res.json()
    assert skill["name"] == "黄金三章"
    text = (root / "黄金三章" / "SKILL.md").read_text(encoding="utf-8")
    assert text.startswith("---")
    assert "name: 黄金三章" in text
    assert "description:" in text
    assert "先定钩子" in text

    # Import with explicit name and frontmatter name mismatch is normalized to directory name.
    res = client.post("/api/admin/skills/import", json={
        "name": "冲突设计",
        "content": "---\nname: 别的名字\ndescription: 冲突设计说明\n---\n\n# 冲突\n",
    })
    assert res.status_code == 200, res.text
    assert "name: 冲突设计" in (root / "冲突设计" / "SKILL.md").read_text(encoding="utf-8")


def test_admin_skill_validation_and_guard(tmp_path, monkeypatch):
    _use_temp_skills(tmp_path, monkeypatch)
    assert client.post("/api/admin/skills", json={"name": "../坏", "content": "---\nname: x\n---\n"}).status_code == 400
    assert client.get("/api/admin/skills/不存在").status_code == 404

    monkeypatch.setenv("NOVELBUDDY_ADMIN_TOKEN", "secret")
    assert client.get("/api/admin/skills").status_code == 401
    ok = client.get("/api/admin/skills", headers={"X-Admin-Token": "secret"})
    assert ok.status_code == 200
    # Chat endpoint is guarded too.
    assert client.post("/api/admin/skills/chat", json={"message": "列出技能"}).status_code == 401


def test_skill_tools_manage_lifecycle(tmp_path, monkeypatch):
    _use_temp_skills(tmp_path, monkeypatch)
    out = tools.create_skill(
        "工具新建",
        "---\nname: 工具新建\ndescription: 工具创建的技能\n---\n\n# 内容\n",
    )
    assert "已创建" in out
    assert "工具新建" in tools.list_skills()
    assert "工具创建的技能" in tools.list_skills()
    assert "已删除" in tools.delete_skill("工具新建")
    assert "没有这个技能" in tools.delete_skill("工具新建")

    out = tools.import_skill("# 导入技能\n\n从外部粘贴进来的技能说明，用于测试。\n")
    assert "已导入" in out
    assert "导入技能" in tools.list_skills()


def test_admin_skill_chat_local_fallback(tmp_path, monkeypatch):
    root = _use_temp_skills(tmp_path, monkeypatch)
    client.post("/api/admin/skills", json={
        "name": "已有技能",
        "content": "---\nname: 已有技能\ndescription: 用来测试查询\n---\n\n# 已有技能\n\n这是正文。\n",
    })

    res = client.post("/api/admin/skills/chat", json={"message": "列出技能", "history": []})
    assert res.status_code == 200
    events = _events(res.text)
    assert any(e.get("type") == "done" for e in events)
    text = "".join(e.get("text", "") for e in events if e.get("type") == "delta")
    assert "已有技能" in text

    res = client.post("/api/admin/skills/chat", json={"message": "查看 已有技能", "history": []})
    text = "".join(
        e.get("text", "") for e in _events(res.text) if e.get("type") == "delta"
    )
    assert "这是正文" in text

    import_msg = (
        "导入技能\n---\nname: 对话导入\ndescription: 通过对话导入\n---\n\n"
        "# 对话导入\n\n这是对话中粘贴的技能文档。\n"
    )
    res = client.post("/api/admin/skills/chat", json={"message": import_msg, "history": []})
    text = "".join(
        e.get("text", "") for e in _events(res.text) if e.get("type") == "delta"
    )
    assert "已导入" in text
    assert (root / "对话导入" / "SKILL.md").is_file()

    res = client.post("/api/admin/skills/chat", json={
        "message": "删除技能 对话导入", "history": [],
    })
    text = "".join(
        e.get("text", "") for e in _events(res.text) if e.get("type") == "delta"
    )
    assert "已删除" in text
    assert not (root / "对话导入").exists()


def test_main_menu_and_admin_page_shell():
    main_html = client.get("/").text
    assert 'id="main-menu-btn"' in main_html
    assert 'href="/admin"' in main_html
    assert "管理界面" in main_html

    admin_html = client.get("/admin").text
    assert "返回工作台" in admin_html
    assert 'href="/"' in admin_html
    assert 'id="skills-list"' in admin_html
    assert 'id="skill-editor"' in admin_html
    assert 'id="skill-chat-input"' in admin_html


def test_delete_kb_novel_removes_cards_and_checkpoint():
    nid = db.new_id("novel")
    beat_id = db.new_id("beat")
    with db.db() as conn:
        conn.execute(
            "INSERT INTO novels(id,title,kind,content,word_count,status,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (nid, "待删除参考书", "kb", "正文", 2, "ready", db.now(), db.now()),
        )
        conn.execute(
            "INSERT INTO beats(id,novel_id,kind,type,title,summary,created_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (beat_id, nid, "trope", "face_slap", "旧卡", "摘要", db.now()),
        )
    res = client.delete(f"/api/novels/{nid}")
    assert res.status_code == 200
    with db.db() as conn:
        assert conn.execute("SELECT id FROM novels WHERE id=?", (nid,)).fetchone() is None
        assert conn.execute("SELECT id FROM beats WHERE novel_id=?", (nid,)).fetchone() is None
