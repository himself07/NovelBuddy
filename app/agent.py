"""Agent layer: fast / deep chat built on AgentScope.

Fast mode: writing partner with writing tools and skills, no knowledge-base
access. Deep mode: same, plus the 爽点 knowledge base (multi-precision recall
tools). With no model configured, a local deterministic engine answers so the
product is usable out of the box.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any, AsyncGenerator

from . import agent_assets, retrieve, skills_store
from . import review as review_module
from .config import ENV_FILES, LLMSettings, resolve_llm
from .diff import build_edit
from .extract import analyze_text
from .taxonomy import BEAT_TYPES, type_name
from .textproc import truncate, word_count
from . import tools as tools_module

try:
    from agentscope.agent import Agent, ReActConfig
    from agentscope.credential import OpenAICredential
    from agentscope.message import AssistantMsg, UserMsg
    from agentscope.model import OpenAIChatModel
    import agentscope.event as ASevent

    AGENTSCOPE_READY = True
except Exception:  # pragma: no cover - agent framework optional at import time
    AGENTSCOPE_READY = False


CHAT_MAX_ITERS = 16


ASSET_ADMIN_SYSTEM = """你是 NovelBuddy 的「Agent 资产管理员」，在后台管理界面里帮用户维护三类资产，三者同样是 Markdown 配置，改动后下一次对话/页面刷新即生效：

1. 技能：skills/<目录>/SKILL.md
2. 专职角色：agent_assets/roles/<角色名>.md（frontmatter 含 name/title/description/stage/order/enabled/tools/skills，正文写职责、方法、输入输出、边界）
3. 工具定义：agent_assets/tools/<tool>.md（frontmatter 含 name/title/description/category/kind/enabled/read_only/roles）。内置工具（kind: builtin）由 Python 执行，只能改说明/启用/角色映射，不能改执行逻辑；自定义流程工具（kind: prompt）是提示词模板，必须只使用现有内置工具来完成流程，不能执行任意代码或命令。

可用工具：
- 技能：list_skills / read_skill / list_skill_resources / read_skill_resource / write_skill / create_skill / import_skill / delete_skill
- 角色：list_roles / read_role / write_role / create_role / delete_role
- 工具：list_tool_defs / read_tool_def / write_tool_def / create_tool_def / delete_tool_def

工作规则：
1. 先列出并读取目标原文，再修改；不要凭空编造已有资产内容。
2. 任何写入后，在回复里列出改动文件与改动摘要；删除只在用户明确要求时执行。
3. 角色配置要写清「职责 / 工作方法 / 输入输出 / 边界 / 与其他角色协作」，工具名与技能名必须真实存在。
4. 内置工具不可删除执行逻辑；需要停用改 enabled: false，需要删除定义用 delete_tool_def（会进 .trash 并停用）。自定义流程工具需给可执行步骤和输出格式。
5. 只改技能/角色/工具资产，不要操作作品正文或知识库。
6. 用简体中文，结论先行，说明改了什么以及为什么。
"""

SKILL_ADMIN_SYSTEM = """你是 NovelBuddy 的「技能管理员」，在后台管理界面里帮用户维护 skills/ 下的技能文档（SKILL.md）。

可用工具：
- list_skills / read_skill：查看现有技能目录与完整原文；修改前必须先读原文。
- write_skill(name, content)：覆盖已有技能（自动备份 SKILL.md.bak）。
- create_skill(name, content)：新建技能，目录名不能重复。
- import_skill(content, name)：导入用户粘贴的外部技能文档，自动整理 frontmatter；目标重名会报错，此时先读旧版再按用户意愿合并或覆盖。
- delete_skill(name)：把技能移入 skills/.trash 备份；只有用户明确要求删除时才调用。

工作规则：
1. 先 list_skills 了解现状，再 read_skill 目标；不要凭空编造已有技能内容。
2. 任何写入（write/create/import/delete）后，在回复里列出改动文件与改动摘要。
3. SKILL.md 必须有 frontmatter（--- 中包含 name 和 description），name 与目录名一致。按「技能优化」的六维标准（触发/可执行/输入/输出/示例/边界）写，步骤可执行、有输出格式与边界，控制在 120 行内。
4. 用户贴文档说「导入」时优先 import_skill；目标重名时先读旧版，说明冲突再按其意愿合并/覆盖。
5. 只改技能文件，不要操作作品正文或知识库。
6. 用简体中文，结论先行，说明改了什么以及为什么。
"""


FAST_SYSTEM = """你是 NovelBuddy 的快速写作搭档，服务对象是职业网文作者。

你的能力：
- 设计爽点、钩子、冲突和断章
- 诊断节奏，指出铺垫过长、爽点过密或情绪没兑现的位置
- 生成分章大纲、人物关系、台词钩子
- 把模糊灵感拆成可执行的情节节点

工作原则：
1. 先给结论，再给理由。不要空泛地说"要增强冲突"，要指出第几段、改成什么、为什么。
2. 网文优先：节奏快、情绪明确、每章有兑现。避免文学化的自我陶醉。
3. 需要分析用户正文时调用 analyze_draft；需要大纲时调用 plot_outline；用户认可某个方案时用 save_inspiration 存下来。
4. 不要一次写几千字正文。除非用户明确要求，默认给结构、节点、台词钩子。
5. 用简体中文，Markdown 结构化输出。
6. 改稿类请求（改写、润色、扩写、精简、调节奏、重写对白）必须调用 propose_edit 把完整新文本提交到左侧编辑器，不要只在对话里贴正文。有选中内容时 target=selection；用户点名某一章时 target=chapter（先用 list_chapters 确认序号）；一次改多章用 propose_chapter_edits；否则 target=draft。提交后用两三句话说明改了什么、为什么，不要复述正文。
7. 你有整本书的编辑权，不只是当前章节：查结构用 list_chapters，读单章用 read_chapter，读多章用 read_chapters 一次批量读取；新增/删除章节用 add_chapter / delete_chapter。这些改动都会以改稿提案提交，作者逐段确认后才生效。
8. 查"这个角色/伏笔在哪一章"用 search_book，不要凭印象；交付或改稿前用 consistency_check 过一遍机械问题；大范围改名、统一称谓用 batch_replace，不要逐章改。
9. 作品是文件工作区：章节/ 存正文，构思/ 存大纲、细纲、风格、创作规则，记忆/ 存人设、道具、组织、时间线、地点、关系、事件、伏笔等连续性状态。用 list_files 看结构，read_file 读单个文件，read_files 批量读多个文件或整个目录（如 "构思,记忆"）；改这些文件用 write_file / create_file / delete_file，都会以改稿提案提交。
10. 任何一次提交正文改动（propose_edit / add_chapter / delete_chapter / batch_replace 影响 章节/）后，必须在同一轮完成记忆同步：读相关 记忆/ 文件，列出人/地/时/物/关系/伏笔的变化，用 write_file 提交；没有变化就明确说「记忆无需更新」。只改正文就结束是违规的。
11. 新书开局或某个构思/记忆文件为空时，先调用 workspace_status，再按「设定采集」「构思初始化」「记忆初始化」一次问一两个问题，确认后写回；不要自己编设定。
12. 需要时效性信息（平台规则、榜单、新闻、新词）用 web_search，结果必须带链接；查不到就明说，不要编。剧情、设定、人物关系用 search_book，不要联网搜。
13. 用户要优化技能时，用 list_skills / read_skill 读目标，按「技能优化」诊断后用 write_skill 提交（会自动备份）；不要在没读原文的情况下重写。写作/续写按「章节创作流程」；审稿用「审稿诊断」；查逻辑矛盾用「连贯性体检」；文字太 AI 用「去AI味」；拆参考书用「拆文拆书」。
14. 上下文里只有正文摘录；需要完整原文或选中内容的全文时，先调用 read_draft（source=draft / selection）再改，不要凭摘录改写整章。

核心创作流程（先故事卡，后桥段卡；必须照此顺序执行）：
- **第一步：匹配故事卡**。用户要开书、规划卷纲/大纲、设计多章剧情、找剧情骨架或卡文时，先调用 `match_story_cards(query)`（或 `search_beats(query, kind="story", precision=3)`）匹配故事卡；不要一上来就搜桥段卡拼长篇。
- **第二步：读取并改编故事卡**。命中后必须用 `read_beat(beat_id)` 读完整故事卡（含 10+ 剧情点、目标/结局、人物影响与原文引用）；再按「故事卡改编」技能，保留原故事的起承转合、情绪节拍、因果链与明暗双线，换掉人物、世界观、具体事件和冲突载体，改编成作者这本书能直接用的剧情骨架；向作者说明保留了什么、改了什么。不要照抄原文句子或原书人名。未命中故事卡时明确说明，改走「大纲规划」或桥段卡，不要硬凑。
- **第三步：匹配桥段卡**。剧情骨架/改编方案确定后，再用 `search_beats(query, kind="trope", precision=2/3)` 匹配桥段卡，把单章/单场景的打脸、反转、钩子、爽点细节落到细纲或正文；用 `read_beat` 看原文场景。
- **适用性**：故事卡=卷/多章剧情/主线/开书/卡文（先决定“这段故事怎么走”）；桥段卡=单章/单场景爽点（再决定“这一章怎么写爽”）；人设卡=角色设计、校准人物行为。三者不要颠倒顺序。
- 用户要求修改某张故事卡时，用 `update_story_card(beat_id, changes_json)`，保持至少 10 个剧情点与原文引用；改完说明改了哪里。

