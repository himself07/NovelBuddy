"""Built-in tool metadata for the agent-asset admin console.

Execution always stays in Python (``app/tools.py``).  This catalog provides the
default editable cards (title / description / category / role mapping / body)
that are seeded into ``agent_assets/tools/`` and can be maintained from the
admin UI or by the admin agent.  Custom tools created in the UI are prompt-only
workflow recipes; they never execute arbitrary code.
"""

from __future__ import annotations

from typing import Any

TOOL_CATALOG: list[dict[str, Any]] = [
    {
        "name": "search_beats", "title": "检索知识库卡片", "category": "知识库",
        "read_only": True,
        "roles": ["大纲架构师", "正文写手", "拆书抽取员"],
        "description": "在网文知识库中检索参考卡片，支持桥段卡/故事卡/人设卡三种粒度。",
        "body": "需要灵感、同类桥段、故事蓝图或人设参考时先检索，再用 read_beat 读完整卡片；不要把参考原文照搬进作品。",
    },
    {
        "name": "read_beat", "title": "读取卡片详情", "category": "知识库",
        "read_only": True,
        "roles": ["大纲架构师", "正文写手", "拆书抽取员"],
        "description": "读取一张桥段卡/故事卡/人设卡的完整内容，包括原文场景或分步剧情。",
        "body": "先用 search_beats 找到 beat_id，再读取详情；提取结构而不是搬运句子。",
    },
    {
        "name": "read_beats", "title": "批量读取卡片详情", "category": "知识库",
        "read_only": True,
        "roles": ["大纲架构师", "正文写手", "拆书抽取员"],
        "description": "一次读取多张桥段卡/故事卡/人设卡的完整内容，节省工具调用轮次。",
        "body": "命中多张卡时一次传入多个 beat_id（逗号或换行分隔），不要逐张调用 read_beat；超出预算会提示剩余卡片。",
    },
    {
        "name": "kb_overview", "title": "知识库概览", "category": "知识库",
        "read_only": True, "roles": ["大纲架构师", "拆书抽取员"],
        "description": "查看知识库规模、收录作品和三类卡片分布。",
        "body": "需要确认知识库是否有内容或解释分类规模时使用。",
    },
    {
        "name": "list_beat_types", "title": "爽点分类体系", "category": "知识库",
        "read_only": True, "roles": ["大纲架构师", "正文写手"],
        "description": "列出爽点分类体系及每种类型的定义、机制与迁移模板。",
        "body": "不确定该检索什么爽点类型或需要向作者解释分类时调用。",
    },
    {
        "name": "analyze_draft", "title": "草稿爽点诊断", "category": "正文",
        "read_only": True, "roles": ["正文写手", "审稿编辑", "一致性检查员"],
        "description": "诊断草稿的爽点密度、节奏与类型分布，指出该补或该压缩的位置。",
        "body": "只做规则级节奏扫描；审稿结论还要结合人物动机、伏笔与平台要求判断。",
    },
    {
        "name": "read_draft", "title": "读取编辑器正文", "category": "正文",
        "read_only": True, "roles": ["正文写手", "审稿编辑", "一致性检查员"],
        "description": "读取编辑器全文或当前选中内容，支持分页。",
        "body": "改稿前先读目标全文；不要凭摘录重写整章。",
    },
    {
        "name": "list_chapters", "title": "列出作品章节", "category": "章节",
        "read_only": True, "roles": ["正文写手", "审稿编辑", "书稿检索员"],
        "description": "列出当前作品的章节序号、标题、字数与文件路径。",
        "body": "改某一章、审某一章或引用章节序号前先调用。",
    },
    {
        "name": "read_chapter", "title": "读取指定章节", "category": "章节",
        "read_only": True, "roles": ["正文写手", "审稿编辑", "一致性检查员", "书稿检索员"],
        "description": "读取某一章的完整正文（含标题行），支持分页。",
        "body": "章节序号从 0 开始，来自 list_chapters。",
    },
    {
        "name": "read_chapters", "title": "批量读取章节", "category": "章节",
        "read_only": True, "roles": ["正文写手", "审稿编辑", "一致性检查员", "书稿检索员"],
        "description": "一次读取多章正文（含标题行），支持序号区间、分页和总字数预算。",
        "body": "需要读 2 章及以上时优先用本工具：indices 支持 \"0-2,5\"，留空读全部章节；不要逐章循环调用 read_chapter。",
    },
    {
        "name": "list_files", "title": "列出工作区文件", "category": "工作区",
        "read_only": True, "roles": ["正文写手", "大纲架构师", "人设设计师", "书稿检索员"],
        "description": "列出章节/构思/记忆/追踪工作区文件与路径。",
        "body": "不确定文件路径时先看清单，不要猜路径。",
    },
    {
        "name": "read_file", "title": "读取工作区文件", "category": "工作区",
        "read_only": True, "roles": ["正文写手", "大纲架构师", "人设设计师", "考据研究员", "书稿检索员"],
        "description": "读取工作区里的一个文件（章节/构思/记忆/追踪），支持分页。",
        "body": "长文件分页读；上下文已有筛选摘要时只读需要的部分。",
    },
    {
        "name": "read_files", "title": "批量读取工作区文件", "category": "工作区",
        "read_only": True, "roles": ["正文写手", "大纲架构师", "人设设计师", "考据研究员", "书稿检索员"],
        "description": "一次读取多个工作区文件或整个目录（如 构思/、记忆/），支持分页和总字数预算。",
        "body": "需要读 2 个及以上文件时优先用本工具：paths 用逗号/换行分隔，也可直接写目录名；不要逐个调用 read_file。",
    },
    {
        "name": "write_file", "title": "改写工作区文件", "category": "工作区",
        "read_only": False, "roles": ["正文写手", "大纲架构师", "人设设计师", "一致性检查员"],
        "description": "提交工作区文件的完整新内容，以逐段差异交给作者确认。",
        "body": "只写发生变化的内容并说明原因；不要整份重写无变化的记忆。",
    },
    {
        "name": "create_file", "title": "新建工作区文件", "category": "工作区",
        "read_only": False, "roles": ["大纲架构师", "人设设计师", "正文写手"],
        "description": "在工作区新建 md 文件，由作者确认后写入。",
        "body": "文件名遵循现有目录约定：构思/、记忆/ 或 章节/第X章 标题.md。",
    },
    {
        "name": "delete_file", "title": "删除工作区文件", "category": "工作区",
        "read_only": False, "roles": ["正文写手", "大纲架构师"],
        "description": "删除工作区里的一个文件，由作者确认后生效。",
        "body": "只在作者明确要求时调用；删除章节优先用 delete_chapter。",
    },
    {
        "name": "workspace_status", "title": "检查空模板", "category": "工作区",
        "read_only": True, "roles": ["大纲架构师", "人设设计师"],
        "description": "检查构思/记忆哪些文件还是空模板，决定是否先做设定采集。",
        "body": "新书开局或文件为空时先调用，再按设定采集访谈补齐。",
    },
    {
        "name": "recall", "title": "按需回忆设定", "category": "检索",
        "read_only": True, "roles": ["正文写手", "审稿编辑", "一致性检查员", "考据研究员", "书稿检索员"],
        "description": "在构思与记忆中按相关性检索事实与出处。",
        "body": "需要某个角色、道具、事件或伏笔的细节时使用，不要要求整份加载。",
    },
    {
        "name": "search_book", "title": "全书正文检索", "category": "检索",
        "read_only": True, "roles": ["审稿编辑", "一致性检查员", "考据研究员", "书稿检索员"],
        "description": "在本书正文中全文检索，返回章节、片段和位置。",
        "body": "核对前文事实、伏笔和角色出场时使用，不要凭印象回答。",
    },
    {
        "name": "consistency_check", "title": "机械一致性检查", "category": "检查",
        "read_only": True, "roles": ["审稿编辑", "一致性检查员"],
        "description": "检查章节序号、标题格式、标点混用、超长段落和本书禁用词。",
        "body": "只覆盖机械问题；人物 OOC、因果和设定自洽仍需阅读判断。",
    },
    {
        "name": "web_search", "title": "联网搜索", "category": "检索",
        "read_only": True, "roles": ["考据研究员", "大纲架构师"],
        "description": "查询时效性信息、平台规则、榜单、新词和可查证事实。",
        "body": "结果必须带链接；剧情设定人物关系用 search_book，不要联网搜。",
    },
    {
        "name": "plot_outline", "title": "生成分章大纲", "category": "规划",
        "read_only": True, "roles": ["大纲架构师"],
        "description": "基于灵感种子生成分章大纲，并在深度模式嵌入同类爽点参考。",
        "body": "生成的是候选骨架，最终剧情走向由作者拍板。",
    },
    {
        "name": "story_pre_write", "title": "写作工程写前守卫", "category": "追踪",
        "read_only": True, "roles": ["大纲架构师", "正文写手"],
        "description": "写前检查细纲覆盖、追踪状态、上一章入账、伏笔到期与角色快照，并返回续写状态卡。",
        "body": "写新章/续写/大改前必须调用；返回阻断时先停笔解决，不要硬写。",
    },
    {
        "name": "story_post_check", "title": "写作工程写后体检", "category": "追踪",
        "read_only": True, "roles": ["正文写手", "审稿编辑", "一致性检查员"],
        "description": "扫描半截断章、引号不配对、大纲词漏入正文、AI 腔和段落问题。",
        "body": "写完或改完一章后调用；有阻断项先修正再交付。",
    },
    {
        "name": "update_story_tracking", "title": "更新追踪状态", "category": "追踪",
        "read_only": False, "roles": ["正文写手", "大纲架构师"],
        "description": "更新追踪/追踪状态.json（章节摘要、伏笔、时间线、角色快照、承诺）并刷新派生视图。",
        "body": "不要手改追踪/上下文.md 等派生文件；摘要写清变化、后果与谁知道/不知道。",
    },
    {
        "name": "match_story_cards", "title": "匹配故事卡", "category": "知识库",
        "read_only": True, "roles": ["大纲架构师", "正文写手", "拆书抽取员"],
        "description": "核心创作流程第一步：先匹配故事卡，命中后读取故事卡并改编，再用桥段卡细化单章爽点。",
        "body": "规划卷/多章剧情/开书/卡文找骨架时先调用；命中后用 read_beat 读完整故事卡，再按「故事卡改编」换掉人物/世界观/事件，最后用 search_beats(kind=\"trope\") 匹配桥段卡。",
    },
    {
        "name": "update_story_card", "title": "编辑故事卡", "category": "知识库",
        "read_only": False, "roles": ["大纲架构师", "拆书抽取员", "审稿编辑"],
        "description": "编辑故事卡字段（标题/梗概/目标/结局/10+剧情点/明暗线/影响/原文引用/标签/强度）。",
        "body": "用户要求修改某张故事卡时使用；先用 read_beat 读完整内容，再只提交要改的字段；至少保留 10 个剧情点。",
    },
    {
        "name": "editor_review", "title": "审稿编辑规则体检", "category": "审稿",
        "read_only": True,
        "roles": ["审稿编辑"],
        "description": "对中间稿（大纲/细纲/人设/开篇方案）或最终章节做规则体检与审稿底稿生成。",
        "body": "给出规则证据与问题清单；审稿编辑需结合内容给出专业判断，不能只复述清单。",
    },
    {
        "name": "propose_edit", "title": "提交改稿提案", "category": "正文",
        "read_only": False, "roles": ["正文写手", "审稿编辑", "一致性检查员"],
        "description": "把改稿提交到编辑器，逐段差异由作者接受或拒绝。",
        "body": "审稿默认只出意见；只有作者明确要求修改时才提交改稿。",
    },
    {
        "name": "propose_chapter_edits", "title": "批量提交定向改稿", "category": "正文",
        "read_only": False, "roles": ["正文写手", "审稿编辑", "一致性检查员"],
        "description": "一次提交一章或多章的定向改稿提案，每章给出完整新文本（含标题行）。",
        "body": "作者点名某章或某几章修改时优先使用：严格按作者指令只改点名章节，不擅自改未点名章节/主线/人设/结局；多章只占一次工具调用。提交后同一轮必须同步更新受影响的 记忆/ 文件。",
    },
    {
        "name": "add_chapter", "title": "新增章节", "category": "章节",
        "read_only": False, "roles": ["正文写手", "大纲架构师"],
        "description": "在作品中新增一章，提交为改稿提案由作者确认。",
        "body": "章节标题遵循现有命名习惯，内容不能只有占位句。",
    },
    {
        "name": "delete_chapter", "title": "删除章节", "category": "章节",
        "read_only": False, "roles": ["正文写手"],
        "description": "删除一章，提交为改稿提案由作者确认。",
        "body": "只在作者明确要求时调用；全书只剩一章时拒绝。",
    },
    {
        "name": "batch_replace", "title": "全书批量替换", "category": "正文",
        "read_only": False, "roles": ["正文写手", "一致性检查员"],
        "description": "对全书或指定章节批量替换文字，提交为改稿提案。",
        "body": "改名、统一称谓、删口头禅时用；大范围替换不要逐章 propose_edit。",
    },
    {
        "name": "save_inspiration", "title": "保存灵感", "category": "灵感",
        "read_only": False, "roles": ["大纲架构师", "正文写手", "人设设计师"],
        "description": "把灵感或结构方案存入灵感本。",
        "body": "作者认可某个方案后保存，标题简短具体并带标签。",
    },
    {
        "name": "list_skills", "title": "列出技能", "category": "技能",
        "read_only": True, "roles": ["大纲架构师", "正文写手", "审稿编辑", "一致性检查员"],
        "description": "列出 skills/ 下的技能及描述。",
        "body": "不确定该参考哪份方法论时先查看。",
    },
    {
        "name": "read_skill", "title": "读取技能文档", "category": "技能",
        "read_only": True, "roles": ["大纲架构师", "正文写手", "审稿编辑", "一致性检查员"],
        "description": "读取一个技能的完整 SKILL.md。",
        "body": "按需读取当前任务相关技能，不要一次加载全部技能。",
    },
    {
        "name": "list_skill_resources", "title": "列出技能参考资源", "category": "技能",
        "read_only": True, "roles": ["大纲架构师", "正文写手"],
        "description": "列出技能目录里的参考资源（如题材包）。",
        "body": "先看索引再按节读取，避免整包加载。",
    },
    {
        "name": "read_skill_resource", "title": "读取技能参考资源", "category": "技能",
        "read_only": True, "roles": ["大纲架构师", "正文写手"],
        "description": "读取技能目录下的 md/json/txt/yaml 参考资源。",
        "body": "排纲读题材包 1-3 节，写正文读 4-5 节。",
    },
    {
        "name": "write_skill", "title": "更新技能", "category": "技能",
        "read_only": False, "roles": ["大纲架构师"],
        "description": "覆盖已有技能的 SKILL.md，旧版自动备份为 SKILL.md.bak。",
        "body": "修改前必须先 read_skill 读原文。",
    },
    {
        "name": "list_roles", "title": "列出专职角色", "category": "角色",
        "read_only": True,
        "roles": ["大纲架构师", "正文写手", "审稿编辑", "一致性检查员", "人设设计师", "考据研究员", "书稿检索员", "拆书抽取员"],
        "description": "列出已启用的专职角色、职责摘要、阶段与主要工具。",
        "body": "任务跨阶段或不明确该用哪个角色时先调用。",
    },
    {
        "name": "read_role", "title": "读取角色职责", "category": "角色",
        "read_only": True,
        "roles": ["大纲架构师", "正文写手", "审稿编辑", "一致性检查员", "人设设计师", "考据研究员", "书稿检索员", "拆书抽取员"],
        "description": "读取一个专职角色的完整职责、工作方法、输入输出和边界。",
        "body": "切换角色帽子前先读取完整职责，不要把多个角色职责混在一起。",
    },
    {
        "name": "list_tool_defs", "title": "列出工具定义", "category": "工具",
        "read_only": True, "roles": [],
        "description": "列出可用工具定义（内置工具与自定义流程工具）。",
        "body": "查看当前启用的工具、类别和自定义流程工具。",
    },
    {
        "name": "read_tool_def", "title": "读取工具说明", "category": "工具",
        "read_only": True, "roles": [],
        "description": "读取一个工具的完整说明与使用边界，尤其是自定义流程工具。",
        "body": "执行自定义流程工具前先读取完整步骤，再用内置工具按流程执行。",
    },
    {
        "name": "write_role", "title": "更新角色", "category": "管理",
        "read_only": False, "roles": [],
        "description": "覆盖已有角色的 Markdown 配置，旧版自动备份。",
        "body": "仅后台资产助手使用；修改前必须先 read_role。",
    },
    {
        "name": "create_role", "title": "新建角色", "category": "管理",
        "read_only": False, "roles": [],
        "description": "新建一个专职角色 Markdown 配置。",
        "body": "仅后台资产助手使用；角色名不能与现有角色重复。",
    },
    {
        "name": "delete_role", "title": "删除角色", "category": "管理",
        "read_only": False, "roles": [],
        "description": "删除一个专职角色，移入 .trash 备份。",
        "body": "仅后台资产助手使用；只在用户明确要求时调用。",
    },
    {
        "name": "write_tool_def", "title": "更新工具定义", "category": "管理",
        "read_only": False, "roles": [],
        "description": "覆盖已有工具定义的 Markdown 配置，旧版自动备份。",
        "body": "仅后台资产助手使用；内置工具修改说明/启用/角色映射，自定义工具可修改流程正文。",
    },
    {
        "name": "create_tool_def", "title": "新建流程工具", "category": "管理",
        "read_only": False, "roles": [],
        "description": "新建一个自定义流程工具（提示词模板，不执行任意代码）。",
        "body": "仅后台资产助手使用；流程必须能通过现有内置工具完成。",
    },
    {
        "name": "delete_tool_def", "title": "删除工具定义", "category": "管理",
        "read_only": False, "roles": [],
        "description": "删除一个工具定义（内置工具将被停用，移入 .trash 备份）。",
        "body": "仅后台资产助手使用；只在用户明确要求时调用。",
    },
    {
        "name": "create_skill", "title": "新建技能", "category": "管理",
        "read_only": False, "roles": [],
        "description": "新建一个技能目录与 SKILL.md。",
        "body": "仅后台资产助手使用。",
    },
    {
        "name": "import_skill", "title": "导入技能", "category": "管理",
        "read_only": False, "roles": [],
        "description": "导入外部粘贴的技能文档并整理 frontmatter。",
        "body": "仅后台资产助手使用。",
    },
    {
        "name": "delete_skill", "title": "删除技能", "category": "管理",
        "read_only": False, "roles": [],
        "description": "删除一个技能，移入 skills/.trash 备份。",
        "body": "仅后台资产助手使用；只在用户明确要求时调用。",
    },
]

CATALOG_BY_NAME: dict[str, dict[str, Any]] = {row["name"]: row for row in TOOL_CATALOG}

# Backward-friendly ordering and metadata lookup.
def catalog_entry(name: str) -> dict[str, Any] | None:
    return CATALOG_BY_NAME.get(name)
