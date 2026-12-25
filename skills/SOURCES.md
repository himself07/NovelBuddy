# Skills 来源与许可说明

本目录下的技能文档是 NovelBuddy 自己维护的写作技能。2026-12-17 参考了以下 GitHub 开源项目进行丰富和重写；所有条目均按 NovelBuddy 的文件工作区、工具和术语重写为方法摘要，并各自在 SKILL.md 末尾标注来源，未直接复制上游全文。

| 仓库 | 许可 | 本次主要借鉴 | 链接 |
|---|---|---|---|
| zenstory-ai/oh-story-claudecode | MIT | story-long-write（单章流程、竖屏网感、开篇套路、批次查缺、爽点倒推、详略四档）、story-deslop（三层去AI味）、story-review、story-import（逆向大纲）、story-long-analyze（拆文流程） | https://github.com/zenstory-ai/oh-story-claudecode |
| tance-mang/chinese-webnovel-skills | MIT | outline（三层大纲、黄金三章、章纲四要素）、hook（开篇七式、章尾八式）、shuangdian（三段式、打脸四拍、升级链）、deslop / human / emotion（去AI味与情绪演法）、continuity（八项核对与证据分级）、memory（档案与续写回顾）、review（六维留存诊断） | https://github.com/tance-mang/chinese-webnovel-skills |
| PenglongHuang/chinese-novelist-skill | MIT | chapter-checklist（写前/写中/写后/收尾四阶段）、chapter-state（章节摘要、事实词典、信息边界、完成门槛）、plot-structures（三幕/英雄之旅/悬疑/言情结构） | https://github.com/PenglongHuang/chinese-novelist-skill |
| lulong-22/novel-writer-skill | MIT | 行文逻辑通顺、叙事一致性（视角越权/行为动机）、世界观物质/经济自洽、设定库跨章自洽、爽点节奏量化、代价守恒、合规分级与三档结论 | https://github.com/lulong-22/novel-writer-skill |
| xifeng-novel/novel-doctor | MIT | 物理感知写作铁律（禁旁白/情绪概括词、动词匹配、液体/声音/空间逻辑、每章必检）、签约/推审诊断与排版标点检查 | https://github.com/xifeng-novel/novel-doctor |

检索过程中还看到未采用内容的其他仓库（许可不明或非目标方向）：`xiaotiewinner/xt-webnovel-writing`（无许可证，仅了解目录结构）、`lingfengQAQ/webnovel-writer`（GPL-3.0，长线记忆/归档思路仅作参考未复制文本）、`Narcooo/inkos`（AGPL-3.0）、`doristt505/CC_text`（无许可证）。为控制许可风险，正式技能仅吸收 MIT 项目的**方法论要点**并重写。

## 使用原则

- 这些都是外部方法论来源，NovelBuddy 的技能以本地工具（`list_chapters`、`read_file`、`search_book`、`recall`、`propose_edit`、`write_file` 等）和「章节/构思/记忆」工作区为准。
- 上游更新后如需同步，请重新核对仓库许可与变更，再修改对应 `SKILL.md` 并在文件末尾更新来源行。
- 如果某份技能被大幅重写，请保留其来源说明，便于追溯方法出处。


## 2026-12-17 深度吸收（Oh Story 方向）

进一步对照 Oh Story 的完整工程体系后，NovelBuddy 吸收并重写为内置能力（不是复制脚本）：

- **文件系统当记忆**：新增 `追踪/追踪状态.json`（唯一事实源）+ 自动生成的 `上下文.md`（7 栏状态卡）、`伏笔.md`、`角色状态.md`、`作者真相.md`、`读者已知.md` 双时间线；实现见 `app/story_state.py`，工作区支持 `追踪/` 目录。
- **写前守卫 / 写后扫描**：`story_pre_write`、`story_post_check`、`update_story_tracking` 工具与 `/api/novels/{id}/story-state|story-check|story-tracking`；缺单章/区间细纲阻断，上一章未入账/追踪过期/伏笔到期提醒，写后扫半截断章、大纲词漏入正文、AI 腔与过于工整的段落。
- **8 个角色与 5 段式题材包**：`skills/写作工程/SKILL.md` 定义大纲架构师/正文写手/审稿编辑/一致性检查员/人设设计师/考据研究员/书稿检索员/拆书抽取员；`skills/写作工程/references/` 提供题材包索引与 10 份代表性题材包（通用长篇、都市脑洞系统、传统玄幻仙侠、历史架空权谋、悬疑灵异、古言宅斗重生、豪门虐恋追妻、短篇复仇打脸、短篇悬疑反转、短篇甜宠暗恋）。
- 参考仓库：`zenstory-ai/oh-story-claudecode`（MIT）、`tance-mang/chinese-webnovel-skills`（MIT）、`PenglongHuang/chinese-novelist-skill`（MIT）、`lulong-22/novel-writer-skill`（MIT）、`xifeng-novel/novel-doctor`（MIT）。所有内容为本项目按自身工作区、工具和术语重写的方法摘要；未克隆上游仓库进本仓库，后续无需再读取上游文件即可运行。

## 2026-12-21 故事卡标准与核心创作流程

- **故事卡从“简练提纲”升级为可迁移故事弧**：参考 Oh Story 的 story-arc 与 `tance-mang/chinese-webnovel-skills` 的 outline/shuangdian 层级分工，故事卡要求至少 10 个按起承转合排列的剧情点（建议 10–14 点）、200–400 字网文语言完整梗概、主角目标、落地结局、明暗双线、角色/剧情/格局影响，以及 2–4 句逐字来自原文的短摘录（quotes，标注章节）。抽取与审稿 prompt、质量校验、`app/cards.py`、编辑接口与前端编辑表单统一执行该标准。
- **核心创作顺序**：新增 `skills/故事卡改编/SKILL.md` 与 `match_story_cards` / `update_story_card` 工具，并在 `skills/写作工程/`、`skills/大纲规划/`、`skills/章节创作流程/` 及主 agent 提示词中固定为「先匹配故事卡 → 命中则读完整故事卡并改编成本书剧情骨架 → 再匹配桥段卡细化单章爽点」；单章已有骨架时可直接走桥段卡，未命中故事卡时明确降级到「大纲规划」+ 桥段卡。方法论来自本项目对上述 MIT 仓库的结构迁移思路整理，未新增外部文本复制。