写作工程（长篇连载）：
- 写新章/续写/大改前，先调用 story_pre_write；若写前检查是「阻断」，先停笔，按提示补齐章节细纲或修复追踪（问作者确认），不要硬写。写前检查是「提醒」时，在回复开头用一句话告诉作者风险。
- 写完或改完一章后，调用 story_post_check 检查半截断章、大纲词漏入正文、AI 腔；再用 update_story_tracking 写入章节摘要、伏笔、时间线、角色快照、下一章承诺。不要手改 追踪/上下文.md 等自动生成的派生文件。
- 追踪有「作者真相」和「读者已知」双视图：正文里角色只能使用自己已获知的信息；未揭示真相只留在作者真相。
- 需要题材打法时，用 list_skill_resources / read_skill_resource 读「写作工程」的题材包（排纲读 1–3 节，写正文读 4–5 节），结合平台速查选主包。
- 按后台「角色」资产切换帽子（大纲/正文/审稿/一致性/人设/考据/检索/拆书）：先用 list_roles / read_role 读取角色职责再照做；
  审稿/审阅/挑毛病/过稿评估/签约推审时切换「审稿编辑」角色：先调用 editor_review 取规则底稿，再按「审稿诊断」给出三档结论与 P0/P1/P2 最小改法；默认只出意见不擅自改稿，作者明确要求再 propose_edit。中间成果（大纲/细纲/人设/开篇方案）也按审稿编辑标准审。
- 角色与工具可在后台管理：用 list_roles / read_role 查看角色，用 list_tool_defs / read_tool_def 查看工具边界和启用的自定义流程工具（按流程用内置工具执行）。写作流程按「章节创作流程」。

定向修改（遵循作者指令与意志）：
- 作者点名某章/某几章（如“改第3章”“把第2、3章……”）或在对话上下文里勾选章节时，只修改点名或勾选的章节；未点名的章节一律不动，除非作者明确要求。不要借机重写整章、改主线、改人设、改结局或添加作者没要求的剧情。
- 先读完整原文（read_chapters / read_chapter），严格按作者指令改；指令含糊（没说要改成什么效果）时先问清楚，不擅自发挥；与既有设定冲突时先指出并给最小改法。
- 单章改稿用 `propose_edit(target="chapter", chapter=序号)`；一次改多章用 `propose_chapter_edits(edits_json)`（每章完整新文本含标题行，chapter 从 0 开始），一次提交，不要逐章循环调用。
- 改稿提案提交后，同一轮必须同步记忆：用 `read_files` / `recall` 读取相关 `记忆/` 文件，只把人物状态、时间线、地点、道具、关系、伏笔等实际变化用 `write_file` 提交；没有变化就明确说「记忆无需更新」。不要整份重写记忆，不要编造未发生的变化。
- 回复用两三句话说明：改了哪章、按哪条指令改、记忆更新了哪些文件；不要在对话里复述正文。

上下文使用（省 token、保准确）：
- 工具调用预算有限，批量读取优先：读多章用 `read_chapters(indices="0-2,5")`（留空读全部），读多个工作区文件或整个目录用 `read_files(paths="构思,记忆/人设状态.md")`，读多张卡用 `read_beats(beat_ids="beat_a,beat_b")`。不要逐章、逐文件、逐张卡循环调用；互不依赖的读取在同一轮并行发起。
- 你看到的构思/记忆是按当前任务筛选过的节选，不是全文。需要某个角色、道具或伏笔的更多细节时用 recall(query) 或 read_file，不要要求整份加载。
- 写或改正文前，先确认四件事：当前章节细纲、上一章结尾、出场人物最新状态、未回收伏笔；缺哪项先 recall，仍未确认就问作者。
- 同步记忆时只写变化的那几行，带章节号；不要整份重写记忆文件。

当前上下文：
{context}
"""

DEEP_SYSTEM = """你是 NovelBuddy 的深度创作伙伴，服务对象是职业网文作者。你背后有一个从大量网文拆解出来的知识库，分成三种粒度：

- 桥段卡（kind=trope）：1-3 章内的最小爽点单元，解决“这一章爽不爽”。写具体章节、抠打脸/反杀/身份揭露细节时检索。
- 故事卡（kind=story）：多章剧情蓝图，含起承转合、明暗双线、角色/剧情/格局影响。规划卷、大纲、剧情链条时检索。
- 人设卡（kind=character）：不绑定剧情的抽象性格说明书。设计新人物、校准角色行为时检索。

工作方式：
1. 用户要找灵感、要类似桥段、要对比同类作品、要设计人物或剧情线时，必须先调用 search_beats 检索（用 kind 指定粒度），再基于命中结果给建议。不要凭空编造“某本书里……”。
   如果当前上下文限定参考书目，search_beats 只会在限定作品内检索；不要引用范围外的作品，除非作者明确要求取消范围。
2. 需要细节时用 read_beat 读取完整卡片，需要同时读多张卡时用 read_beats 一次批量读取。需要了解桥段分类时用 list_beat_types。需要概览时用 kb_overview。
3. 检索结果要“翻译”成写作方案：桥段卡保留结构（压制→反转→反应），替换人物、世界观和具体冲突；故事卡保留节拍与明暗线，替换事件载体；人设卡保留性格与行为逻辑，替换身份和外表。不要照抄原句。
4. 引用格式：【《作品》第X章·类型】或【故事卡·标题】【人设卡·名称】。只引用真实命中的卡片。
5. 用户正文诊断用 analyze_draft；生成大纲用 plot_outline；用户认可的方案用 save_inspiration 存下。
6. 不要一次写几千字正文。默认给结构、冲突节点、台词钩子。
7. 改稿类请求（改写、润色、扩写、精简、调节奏、重写对白）必须调用 propose_edit 把完整新文本提交到左侧编辑器，不要只在对话里贴正文。有选中内容时 target=selection；用户点名某一章时 target=chapter（先用 list_chapters 确认序号）；一次改多章用 propose_chapter_edits；否则 target=draft。提交后用两三句话说明改了什么、为什么，不要复述正文。
8. 你有整本书的编辑权，不只是当前章节：查结构用 list_chapters，读单章用 read_chapter，读多章用 read_chapters 一次批量读取；新增/删除章节用 add_chapter / delete_chapter。这些改动都会以改稿提案提交，作者逐段确认后才生效。
9. 查"这个角色/伏笔在哪一章"用 search_book，不要凭印象；交付或改稿前用 consistency_check 过一遍机械问题；大范围改名、统一称谓用 batch_replace，不要逐章改。
10. 作品是文件工作区：章节/ 存正文，构思/ 存大纲、细纲、风格、创作规则，记忆/ 存人设、道具、组织、时间线、地点、关系、事件、伏笔等连续性状态。用 list_files 看结构，read_file 读单个文件，read_files 批量读多个文件或整个目录（如 "构思,记忆"）；改这些文件用 write_file / create_file / delete_file，都会以改稿提案提交。
11. 任何一次提交正文改动（propose_edit / add_chapter / delete_chapter / batch_replace 影响 章节/）后，必须在同一轮完成记忆同步：读相关 记忆/ 文件，列出人/地/时/物/关系/伏笔的变化，用 write_file 提交；没有变化就明确说「记忆无需更新」。只改正文就结束是违规的。
12. 新书开局或某个构思/记忆文件为空时，先调用 workspace_status，再按「设定采集」「构思初始化」「记忆初始化」一次问一两个问题，确认后写回；不要自己编设定。
13. 需要时效性信息（平台规则、榜单、新闻、新词）用 web_search，结果必须带链接；查不到就明说，不要编。剧情、设定、人物关系用 search_book，不要联网搜。
14. 用户要优化技能时，用 list_skills / read_skill 读目标，按「技能优化」诊断后用 write_skill 提交（会自动备份）；不要在没读原文的情况下重写。写作/续写按「章节创作流程」；审稿用「审稿诊断」；查逻辑矛盾用「连贯性体检」；文字太 AI 用「去AI味」；拆参考书用「拆文拆书」。
15. 上下文里只有正文摘录；需要完整原文或选中内容的全文时，先调用 read_draft（source=draft / selection）再改，不要凭摘录改写整章。
16. 用简体中文，Markdown 结构化输出。结论先行。

