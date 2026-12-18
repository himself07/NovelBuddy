from app import tools
from app.config import SKILLS_DIR


def test_new_skills_have_frontmatter():
    for name in ("技能优化", "设定采集", "构思初始化", "记忆初始化", "连续性维护"):
        path = SKILLS_DIR / name / "SKILL.md"
        text = path.read_text(encoding="utf-8")
        assert text.startswith("---")
        assert f"name: {name}" in text
        assert "description:" in text


def test_all_skills_have_matching_frontmatter_and_sources():
    folders = [p for p in sorted(SKILLS_DIR.iterdir())
               if p.is_dir() and (p / "SKILL.md").is_file()]
    names = [p.name for p in folders]
    assert {"去AI味", "审稿诊断", "连贯性体检", "拆文拆书", "章节创作流程"} <= set(names)
    for folder in folders:
        text = (folder / "SKILL.md").read_text(encoding="utf-8")
        assert text.startswith("---"), folder.name
        head = text.split("---", 2)[1]
        assert f"name: {folder.name}" in head, folder.name
        assert "description:" in head, folder.name
        assert len(text.splitlines()) >= 20, folder.name
    sources = SKILLS_DIR / "SOURCES.md"
    assert sources.is_file()
    source_text = sources.read_text(encoding="utf-8")
    for repo in (
        "zenstory-ai/oh-story-claudecode",
        "tance-mang/chinese-webnovel-skills",
        "PenglongHuang/chinese-novelist-skill",
        "lulong-22/novel-writer-skill",
        "xifeng-novel/novel-doctor",
    ):
        assert repo in source_text
        assert "MIT" in source_text


def test_skill_tools_read_write_with_backup(tmp_path, monkeypatch):
    skills = tmp_path / "skills"
    folder = skills / "测试技能"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(
        "---\nname: 测试技能\ndescription: 旧的\n---\n\n# 旧内容\n", encoding="utf-8")
    monkeypatch.setattr(tools, "SKILLS_DIR", skills)

    assert "测试技能" in tools.list_skills()
    assert "旧内容" in tools.read_skill("测试技能")
    assert "没有这个技能" in tools.read_skill("不存在")

    out = tools.write_skill(
        "测试技能",
        "---\nname: 测试技能\ndescription: 新的\n---\n\n# 新内容\n",
    )
    assert "已更新" in out
    assert "新内容" in (folder / "SKILL.md").read_text(encoding="utf-8")
    assert "旧内容" in (folder / "SKILL.md.bak").read_text(encoding="utf-8")
    assert "frontmatter" in tools.write_skill("测试技能", "没有 frontmatter")


def test_workspace_status_flags_templates():
    token = tools.set_context({"files": {
        "构思/作品大纲.md": "# 作品大纲\n\n## 一句话故事\n\n## 主线\n",
        "记忆/主角状态.md": "# 主角状态\n\n- 当前地点：青石镇\n- 等级：炼气三层\n- 目标：查清灭门真相\n",
    }})
    try:
        out = tools.workspace_status()
        assert "构思/作品大纲.md：空/模板" in out
        assert "记忆/主角状态.md：已填写" in out
        assert "设定采集" in out
    finally:
        tools.reset_context(token)


def test_workspace_status_without_files():
    token = tools.set_context({})
    try:
        assert "没有文件工作区" in tools.workspace_status()
    finally:
        tools.reset_context(token)