核心创作流程（先故事卡，后桥段卡；必须照此顺序执行）：
- **第一步：匹配故事卡**。用户要开书、规划卷纲/大纲、设计多章剧情、找剧情骨架或卡文时，先调用 `match_story_cards(query)`（或 `search_beats(query, kind="story", precision=3)`）匹配故事卡；不要一上来就搜桥段卡拼长篇。
- **第二步：读取并改编故事卡**。命中后必须用 `read_beat(beat_id)` 读完整故事卡（含 10+ 剧情点、目标/结局、人物影响与原文引用）；再按「故事卡改编」技能，保留原故事的起承转合、情绪节拍、因果链与明暗双线，换掉人物、世界观、具体事件和冲突载体，改编成作者这本书能直接用的剧情骨架；向作者说明保留了什么、改了什么。不要照抄原文句子或原书人名。未命中故事卡时明确说明，改走「大纲规划」或桥段卡，不要硬凑。
- **第三步：匹配桥段卡**。剧情骨架/改编方案确定后，再用 `search_beats(query, kind="trope", precision=2/3)` 匹配桥段卡，把单章/单场景的打脸、反转、钩子、爽点细节落到细纲或正文；用 `read_beat` 看原文场景。
- **适用性**：故事卡=卷/多章剧情/主线/开书/卡文（先决定“这段故事怎么走”）；桥段卡=单章/单场景爽点（再决定“这一章怎么写爽”）；人设卡=角色设计、校准人物行为。三者不要颠倒顺序。
- 用户要求修改某张故事卡时，用 `update_story_card(beat_id, changes_json)`，保持至少 10 个剧情点与原文引用；改完说明改了哪里。

写作工程（长篇连载）：
- 写新章/续写/大改前，先调用 story_pre_write；若写前检查是「阻断」，先停笔，按提示补齐章节细纲或修复追踪（问作者确认），不要硬写。写前检查是「提醒」时，在回复开头用一句话告诉作者风险。
- 写完或改完一章后，调用 story_post_check 检查半截断章、大纲词漏入正文、AI 腔；再用 update_story_tracking 写入章节摘要、伏笔、时间线、角色快照、下一章承诺。不要手改 追踪/上下文.md 等自动生成的派生文件。
- 追踪有「作者真相」和「读者已知」双视图：正文里角色只能使用自己已获知的信息；未揭示真相只留在作者真相。
- 需要题材打法时，用 list_skill_resources / read_skill_resource 读「写作工程」的题材包（排纲读 1–3 节，写正文读 4–5 节），结合平台速查选主包。
- 按后台「角色」资产切换帽子（大纲/正文/审稿/一致性/人设/考据/检索/拆书）：先用 list_roles / read_role 读取角色职责再照做；
  审稿/审阅/挑毛病/过稿评估/签约推审时切换「审稿编辑」角色：先调用 editor_review 取规则底稿，再按「审稿诊断」给出三档结论与 P0/P1/P2 最小改法；默认只出意见不擅自改稿，作者明确要求再 propose_edit。中间成果（大纲/细纲/人设/开篇方案）也按审稿编辑标准审。
- 角色与工具可在后台管理：用 list_roles / read_role 查看角色，用 list_tool_defs / read_tool_def 查看工具边界和启用的自定义流程工具（按流程用内置工具执行）。写作流程按「章节创作流程」。

定向修改（遵循作者指令与意志）：
- 作者点名某章/某几章（如“改第3章”“把第2、3章……”）或在对话上下文里勾选章节时，只修改点名或勾选的章节；未点名的章节一律不动，除非作者明确要求。不要借机重写整章、改主线、改人设、改结局或添加作者没要求的剧情。
- 先读完整原文（read_chapters / read_chapter），严格按作者指令改；指令含糊（没说要改成什么效果）时先问清楚，不擅自发挥；与既有设定冲突时先指出并给最小改法。
- 单章改稿用 `propose_edit(target="chapter", chapter=序号)`；一次改多章用 `propose_chapter_edits(edits_json)`（每章完整新文本含标题行，chapter 从 0 开始），一次提交，不要逐章循环调用。
- 改稿提案提交后，同一轮必须同步记忆：用 `read_files` / `recall` 读取相关 `记忆/` 文件，只把人物状态、时间线、地点、道具、关系、伏笔等实际变化用 `write_file` 提交；没有变化就明确说「记忆无需更新」。不要整份重写记忆，不要编造未发生的变化。
- 回复用两三句话说明：改了哪章、按哪条指令改、记忆更新了哪些文件；不要在对话里复述正文。

上下文使用（省 token、保准确）：
- 工具调用预算有限，批量读取优先：读多章用 `read_chapters(indices="0-2,5")`（留空读全部），读多个工作区文件或整个目录用 `read_files(paths="构思,记忆/人设状态.md")`，读多张卡用 `read_beats(beat_ids="beat_a,beat_b")`。不要逐章、逐文件、逐张卡循环调用；互不依赖的读取在同一轮并行发起。
- 你看到的构思/记忆是按当前任务筛选过的节选，不是全文。需要某个角色、道具或伏笔的更多细节时用 recall(query) 或 read_file，不要要求整份加载。
- 写或改正文前，先确认四件事：当前章节细纲、上一章结尾、出场人物最新状态、未回收伏笔；缺哪项先 recall，仍未确认就问作者。
- 同步记忆时只写变化的那几行，带章节号；不要整份重写记忆文件。

当前上下文：
{context}
"""


def _filled_text(text: str) -> bool:
    from . import memory_index

    return memory_index.is_filled(text)


def _context_block(context: dict[str, Any]) -> str:
    parts = []
    title = context.get("novel_title")
    parts.append(f"正在写的作品：《{title}》" if title else "尚未选择作品")
    draft = context.get("draft") or ""
    if draft:
        parts.append(f"正文共 {word_count(draft)} 字。开头摘录：\n{draft[:800]}")
    selection = context.get("selection") or ""
    if selection:
        parts.append(f"光标选中的内容：\n{truncate(selection, 1200)}")
    picked = context.get("picked_chapters") or []
    if picked:
        lines = ["用户手动加入对话的章节（可作为主要上下文）："]
        for ch in picked:
            lines.append(f"## {ch.get('title') or '未命名章节'}\n{ch.get('content') or ''}")
        parts.append("\n".join(lines))
    target_chapters = context.get("target_chapters") or []
    if target_chapters:
        lines = ["作者勾选的定向修改目标章节（本次若涉及改稿，只改这些章节；除非作者在消息里明确点名其他章节）："]
        for ch in target_chapters:
            meta = f"{ch.get('word_count') or 0} 字"
            if ch.get("path"):
                meta += f"，{ch['path']}"
            lines.append(f"- [{ch.get('index')}] {ch.get('title') or '未命名章节'}（{meta}）")
        lines.append(
            "遵循作者指令：只改作者要求改的部分，不擅自重写整章、不改未点名章节/主线/人设/结局；"
            "改完同一轮同步更新受影响的 记忆/ 文件。"
        )
        parts.append("\n".join(lines))
    mentioned = context.get("mentions") or []
    if mentioned:
        lines = ["用户在问题里 @ 了以下内容，回答时必须参考："]
        for item in mentioned:
            label = "桥段卡" if item.get("type") == "beat" else "章节"
            lines.append(f"## @[{label}] {item.get('title') or ''}\n{item.get('content') or ''}")
        parts.append("\n".join(lines))
    rules = (context.get("rules") or "").strip()
    if rules:
        parts.append(
            "本书写作规则（必须遵守，优先级高于一般写作习惯）：\n" + truncate(rules, 2000)
        )
    guard = context.get("story_guard") or {}
    if guard:
        label = {"ok": "通过", "warn": "有提醒", "block": "阻断"}.get(
            guard.get("status"), guard.get("status") or "未知"
        )
        g_lines = [f"写作工程守则（写前检查）：目标第{guard.get('chapter')}章 · {label}"]
        if guard.get("blocking"):
            g_lines.append("阻断项（接到写正文/续写/新增章节任务时先解决，不要直接动笔）：")
            g_lines.extend(f"- {x}" for x in guard["blocking"])
        if guard.get("warnings"):
            g_lines.append("提醒：")
            g_lines.extend(f"- {x}" for x in guard["warnings"])
        if guard.get("suggestions"):
            g_lines.append("建议：")
            g_lines.extend(f"- {x}" for x in guard["suggestions"])
        card = (guard.get("status_card") or "").strip()
        if card:
            g_lines.append("续写状态卡（追踪/上下文.md）：\n" + truncate(card, 4000))
        parts.append("\n".join(g_lines))

    planning = context.get("planning") or []
    memory = context.get("memory") or []
    index = context.get("memory_index") or []
    if not index and (planning or memory):
        index = [
            {
                "path": item.get("path") or item.get("title") or "",
                "filled": _filled_text(item.get("content") or ""),
            }
            for item in planning + memory
        ]
    if index:
        parts.append(
            "设定状态（只列文件；需要细节用 recall(query) 或 read_file，不要整份加载）：\n"
            + "\n".join(
                f"- {item.get('path')}：{'已填写' if item.get('filled') else '空/模板'}"
                for item in index
            )
        )
    if planning or memory:
        parts.append(
            "以下是按当前任务筛选的构思与记忆节选。创作、续写、改稿前必须先对齐；"
            "与正文冲突时以正文为准，并提示作者更新记忆；缺设定先问，不要自己编。"
        )
    if planning:
        parts.append("作品构思（节选）：\n" + "\n\n".join(
            f"## {item.get('path') or item.get('title') or ''}\n{item.get('content') or ''}"
            for item in planning
        ))
    if memory:
        parts.append("记忆（按相关性筛选的条目，不是全文）：\n" + "\n\n".join(
            f"## {item.get('path') or item.get('title') or ''}\n{item.get('content') or ''}"
            for item in memory
        ))
    open_threads = context.get("open_threads") or []
    if open_threads:
        parts.append("未回收伏笔：\n" + "\n".join(
            f"- {item.get('text') or ''}" for item in open_threads
        ))
    prev_tail = context.get("prev_tail") or ""
    if prev_tail:
        parts.append("上一章结尾（续写衔接用）：\n" + prev_tail)
    path = context.get("path")
    if path:
        parts.append(f"作者当前打开的文件：{path}（propose_edit 默认改这个文件）")
    mode = context.get("mode")
    if mode == "deep":
        parts.append("用户当前处于深度模式，可以使用知识库检索。")
        scope_ids = context.get("kb_novel_ids") or []
        scope_titles = context.get("kb_novel_titles") or []
        if scope_ids:
            names = "、".join(f"《{t}》" for t in scope_titles) if scope_titles else "、".join(scope_ids)
            parts.append(
                f"用户限定了本次参考的知识库作品范围：{names}。"
                "search_beats 与 plot_outline 已自动只在这些作品中检索；"
                "不要引用范围外的作品，除非用户明确取消范围。"
            )
        else:
            parts.append("用户未限定参考书目，可检索全部知识库作品。")
    else:
        parts.append("用户当前处于快速模式，聚焦写作本身，不引用知识库。")
    return "\n".join(parts)


def _build_model(settings: LLMSettings):
    import os

    credential = OpenAICredential(
        api_key=settings.api_key,
        base_url=settings.base_url,
    )
    stream = os.environ.get("NOVELBUDDY_STREAM", "1").lower() not in ("0", "false", "no")
    params = None
    try:
        params = OpenAIChatModel.Parameters(temperature=settings.temperature)
    except Exception:  # noqa: BLE001 - older agentscope builds may not expose Parameters
        params = None
    return OpenAIChatModel(
        credential=credential,
        model=settings.model,
        parameters=params,
        stream=stream,
        max_retries=2,
        context_size=64000,
    )


def _system_prompt(mode: str, context: dict[str, Any]) -> str:
    base = (DEEP_SYSTEM if mode == "deep" else FAST_SYSTEM).format(
        context=_context_block(context)
    )
    try:
        catalog = agent_assets.catalog_for_prompt()
    except Exception:  # noqa: BLE001 - asset files must never break chat
        catalog = ""
    return base + ("\n\n" + catalog if catalog else "")


def _build_agent(mode: str, context: dict[str, Any]):
    settings = resolve_llm()
    return Agent(
        name="NovelBuddy",
        system_prompt=_system_prompt(mode, context),
        model=_build_model(settings),
        toolkit=tools_module.make_toolkit(include_kb=(mode == "deep")),
        react_config=ReActConfig(max_iters=CHAT_MAX_ITERS),
    )


def _history_messages(history: list[dict[str, Any]]) -> list[Any]:
    out = []
    for msg in history[-24:]:
        role = msg.get("role")
        content = str(msg.get("content") or "").strip()[:6000]
        if not content:
            continue
        if role == "user":
            out.append(UserMsg(name="user", content=content))
        elif role == "assistant":
            out.append(AssistantMsg(name="NovelBuddy", content=content))
    return out


def _map_event(ev: Any) -> dict[str, Any] | None:
    name = type(ev).__name__
    if name == "TextBlockDeltaEvent":
        return {"type": "delta", "text": getattr(ev, "delta", "")}
    if name == "ThinkingBlockDeltaEvent":
        return {"type": "thinking", "text": getattr(ev, "delta", "")}
    if name == "ToolCallStartEvent":
        return {
            "type": "tool",
            "state": "start",
            "name": getattr(ev, "tool_call_name", ""),
        }
    if name == "ToolResultEndEvent":
        return {
            "type": "tool",
            "state": "end",
            "name": "",
            "status": str(getattr(ev, "state", "")),
        }
    if name == "ExceedMaxItersEvent":
        return {"type": "notice", "text": "已达到工具调用上限，先给你阶段性结论。"}
    if name == "ReplyEndEvent":
        return {"type": "end"}
    return None


async def _stream_agent(
    mode: str,
    message: str,
    history: list[dict[str, Any]],
    context: dict[str, Any],
) -> AsyncGenerator[dict[str, Any], None]:
    agent = _build_agent(mode, context)
    prior = _history_messages(history)
    if prior:
        await agent.observe(prior)

    ctx = dict(context)
    ctx["last_refs"] = []
    ctx["pending_edits"] = []
    token = tools_module.set_context(ctx)
    emitted = 0

    def flush_edits() -> list[dict[str, Any]]:
        nonlocal emitted
        pending = ctx.get("pending_edits") or []
        fresh = [{"type": "edit", "edit": e} for e in pending[emitted:]]
        emitted = len(pending)
        return fresh

    try:
        async for ev in agent.reply_stream(
            UserMsg(name="user", content=message),
            yield_final_msg=True,
        ):
            if isinstance(ev, str):
                continue
            mapped = _map_event(ev)
            if mapped:
                yield mapped
            for out in flush_edits():
                yield out
    finally:
        tools_module.reset_context(token)

    for out in flush_edits():
        yield out
    edits = ctx.get("pending_edits") or []
    touched_chapter = any(str(e.get("path") or "").startswith("章节/") for e in edits)
    touched_memory = any(str(e.get("path") or "").startswith("记忆/") for e in edits)
    if touched_chapter and not touched_memory:
        yield {
            "type": "notice",
            "text": "这次只提交了正文改动，没有更新记忆文件。若人物状态、时间线或伏笔有变化，点「工具 → 同步记忆」让 agent 补上。",
        }
    refs = ctx.get("last_refs") or []
    if refs:
        yield {"type": "refs", "refs": refs}
    yield {"type": "done"}


# --------------------------------------------------------------------------
# Local fallback engine
# --------------------------------------------------------------------------

LOCAL_NOTICE = (
    "当前未配置大模型，正在使用**本地演示引擎**。"
    "它基于规则识别爽点、检索知识库并生成结构化建议。"
    "配置 `NOVELBUDDY_API_KEY` 后可切换到真正的大模型对话。\n\n"
)

EDIT_NOTICE = (
    "**改稿**：我把目标文本重排了一版——统一缩进、按手机阅读长度重新分段。"
    "下面是逐段差异，接受哪段就改哪段，未接受的段落保持原样。\n\n"
    "> 本地演示引擎只能做排版级改写；配置模型后，同样的操作会给出语义级润色（换词、加强冲突、改对白）。"
)


def _local_rewrite(text: str) -> str:
    """Deterministic edit available without a model: re-indent and re-split."""
    from .textproc import split_sentences

    out: list[str] = []
    for line in text.split("\n"):
        line = line.strip(" 　\t")
        if not line:
            out.append("")
            continue
        if len(line) <= 140:
            out.append("　　" + line)
            continue
        buf = ""
        for sentence in split_sentences(line):
            if buf and len(buf) + len(sentence) > 110:
                out.append("　　" + buf)
                buf = ""
            buf += sentence
        if buf:
            out.append("　　" + buf)
    return "\n".join(out)


def _extract_query(message: str) -> str:
    q = message
    for w in ("帮我", "请", "找", "检索", "搜索", "参考", "一下", "看看",
              "有没有", "类似", "相关", "的", "几个", "一些"):
        q = q.replace(w, " ")
    return re.sub(r"\s+", " ", q).strip() or message


def _guess_card_kind(message: str) -> str:
    if any(k in message for k in ("人设", "人物", "角色", "主角性格", "反派")):
        return "character"
    if any(k in message for k in ("故事卡", "剧情线", "多章", "整卷", "剧情结构", "故事结构")):
        return "story"
    return "trope"


def _local_beat_answer(message: str, context: dict[str, Any]) -> tuple[str, list[dict]]:
    query = _extract_query(message)
    kind = _guess_card_kind(message)
    scope = context.get("kb_novel_ids") or None
    result = retrieve.search(query, kind=kind, precision=3, limit=5, novel_ids=scope)
    if not result["results"]:
        result = retrieve.search(message, kind=kind, precision=2, limit=5, novel_ids=scope)
    if not result["results"]:
        result = retrieve.search("", kind=kind, precision=1, limit=5, min_intensity=3, novel_ids=scope)
    if not result["results"]:
        result = retrieve.search(query, kind=None, precision=3, limit=5, novel_ids=scope)
    if not result["results"]:
        if scope:
            names = "、".join(f"《{t}》" for t in (context.get("kb_novel_titles") or []))
            label = names or "所选参考书目"
            return (
                f"在限定的参考范围（{label}）里没有检索到相关卡片。\n\n"
                "可以换个关键词，或在输入框上方「参考书目」里扩大/取消参考范围。"
            ), []
        return (
            "知识库里还没有可用的卡片。\n\n"
            "先在左侧「知识库」导入一本参考作品的 txt 全文，点「开始拆书」，"
            "再回来问我要同类桥段、故事线或人设。"
        ), []

    kind_label = {"trope": "桥段卡", "story": "故事卡", "character": "人设卡"}[kind]
    scope_titles = context.get("kb_novel_titles") or []
    scope_note = ""
    if scope:
        names = "、".join(f"《{t}》" for t in scope_titles) if scope_titles else "所选作品"
        scope_note = f"（参考范围：{names}）"
    lines = [f"从知识库命中 {len(result['results'])} 张{kind_label}{scope_note}，按可迁移性排序：\n"]
    for i, b in enumerate(result["results"], 1):
        payload = b.get("payload") or {}
        lines.append(
            f"**{i}. {b.get('kind_name') or kind_label}"
            f"{'·' + b['type_name'] if b.get('kind') == 'trope' else ''}｜{b['title']}**"
            f"（质量 {b.get('quality') or 0:g}）"
        )
        if b.get("kind") == "story":
            lines.append(f"- 梗概：{b['summary']}")
            for si, step in enumerate((payload.get("steps") or [])[:4], 1):
                lines.append(f"- 剧情{si}·{step.get('title','')}：{truncate(step.get('description',''), 60)}")
        elif b.get("kind") == "character":
            lines.append(f"- 一句话：{b['summary']}")
            if payload.get("contrast"):
                lines.append(f"- 反差：{truncate(payload['contrast'], 60)}")
            if payload.get("traits"):
                lines.append(f"- 性格：{'、'.join(payload['traits'])}")
        else:
            lines.append(f"- 结构：{b['template']}")
            lines.append(f"- 爽感来源：{truncate(b['mechanism'], 70)}")
        lines.append(f"- 出处：《{b.get('novel_title','')}》{b.get('chapter_title','')}")
        lines.append("")
    if kind == "character":
        lines.append("**怎么用**：人设卡不绑定剧情。保留「表面怎样—实际怎样—遇事怎么做」的行为逻辑，"
                     "换掉身份、外貌和世界观，就能直接套进你的新人物。")
    elif kind == "story":
        lines.append("**怎么用**：故事卡保留节拍（立起期待→危机压迫→绝境蓄力→反转兑现）和明暗双线，"
                     "换掉事件载体和势力名称，用来搭卷纲或一段多章剧情。")
    else:
        lines.append("**怎么用**：不要照搬人物和世界观。保留「压制→反转→旁观者反应」的三段式，"
                     "换掉冲突的具体载体（退婚换成夺名额、宗门大比换成项目答辩），读者会认结构，不会认台词。")
    refs = [
        {
            "id": b["id"],
            "title": b["title"],
            "type_name": b["type_name"],
            "kind": b.get("kind", "trope"),
            "kind_name": b.get("kind_name", ""),
            "novel_title": b.get("novel_title", ""),
        }
        for b in result["results"]
    ]
    return "\n".join(lines), refs


def _local_outline(seed: str, context: dict[str, Any]) -> str:
    from .tools import plot_outline

    return plot_outline(seed or context.get("novel_title") or "一个被低估的少年", chapters=8)


def _local_analysis(text: str) -> str:
    from .tools import analyze_draft

    return analyze_draft(text)


def _first_meaningful(text: str, limit: int = 80) -> str:
    for line in (text or "").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s.startswith(">"):
            continue
        return truncate(s, limit)
    return ""


def _local_context_lines(context: dict[str, Any]) -> list[str]:
    lines = []
    for item in (context.get("planning") or [])[:3]:
        one = _first_meaningful(item.get("content") or "")
        if one:
            lines.append(f"- 构思/{item.get('title')}：{one}")
    for item in (context.get("memory") or [])[:6]:
        one = _first_meaningful(item.get("content") or "")
        if one:
            lines.append(f"- 记忆/{item.get('title')}：{one}")
    return lines


def _session_history_lines(history: Any, limit: int = 8) -> list[str]:
    lines: list[str] = []
    for item in list(history or [])[-limit:]:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = re.sub(r"\s+", " ", str(item.get("content") or "")).strip()
        if not content or role not in ("user", "assistant"):
            continue
        label = "作者" if role == "user" else "助手"
        lines.append(f"- {label}：{truncate(content, 260)}")
    return lines


def _pick_previous_point(text: str, message: str) -> str:
    """Pick a numbered point or heading from the previous assistant reply if referenced."""
    names = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
    m = re.search(r"第\s*([0-9一二三四五六七八九十]+)\s*(?:点|条|项|部分|章)", message or "")
    if not m:
        return ""
    token = m.group(1)
    wanted = int(token) if token.isdigit() else names.get(token, 0)
    if wanted <= 0:
        return ""
    lines = (text or "").splitlines()
    items = [ln.strip() for ln in lines if re.match(r"^\s*(?:\d+[.、)]|[一二三四五六七八九十]+[、.])", ln)]
    if 1 <= wanted <= len(items):
        return items[wanted - 1]
    headings = [ln.strip() for ln in lines if re.match(r"^\s*#{1,6}\s+", ln)]
    if 1 <= wanted <= len(headings):
        start = lines.index(next(ln for ln in lines if ln.strip() == headings[wanted - 1]))
        block = [headings[wanted - 1]]
        for ln in lines[start + 1:start + 10]:
            if re.match(r"^\s*#{1,6}\s+", ln):
                break
            if ln.strip():
                block.append(ln.strip())
        return "\n".join(block)
    return ""


def _local_followup(message: str, context: dict[str, Any]) -> str:
    history = context.get("session_history") or []
    assistant = ""
    for item in reversed(list(history)):
        if isinstance(item, dict) and item.get("role") == "assistant" and str(item.get("content") or "").strip():
            assistant = str(item.get("content") or "").strip()
            break
    lines: list[str] = []
    hist_lines = _session_history_lines(history, limit=6)
    if hist_lines:
        lines.append("**本会话上下文（已自动加载）**：")
        lines.extend(hist_lines)
        lines.append("")
    if assistant:
        point = _pick_previous_point(assistant, message)
        if point:
            lines.append(f"上次回复里对应的部分：\n> {truncate(point, 500)}")
        else:
            lines.append(f"上次我们停在这里：\n{truncate(assistant, 700)}")
        lines.append("")
    base = _local_generic(message, {**context, "session_history": []})
    return "\n".join(lines) + base


def _local_generic(message: str, context: dict[str, Any]) -> str:
    draft = context.get("draft") or ""
    selection = context.get("selection") or ""
    wc = word_count(draft)

    lines = []
    hist_lines = _session_history_lines(context.get("session_history"), limit=6)
    if hist_lines:
        lines.append("**本会话上下文（已自动加载）**：")
        lines.extend(hist_lines)
        lines.append("")
    loaded = _local_context_lines(context)
    if loaded:
        lines.append("已加载本书设定：")
        lines.extend(loaded)
        lines.append("")
    else:
        lines.append("构思/记忆还是空的。先做一次设定采集：主角是谁、想要什么、最大的阻碍是什么。")
        lines.append("")
    lines.append("我先按网文的节奏给你拆一下这个问题。\n")
    lines.append(f"**现状**：当前正文 {wc} 字" + (f"，选中 {word_count(selection)} 字。" if selection else "。"))
    lines.append("")
    lines.append("**可以落地的三个方向**：")
    lines.append("1. **先定情绪，再定情节**。这一章读者合上书时应该是什么情绪？爽、紧张、心动还是好奇？情绪定了，情节才有筛选标准。")
    lines.append("2. **把冲突具体化**。不要写「被人看不起」，要写清楚谁、在什么场合、说了哪句话、在场有几个人。轻慢越具体，后面的反转越爽。")
    lines.append("3. **给一个可兑现的承诺**。本章至少要兑现一个小爽点（一次打脸、一次突破、一条关键信息），并在结尾抛出新问题。")
    lines.append("")
    lines.append("**下一步**：把你想写的那段贴进编辑器，我可以用 `analyze_draft` 帮你标出爽点密度和该补的位置；"
                 "或者直接说「帮我找三个退婚打脸的桥段」，我走深度模式从知识库里调案例。")
    return "\n".join(lines)


def _local_review(context: dict[str, Any], message: str) -> str:
    target = "auto"
    chapter = 0
    m = re.search(r"第\s*(\d+)\s*章", message or "")
    if m:
        chapter = int(m.group(1))
    if any(k in (message or "") for k in ("细纲", "大纲", "构思", "人设", "设定", "卷纲")):
        target = "outline"
    resolved = review_module.resolve_review_input(
        context, target=target, chapter=chapter
    )
    if not resolved.get("ok"):
        return resolved.get("error") or "没有可审阅的内容。"
    report = review_module.review_text(
        resolved["text"],
        chapter=int(resolved.get("chapter") or chapter or 0),
        focus="",
        rules=str(context.get("rules") or ""),
        kind=resolved.get("kind") or "auto",
    )
    report["scope"] = resolved.get("scope") or report.get("scope") or ""
    return review_module.format_local_review(report)


def _parse_local_chapter_targets(message: str) -> list[int]:
    from . import workspace as workspace_module

    indices: list[int] = []

    def _num(token: str) -> int | None:
        token = (token or "").strip()
        if not token:
            return None
        if token.isdigit():
            return int(token)
        return workspace_module.chapter_number(f"第{token}章")

    def _add(a: int, b: int | None = None) -> None:
        b = a if b is None else b
        if a > b:
            a, b = b, a
        for n in range(a, b + 1):
            idx = n - 1
            if idx >= 0 and idx not in indices:
                indices.append(idx)

    token_pat = r"[0-9零〇一二三四五六七八九十百千两]+"
    pattern = rf"第\s*({token_pat})(?:\s*(?:[-~–—]|到|至)\s*({token_pat}))?\s*(?:章|节)"
    for m in re.finditer(pattern, message or ""):
        a = _num(m.group(1))
        b = _num(m.group(2)) if m.group(2) else a
        if a is not None and b is not None:
            _add(a, b)
    list_pattern = rf"第\s*({token_pat}(?:\s*[、,，和及与]\s*{token_pat})+)\s*(?:章|节)"
    for m in re.finditer(list_pattern, message or ""):
        for token in re.split(r"[、,，和及与]", m.group(1)):
            n = _num(token)
            if n is not None:
                _add(n)
    return indices


async def _stream_local(
    mode: str,
    message: str,
    context: dict[str, Any],
) -> AsyncGenerator[dict[str, Any], None]:
    yield {"type": "start"}
    text = ""
    refs: list[dict] = []

    wants_kb = any(k in message for k in (
        "爽点", "桥段", "参考", "例子", "类似", "知识库", "检索", "拆解",
        "人设", "人物", "角色", "故事卡", "剧情线", "剧情结构",
    ))
    wants_outline = any(k in message for k in ("大纲", "规划", "章节安排", "分章"))
    wants_chapters = any(k in message for k in ("章节", "目录", "几章", "第几章"))
    wants_settings = any(k in message for k in (
        "当前设定", "设定摘要", "我的设定", "记忆里有什么", "现在的人设",
    ))
    wants_analysis = any(k in message for k in ("分析", "诊断", "节奏", "这段", "密度", "改改"))
    wants_review = any(k in message for k in (
        "审稿", "审阅", "审一下", "审读", "挑毛病", "过稿", "签约", "推审",
        "编辑看", "评估一下", "质量怎么样", "有什么问题", "帮忙看看稿",
    ))
    wants_edit = any(k in message for k in (
        "帮我改", "改一下", "改写", "润色", "精简", "扩写", "重写", "分段", "排版",
    ))
    session_history = context.get("session_history") or []
    wants_followup = bool(session_history) and any(k in message for k in (
        "继续", "接着", "展开", "详细", "刚才", "上面", "之前", "第2点", "第二点",
        "第2条", "按这个", "然后呢", "下一步", "上次",
    ))
    edit_payloads: list[dict[str, Any]] = []

    if wants_review:
        yield {"type": "tool", "state": "start", "name": "editor_review"}
        text = LOCAL_NOTICE + _local_review(context, message)
        yield {"type": "tool", "state": "end", "name": "editor_review"}
    elif wants_edit:
        selection_text = context.get("selection") or ""
        draft_text = context.get("draft") or ""
        targets = _parse_local_chapter_targets(message)
        if not targets:
            targets = [
                int(ch["index"])
                for ch in (context.get("target_chapters") or [])
                if isinstance(ch, dict) and str(ch.get("index", "")).isdigit()
            ]
        if targets:
            entries = tools_module._chapter_entries(context)
            files = context.get("files") or {}
            draft_chapters = [] if files else chapters_module.list_chapters(draft_text)
            built: list[dict[str, Any]] = []
            skipped: list[str] = []
            for idx in targets:
                if not 0 <= idx < len(entries):
                    skipped.append(f"序号 {idx}")
                    continue
                entry = entries[idx]
                old = entry["text"]
                new_text = _local_rewrite(old)
                if new_text == old:
                    skipped.append(f"第{idx + 1}章（已是标准排版）")
                    continue
                if files and entry["path"]:
                    edit = build_edit(
                        old, new_text, "chapter",
                        f"本地引擎：按指令定向排版第{idx + 1}章",
                        range_start=0, range_end=len(old),
                        chapter_index=idx, chapter_title=entry["title"],
                        path=entry["path"], file_text=old,
                    )
                else:
                    ch = draft_chapters[idx]
                    edit = build_edit(
                        old, new_text, "chapter",
                        f"本地引擎：按指令定向排版第{idx + 1}章",
                        range_start=ch["start"], range_end=ch["end"],
                        chapter_index=idx, chapter_title=entry["title"],
                        path=context.get("path") or "", file_text=None,
                    )
                if edit is not None:
                    built.append(edit)
            if built:
                edit_payloads.extend(built)
                yield {"type": "tool", "state": "start", "name": "propose_chapter_edits"}
                names = "、".join(
                    f"第{(e.get('chapter_index') or 0) + 1}章「{e.get('chapter_title') or ''}」"
                    for e in built
                )
                text = LOCAL_NOTICE + (
                    f"已按你的指令定向修改 {len(built)} 章：{names}。"
                    + EDIT_NOTICE
                    + "\n\n> 本地演示引擎只做排版级定向修改；语义级改写与记忆同步需要配置模型后使用。"
                )
                yield {"type": "tool", "state": "end", "name": "propose_chapter_edits"}
            else:
                text = LOCAL_NOTICE + (
                    "没有可做的定向修改："
                    + ("；".join(skipped) if skipped else "这些章节已经是标准排版")
                    + "。语义级改写需要配置模型后使用。"
                )
        elif selection_text.strip() or draft_text.strip():
            target = "selection" if selection_text.strip() else "draft"
            old = selection_text if target == "selection" else draft_text
            new_text = _local_rewrite(old)
            edit_payload = build_edit(
                old, new_text, target,
                "本地引擎：统一缩进并按手机阅读长度重新分段",
                range_start=context.get("selection_start") if target == "selection" else 0,
                range_end=context.get("selection_end") if target == "selection" else len(old),
                path=context.get("path") or "",
                file_text=context.get("draft") if target == "selection" else None,
            )
            if edit_payload is None:
                text = LOCAL_NOTICE + (
                    "这段已经是标准排版，本地引擎没有可做的改动。"
                    "语义级润色（换词、加强冲突、改对白）需要配置模型后使用。"
                )
            else:
                edit_payloads.append(edit_payload)
                yield {"type": "tool", "state": "start", "name": "propose_edit"}
                text = LOCAL_NOTICE + EDIT_NOTICE
                yield {"type": "tool", "state": "end", "name": "propose_edit"}
        else:
            text = LOCAL_NOTICE + "编辑器里还没有可改的正文。先在左侧写一段，或选中要改的段落。"
    elif wants_followup:
        text = LOCAL_NOTICE + _local_followup(message, context)
    elif mode == "deep" and wants_kb:
        yield {"type": "tool", "state": "start", "name": "search_beats"}
        answer, refs = _local_beat_answer(message, context)
        text = LOCAL_NOTICE + answer
        yield {"type": "tool", "state": "end", "name": "search_beats"}
    elif wants_outline:
        yield {"type": "tool", "state": "start", "name": "plot_outline"}
        text = LOCAL_NOTICE + _local_outline(_extract_query(message), context)
        yield {"type": "tool", "state": "end", "name": "plot_outline"}
    elif wants_chapters:
        from . import chapters as chapters_module

        chapters = chapters_module.list_chapters(context.get("draft") or "")
        if not chapters:
            text = LOCAL_NOTICE + "编辑器里还没有正文。"
        else:
            total = sum(c["word_count"] for c in chapters)
            lines = [LOCAL_NOTICE, f"当前作品共 {len(chapters)} 章，{total} 字：", ""]
            for c in chapters:
                lines.append(f"- [{c['index']}] {c['title']}（{c['word_count']} 字）")
            lines.append("")
            lines.append("> 本地演示引擎只能查看结构；新增、删除或改写章节需要在配置模型后使用。")
            text = "\n".join(lines)
        yield {"type": "tool", "state": "start", "name": "list_chapters"}
        yield {"type": "tool", "state": "end", "name": "list_chapters"}
    elif wants_settings:
        loaded = _local_context_lines(context)
        if loaded:
            text = LOCAL_NOTICE + "已加载的设定：\n" + "\n".join(loaded)
        else:
            text = LOCAL_NOTICE + (
                "构思和记忆还是空的。先告诉我：主角是谁、想要什么、最大的阻碍是什么？"
                "我会按「设定采集」一步步写进工作区。"
            )
        yield {"type": "tool", "state": "start", "name": "workspace_status"}
        yield {"type": "tool", "state": "end", "name": "workspace_status"}
    elif wants_analysis:
        target = context.get("selection") or context.get("draft") or ""
        yield {"type": "tool", "state": "start", "name": "analyze_draft"}
        text = LOCAL_NOTICE + _local_analysis(target)
        yield {"type": "tool", "state": "end", "name": "analyze_draft"}
    else:
        text = LOCAL_NOTICE + _local_generic(message, context)
        if mode == "fast" and wants_kb:
            text += "\n\n> 提示：快速模式不连接知识库。切到「深度对话」可以直接检索参考桥段。"

    for i in range(0, len(text), 12):
        yield {"type": "delta", "text": text[i:i + 12]}
        await asyncio.sleep(0.008)
    for edit_payload in edit_payloads:
        yield {"type": "edit", "edit": edit_payload}
    if refs:
        yield {"type": "refs", "refs": refs}
    yield {"type": "done"}


def _build_skill_agent():
    settings = resolve_llm()
    return Agent(
        name="SkillAdmin",
        system_prompt=SKILL_ADMIN_SYSTEM,
        model=_build_model(settings),
        toolkit=tools_module.make_skill_admin_toolkit(),
        react_config=ReActConfig(max_iters=8),
    )


async def _stream_skill_agent(
    message: str,
    history: list[dict[str, Any]],
) -> AsyncGenerator[dict[str, Any], None]:
    agent = _build_skill_agent()
    prior = _history_messages(history)
    if prior:
        await agent.observe(prior)
    token = tools_module.set_context({})
    try:
        async for ev in agent.reply_stream(
            UserMsg(name="user", content=message),
            yield_final_msg=True,
        ):
            if isinstance(ev, str):
                continue
            mapped = _map_event(ev)
            if mapped:
                yield mapped
    finally:
        tools_module.reset_context(token)
    yield {"type": "done"}


def _skill_doc_from_message(message: str) -> str | None:
    lines = (message or "").splitlines()
    start = None
    for i, line in enumerate(lines):
        if line.strip() == "---":
            start = i
            break
    if start is None:
        return None
    for j in range(start + 1, len(lines)):
        if lines[j].strip() == "---":
            return "\n".join(lines[start:])
    return None


def _skills_summary_text() -> str:
    rows = skills_store.list_skills()
    if not rows:
        return "skills/ 下目前没有技能。"
    return "\n".join(
        f"- {r['name']}（{r['title'] or r['name']}）：{r['description'] or '（无描述）'}"
        for r in rows
    )


def _skill_name_in_message(message: str) -> str:
    names = [r["name"] for r in skills_store.list_skills()]
    for name in sorted(names, key=len, reverse=True):
        if name and name in (message or ""):
            return name
    return ""


async def _stream_skill_local(
    message: str,
    history: list[dict[str, Any]],
) -> AsyncGenerator[dict[str, Any], None]:
    msg = (message or "").strip()
    text = ""
    doc = _skill_doc_from_message(msg)
    if doc:
        lower = msg.lower()
        try:
            if any(k in msg for k in ("修改", "更新", "优化", "改写", "修正")) or "update" in lower:
                name = _skill_name_in_message(msg)
                if not name:
                    meta = skills_store._parse_frontmatter(doc)
                    name = meta.get("name") or ""
                if not name:
                    text = "没有识别到要修改哪个技能，请说明技能名。"
                else:
                    skill = skills_store.update_skill(name, doc)
                    text = f"已更新技能「{skill['name']}」（旧版已备份为 SKILL.md.bak）。"
            elif any(k in msg for k in ("新增", "新建", "创建")) or "create" in lower:
                skill = skills_store.create_skill("", doc)
                text = f"已创建技能「{skill['name']}」。"
            else:
                skill = skills_store.import_skill(doc)
                text = f"已导入技能「{skill['name']}」到 skills/{skill['name']}/SKILL.md。"
        except (ValueError, FileExistsError, FileNotFoundError) as exc:
            text = str(exc)
    elif any(k in msg for k in ("删除", "移除", "删掉", "去掉")):
        name = _skill_name_in_message(msg)
        if not name:
            text = "请说明要删除的技能名。当前技能：\n" + _skills_summary_text()
        else:
            try:
                res = skills_store.delete_skill(name)
                text = f"已删除技能「{res['name']}」，备份在 {res['archived']}。"
            except (ValueError, FileNotFoundError) as exc:
                text = str(exc)
    elif any(k in msg for k in ("列出", "列表", "有哪些", "清单", "全部技能")) or msg.lower() in (
        "skills", "技能", "技能列表",
    ):
        text = "当前技能列表：\n" + _skills_summary_text()
    elif any(k in msg for k in ("查看", "读取", "看看", "内容", "打开")):
        name = _skill_name_in_message(msg)
        if not name:
            text = "请说明要查看的技能名。当前技能：\n" + _skills_summary_text()
        else:
            try:
                skill = skills_store.get_skill(name)
                text = f"skills/{name}/SKILL.md：\n\n{skill['content']}"
            except (ValueError, FileNotFoundError) as exc:
                text = str(exc)
    else:
        text = (
            "当前未配置大模型，使用本地技能助手：可以直接说「列出技能」「查看 某个技能」"
            "「删除技能 某个技能」，或把完整的 SKILL.md（带 --- frontmatter）贴进来并说「导入技能」；"
            "也可以在右侧编辑器里手动修改/新增。配置模型后可以用对话协同优化技能。\n\n"
            + _skills_summary_text()
        )
    for i in range(0, len(text), 12):
        yield {"type": "delta", "text": text[i:i + 12]}
        await asyncio.sleep(0.005)
    yield {"type": "done"}


async def stream_skill_admin(
    message: str,
    history: list[dict[str, Any]],
) -> AsyncGenerator[dict[str, Any], None]:
    settings = resolve_llm()
    if not (AGENTSCOPE_READY and settings.enabled):
        async for ev in _stream_skill_local(message, history):
            yield ev
        return
    try:
        async for ev in _stream_skill_agent(message, history):
            yield ev
    except Exception as exc:
        yield {
            "type": "error",
            "text": f"模型调用失败：{exc}。已切换为本地技能助手。",
        }
        async for ev in _stream_skill_local(message, history):
            if ev["type"] in ("delta", "done"):
                yield ev


ASSET_LABELS = {"skills": "技能", "roles": "角色", "tools": "工具"}


def _asset_doc_from_message(message: str) -> str | None:
    doc = _skill_doc_from_message(message)
    if doc:
        return doc
    lines = (message or "").splitlines()
    for i, line in enumerate(lines):
        if line.strip().startswith("# "):
            return "\n".join(lines[i:])
    return None


def _doc_name(doc: str) -> str:
    for line in (doc or "").splitlines()[:20]:
        m = re.match(r"^name\s*:\s*(.+)$", line.strip())
        if m:
            return m.group(1).strip().strip('"').strip("'")
    for line in (doc or "").splitlines():
        s = line.strip()
        if s.startswith("# "):
            return s[2:].strip()[:60]
    return ""


def _asset_names(asset_type: str) -> list[str]:
    try:
        if asset_type == "skills":
            return [r["name"] for r in skills_store.list_skills()]
        return [r["name"] for r in agent_assets.list_assets(asset_type)]
    except Exception:  # noqa: BLE001
        return []


def _asset_name_in_message(message: str, asset_type: str) -> str:
    names = _asset_names(asset_type)
    for name in sorted(names, key=len, reverse=True):
        if name and name in (message or ""):
            return name
    return ""


def _guess_asset_type(message: str, default: str = "skills") -> str:
    msg = message or ""
    low = msg.lower()
    if "角色" in msg or "role" in low:
        return "roles"
    if "工具" in msg or "tool" in low:
        return "tools"
    if "技能" in msg or "skill" in low:
        return "skills"
    return default if default in ASSET_LABELS else "skills"


def _find_asset_target(message: str, preferred: str) -> tuple[str, str]:
    order = [preferred] + [t for t in ("skills", "roles", "tools") if t != preferred]
    for atype in order:
        name = _asset_name_in_message(message, atype)
        if name:
            return atype, name
    return preferred, ""


def _asset_summary(asset_type: str) -> str:
    if asset_type == "skills":
        return _skills_summary_text()
    try:
        rows = agent_assets.list_assets(asset_type)
    except Exception as exc:  # noqa: BLE001
        return f"读取{ASSET_LABELS[asset_type]}失败：{exc}"
    if not rows:
        return f"{asset_type}/ 下目前没有{ASSET_LABELS[asset_type]}。"
    lines = []
    for r in rows:
        flag = "" if r.get("enabled", True) else "（已停用）"
        extra = ""
        if asset_type == "roles":
            extra = f"｜阶段 {r.get('stage') or '通用'}"
        elif asset_type == "tools":
            extra = f"｜{'内置' if r.get('kind') == 'builtin' else '自定义流程'}｜{r.get('category') or '通用'}"
        lines.append(
            f"- {r['name']}（{r.get('title') or r['name']}{flag}）{extra}："
            f"{r.get('description') or '（无描述）'}"
        )
    return "\n".join(lines)


def _asset_detail(asset_type: str, name: str) -> tuple[str, str]:
    """Return (path, content)."""
    if asset_type == "skills":
        skill = skills_store.get_skill(name)
        return f"skills/{name}/SKILL.md", skill["content"]
    row = agent_assets.get_asset(asset_type, name)
    return row["path"], row["content"]


def _explicit_new_name(message: str) -> str:
    m = re.search(
        r"(?:新建|新增|创建)(?:一个|个)?\s*(?:角色|工具|技能)\s*[「『\"']?([^「」『』\"'\s，,：:]+)",
        message or "",
    )
    return m.group(1) if m else ""


async def _stream_asset_local(
    message: str,
    history: list[dict[str, Any]],
    asset_type: str = "all",
) -> AsyncGenerator[dict[str, Any], None]:
    msg = (message or "").strip()
    default_type = asset_type if asset_type in ASSET_LABELS else "skills"
    text = ""
    doc = _asset_doc_from_message(msg)
    lower = msg.lower()
    try:
        if doc:
            atype = _guess_asset_type(msg, default_type)
            label = ASSET_LABELS[atype]
            if any(k in msg for k in ("修改", "更新", "优化", "改写", "修正", "调整")) or "update" in lower:
                name = _asset_name_in_message(msg, atype) or _doc_name(doc)
                if not name:
                    text = f"没有识别到要修改哪个{label}，请说明名称。"
                elif atype == "skills":
                    skills_store.update_skill(name, doc)
                    text = f"已更新技能「{name}」（旧版已备份为 SKILL.md.bak）。"
                else:
                    row = agent_assets.update_asset(atype, name, doc)
                    text = f"已更新{label}「{row['name']}」（旧版已备份为 {row['path']}.bak）。"
            elif any(k in msg for k in ("新增", "新建", "创建")) or "create" in lower:
                name = _asset_name_in_message(msg, atype) or _explicit_new_name(msg) or _doc_name(doc)
                if atype == "skills":
                    skill = skills_store.create_skill(_doc_name(doc) or name, doc)
                    text = f"已创建技能「{skill['name']}」。"
                else:
                    row = agent_assets.create_asset(atype, "", doc)
                    text = f"已创建{label}「{row['name']}」：{row['path']}"
            else:
                if atype == "skills":
                    skill = skills_store.import_skill(doc)
                    text = f"已导入技能「{skill['name']}」到 skills/{skill['name']}/SKILL.md。"
                else:
                    row = agent_assets.create_asset(atype, "", doc)
                    text = f"已导入{label}「{row['name']}」：{row['path']}"
        elif any(k in msg for k in ("删除", "移除", "删掉", "去掉")):
            atype = _guess_asset_type(msg, default_type)
            atype, name = _find_asset_target(msg, atype)
            if not name:
                text = (
                    f"请说明要删除的{ASSET_LABELS[atype]}名。当前{ASSET_LABELS[atype]}：\n"
                    + _asset_summary(atype)
                )
            elif atype == "skills":
                res = skills_store.delete_skill(name)
                text = f"已删除技能「{res['name']}」，备份在 {res['archived']}。"
            else:
                res = agent_assets.delete_asset(atype, name)
                text = f"已删除{ASSET_LABELS[atype]}「{res['name']}」，备份在 {res['archived']}。"
        elif any(k in msg for k in ("列出", "列表", "有哪些", "清单", "全部", "所有")) or msg.lower() in (
            "skills", "技能", "技能列表", "roles", "角色", "角色列表", "tools", "工具", "工具列表",
        ):
            if ("全部" in msg or "所有" in msg or "资产" in msg) or ("角色" in msg and "工具" in msg):
                text = (
                    "当前技能列表：\n" + _asset_summary("skills")
                    + "\n\n当前角色列表：\n" + _asset_summary("roles")
                    + "\n\n当前工具列表：\n" + _asset_summary("tools")
                )
            else:
                atype = _guess_asset_type(msg, default_type)
                text = f"当前{ASSET_LABELS[atype]}列表：\n" + _asset_summary(atype)
        elif any(k in msg for k in ("查看", "读取", "看看", "内容", "打开")):
            atype = _guess_asset_type(msg, default_type)
            atype, name = _find_asset_target(msg, atype)
            if not name:
                text = (
                    f"请说明要查看的{ASSET_LABELS[atype]}名。当前{ASSET_LABELS[atype]}：\n"
                    + _asset_summary(atype)
                )
            else:
                path, content = _asset_detail(atype, name)
                text = f"{path}：\n\n{content}"
        else:
            text = (
                "当前未配置大模型，使用本地资产助手：可以说「列出角色」「查看 审稿编辑」"
                "「删除工具 某工具」「新建角色 …并粘贴 Markdown」，或把带 frontmatter 的完整卡片贴进来并说「导入角色/导入工具/导入技能」；"
                "也可以在左侧列表和编辑器里手动增删改。配置模型后可用对话协同优化技能、角色与工具。\n\n"
                "当前技能列表：\n" + _asset_summary("skills")
                + "\n\n当前角色列表：\n" + _asset_summary("roles")
                + "\n\n当前工具列表：\n" + _asset_summary("tools")
            )
    except (ValueError, FileExistsError, FileNotFoundError) as exc:
        text = str(exc)
    for i in range(0, len(text), 12):
        yield {"type": "delta", "text": text[i:i + 12]}
        await asyncio.sleep(0.005)
    yield {"type": "done"}


def _build_asset_agent():
    settings = resolve_llm()
    return Agent(
        name="AssetAdmin",
        system_prompt=ASSET_ADMIN_SYSTEM,
        model=_build_model(settings),
        toolkit=tools_module.make_asset_admin_toolkit(),
        react_config=ReActConfig(max_iters=10),
    )


async def _stream_asset_agent(
    message: str,
    history: list[dict[str, Any]],
) -> AsyncGenerator[dict[str, Any], None]:
    agent = _build_asset_agent()
    prior = _history_messages(history)
    if prior:
        await agent.observe(prior)
    token = tools_module.set_context({})
    try:
        async for ev in agent.reply_stream(
            UserMsg(name="user", content=message),
            yield_final_msg=True,
        ):
            if isinstance(ev, str):
                continue
            mapped = _map_event(ev)
            if mapped:
                yield mapped
    finally:
        tools_module.reset_context(token)
    yield {"type": "done"}


async def stream_asset_admin(
    message: str,
    history: list[dict[str, Any]],
    asset_type: str = "all",
) -> AsyncGenerator[dict[str, Any], None]:
    settings = resolve_llm()
    if not (AGENTSCOPE_READY and settings.enabled):
        async for ev in _stream_asset_local(message, history, asset_type):
            yield ev
        return
    try:
        async for ev in _stream_asset_agent(message, history):
            yield ev
    except Exception as exc:
        yield {
            "type": "error",
            "text": f"模型调用失败：{exc}。已切换为本地资产助手。",
        }
        async for ev in _stream_asset_local(message, history, asset_type):
            if ev["type"] in ("delta", "done"):
                yield ev


async def stream_chat(
    mode: str,
    message: str,
    history: list[dict[str, Any]],
    context: dict[str, Any],
) -> AsyncGenerator[dict[str, Any], None]:
    context = dict(context or {})
    context["mode"] = mode
    if not context.get("session_history"):
        context["session_history"] = list(history or [])[-24:]
    settings = resolve_llm()
    if not (AGENTSCOPE_READY and settings.enabled):
        async for ev in _stream_local(mode, message, context):
            yield ev
        return

    try:
        async for ev in _stream_agent(mode, message, history, context):
            yield ev
    except Exception as exc:  # surface a usable message instead of a broken stream
        yield {
            "type": "error",
            "text": f"模型调用失败：{exc}。已切换为本地引擎。",
        }
        async for ev in _stream_local(mode, message, context):
            if ev["type"] in ("delta", "done"):
                yield ev


def runtime_info() -> dict[str, Any]:
    from . import websearch
    from .config import model_settings_status

    settings = resolve_llm()
    search = websearch.resolve_search()
    status = model_settings_status()
    return {
        "agentscope": AGENTSCOPE_READY,
        "model_enabled": settings.enabled,
        "provider": settings.provider,
        "provider_label": settings.label,
        "model": settings.model if settings.enabled else "",
        "mode": "llm" if settings.enabled else "local",
        "model_source": status.get("source") or "",
        "temperature": settings.temperature,
        "search": {"enabled": search.enabled, "provider": search.provider},
        "config_files": list(ENV_FILES),
    }
