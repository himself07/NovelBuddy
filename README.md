# NovelBuddy · 网文灵感引擎

面向网文作者的工作台：**把已有作品拆成可迁移的爽点结构，再把这些结构用回自己的新书。**

左侧作品与知识库，中间是编辑器，右侧是 agent。快速模式聊写作本身，深度模式接入爽点知识库，检索真实作品的桥段结构。

---

## 为什么不是"章节摘要工具"

作者需要的不是"这一章讲了什么"，而是：

- 这段为什么爽？
- 爽感由哪几个动作完成？
- 换掉人物和世界观，这个结构还能不能用？

所以知识库按**三种粒度**组织，写作时按需调用：

| 粒度 | 回答的问题 | 典型用法 |
|---|---|---|
| **桥段卡** `trope` | 这一章爽不爽？ | 1–3 章内的最小戏剧单元：情绪蓄力 → 阈值突破 → 快感释放 |
| **故事卡** `story` | 这一段多章剧情怎么排？ | 起承转合、明暗双线、关键节点画面、事件结果与多维影响 |
| **人设卡** `character` | 这个人遇到事会怎么干？ | 不绑定剧情的性格说明书：反差、底线软肋、说话办事习惯 |

桥段卡字段：

| 字段 | 作用 |
|---|---|
| `type` | 爽点类型（打脸 / 升级 / 身份揭露 / 绝境反杀…） |
| `title` | 具体、有画面感的短标题 |
| `summary` | 桥段梗概：谁在什么处境下做了什么，造成什么反应 |
| `payload.hook` | 情绪钩子：期待感怎么建立 |
| `payload.conflict` | 核心冲突：表面什么与真实什么在碰撞 |
| `payload.release` | 爽点释放：主角用什么完成反转 |
| `payload.loop` | 局部闭环：围观者态度或局势如何改变 |
| `mechanism` / `template` | 爽感机制与可迁移模板 |
| `quality` | 质量分 0–100，拆书时用于过滤 |
| `excerpt` / `scene_text` | 原文出处，供核对与深读 |

故事卡在 `payload.steps` 里存分步剧情（关键步骤带子步骤），`payload.lines` 存明暗双线，`payload.impact` 存角色/剧情/格局影响。人设卡在 `payload` 里存反差、图什么、不干啥、毛病、说话办事习惯与原文佐证。

---

## 质量优先，不是拆得越多越好

拆书以**大模型为主**：桥段卡、故事卡、人设卡都由模型按完整结构生成；规则引擎只保留为无模型时的演示兜底，不再参与正式知识生产。入库前有四道闸门：

1. **完整性**：桥段卡必须同时有“情绪债 → 反转/亮底牌 → 可见反应”，停在“强光闪过/就在这时”的未兑现片段直接丢弃。故事卡必须有真正的“合”：写清最终得到/失去什么、关系或格局如何不可逆改变；“决心离开/决定分手/正面相遇/强撑”不算结局。
2. **可读性**：summary 只写事件层，禁止“镜头切到/切回/画面/特写/拉远”等分镜术语；故事卡的人物用角色代称，不用指代不明的“他/她”。
3. **标准化**：先做一次全书角色识别，建立“真实人名 → 男主/女主/男反/女反/配角1/男主父母…”映射；所有卡片正文统一使用角色代称，原文引用只作为证据保留。
4. **向量去重**：每张新卡入库前与存量知识计算向量相似度（语义模型优先，本地向量兜底）；近似重复直接跳过，避免同一桥段/故事/人设反复堆积。

桥段卡另有硬预算：`字数 / 6000`，最低 8 张、最高 40 张；故事卡最多 12 张（按字数切弧），人设卡最多 4 张。宁可少一张，不塞一张水文。

---

## 三个闭环

1. **拆书**：导入 txt → 切章、切场景 → 全书角色识别（建立角色映射）→ 逐章桥段卡 / 按剧情弧故事卡 / 人设卡 → 完整性校验 → 向量去重 → 分粒度入库、建索引。
2. **检索**：结构化过滤 + 关键词召回 + 向量语义召回，按“快 → 准 → 深”切换；支持按桥段卡/故事卡/人设卡过滤。
3. **迁移**：深度对话里让 agent 按粒度检索，生成大纲/桥段/人设/台词，满意的方案存进灵感本。

---

## 快速开始

需要 Python 3.11+（推荐 3.12）与 [uv](https://docs.astral.sh/uv/)。

```bash
./run.sh
# 打开 http://127.0.0.1:8787
```

首次启动会自动创建数据库，并导入一部原创示例作品《剑起微尘》，用规则引擎拆出约 8 张桥段卡、1 张故事卡和 1 张人设卡，同时生成一个空白书稿和两条灵感。

`.env` 会在启动时自动加载；如果只有 `.env.example` 且其中配置了密钥，也会作为兜底读取（日志会提示迁移到 `.env`）。

手动安装：

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt
.venv/bin/uvicorn app.main:app --port 8787
```

---

## 导入参考作品

- **多选文件**：一次选择多个 `.txt` / `.md`，每个文件成为一部独立参考作品。
- **文件夹**：选择整个目录会递归读取其中的 `.txt` / `.md`。
- **拖拽**：支持把文件或文件夹直接拖进导入弹窗。
- **粘贴**：也可以直接粘贴一本正文。

批量导入时每本书独立建拆书任务，后台最多 3 个并发，前端显示总体进度；失败或跳过的文件会单独提示。

### 长书拆解：可恢复、可取消、不重复烧 token

- **逐章检查点**：每拆完一章就把该章结果写入 `extract_checkpoints`，再调用下一章；中途失败、取消或服务重启，都不会丢掉已拆完的章节，也不会重新调用这些章节的模型。
- **不先删旧结果**：新卡片全部就绪后才在一个事务里替换旧卡片；拆到一半失败时，原来的知识库仍然完整。基础桥段卡发布后，故事卡/人设卡阶段继续断点续跑。
- **硬超时与重试**：每次模型请求有 90 秒硬超时（`NOVELBUDDY_LLM_TIMEOUT`），仅对超时、网络错误、429、5xx 做有限退避重试（`NOVELBUDDY_LLM_RETRIES`，默认 2 次）；400/401 等错误直接失败，不做无意义重试。
- **连续失败熔断**：连续 3 章模型调用失败会自动暂停任务并保留检查点，避免模型服务挂掉时继续把整本书的请求烧完。
- **卡死回收**：任务运行期间每 10 秒心跳更新任务时间；服务重启或任务失联超过 120 秒，任务会自动标记为「中断」而不是永远停在某个百分比，并给出「继续拆解」。
- **取消与续跑**：拆书中可点「取消拆解」，当前这次模型调用会被中断，已完成章节保留；书页「继续拆解」从检查点继续，「从头重拆」才会清空检查点重新开始。
- **用量保留**：失败/中断的任务也会把已消耗的 token 用量写回任务结果，后台用量统计不丢账。

### 内置公版优质书数据

`data/books/` 已备好 13 部公版中文长篇（约 690 万字），可直接用「导入文件夹」选中该目录批量拆书：

```bash
# 需要 zhconv 做繁转简（可选，缺失时保留原文繁体）
uv pip install --python .venv/bin/python zhconv
.venv/bin/python tools/fetch_books.py --list      # 查看书目
.venv/bin/python tools/fetch_books.py --all       # 下载全部
.venv/bin/python tools/fetch_books.py --id 23962  # 只下载西游记
```

书目清单在 `tools/book_sources.json`，下载记录（来源链接、许可证、字数、章节数、SHA-256）在 `data/books/manifest.jsonl`。脚本会去掉古登堡页眉页脚、转简体、统一回目标题格式，输出可被 `split_chapters()` 直接识别的 `.txt`。文件名形如 `23962-西游记.txt`，导入时自动去掉编号前缀作为书名。

**数据源与版权边界**：目前只从 [Project Gutenberg](https://www.gutenberg.org/) 下载公版书。现代网文（起点/番茄/晋江等）均受版权保护，请勿从盗版站抓取全文；自己的授权书稿、平台允许导出的内容，或明确 CC 授权的作品，可自行转成 txt 后导入。其他可用的合法来源：

| 来源 | 用途 | 接口 |
|---|---|---|
| Project Gutenberg / Gutendex | 公版全文，`text/plain; charset=utf-8` | `https://gutendex.com/books/?languages=zh&search=书名` |
| 维基文库 | 公版/自由许可中文文本，可按回目抓取 | MediaWiki API `https://zh.wikisource.org/w/api.php` |
| Open Library | 书目元数据与借阅链接（非全文直下） | `https://openlibrary.org/search.json?title=书名` |
| Internet Archive | 公版扫描件与文本，需逐条核对版权 | `https://archive.org/advancedsearch.php` |

> 注意：网络小说存档站上虽有大量 txt，但多为未经授权的转载，本项目不使用也不建议作为数据源。

### 当前热门网文：仅元数据清单

`tools/hot_webnovels.json` 收录了 2026-12-15 起点月票/畅销/留存榜与番茄巅峰/完本榜的 25 部热门作品（完本与连载都有），字段含书名、作者、平台、题材、状态、榜单信号、标签和拆书价值。它**只有元数据，不含正文**。

商业网文的全文受著作权保护，无论完本还是连载，都不能从未授权站点抓取；这里也不提供此类数据源。合法获取路径：

1. 在起点 / 番茄 / 晋江等官方渠道购买或按平台规则阅读；
2. 若平台允许导出/复制，或你持有作者、出版社授权，把正文保存为 `.txt`；
3. 放进 `data/books/`，或用导入弹窗的「粘贴」直接导入，后续的切章、角色识别、卡片抽取照常运行。

批量书稿可用 `tools/import_local_books.py` 预处理：把**已获授权**的 `.txt` / `.md` 放进 `data/incoming/`，运行：

```bash
.venv/bin/python tools/import_local_books.py --dry-run  # 预览
.venv/bin/python tools/import_local_books.py            # 规范化到 data/books/
```

脚本只读取本地文件、不联网，会按文件名匹配热门清单补上平台/题材/状态，写入同一个 `manifest.jsonl`（`source` 标为 `user-provided`，请自行确认使用权）。

## 配置模型（可选）

**不配置也能用**：桥段卡走规则演示，对话走本地演示引擎（规则 + 检索 + 结构化建议）。但规则模式不会生成故事卡/人设卡，桥段卡也不做角色标准化和语义去重。

**推荐在后台界面配置**：主界面右上角点击模型状态徽标（或「主菜单 → 模型配置」）进入管理界面「Agent 模型配置」，选择服务商、模型、填写 API Key 与 Base URL，保存后立即生效，可点「测试连接」检查连通性。后台配置保存在 `data/model_config.json`，优先级高于环境变量；点「清除后台配置」可恢复跟随 `.env`。如果右上角显示「本地演示引擎」，说明当前没有配置 Key，对话不会调用真正的大模型。

也可以在 `.env` 或环境变量中配置任意 OpenAI 兼容端点，拆书使用大模型生成桥段卡/故事卡/人设卡并建立角色映射；配置 embedding 后，入库去重和深召使用语义向量：

```bash
export NOVELBUDDY_API_KEY=sk-...
export NOVELBUDDY_BASE_URL=https://api.deepseek.com/v1
export NOVELBUDDY_MODEL=deepseek-chat
```

智谱 GLM 可直接用 `GLM_API_KEY`，自动使用 `embedding-3` 做向量：

```bash
export GLM_API_KEY=...
export NOVELBUDDY_EMBED_MODEL=embedding-3
export NOVELBUDDY_EMBED_DIM=1024
```

embedding 配置是独立的：即使聊天走 DeepSeek，只要设置 `GLM_API_KEY` + `NOVELBUDDY_EMBED_MODEL=embedding-3`，入库去重和深召就会走 GLM。

也可以直接设置各家 Key，应用会自动识别：`DEEPSEEK_API_KEY`、`DASHSCOPE_API_KEY`、`MOONSHOT_API_KEY`、`ZHIPUAI_API_KEY`、`GLM_API_KEY`、`OPENAI_API_KEY`、`SILICONFLOW_API_KEY`，以及本地 `OLLAMA_API_KEY` + base URL。

完整变量见 `.env.example`。

### 联网搜索（可选）

`web_search` 支持 Tavily / 博查 / Serper：

```bash
export NOVELBUDDY_SEARCH_PROVIDER=tavily   # tavily / bocha / serper
export NOVELBUDDY_SEARCH_API_KEY=...
```

也可以用 `TAVILY_API_KEY`、`BOCHA_API_KEY`、`SERPER_API_KEY` 自动识别。未配置时工具会明确告诉 agent “信息可能过时”，不会失败，也不影响离线使用。搜索只用于时效性信息（平台规则、榜单、新闻、新词），剧情和设定仍然查本地工作区。

---

## 三级召回

| 精度 | 方法 | 典型耗时 | 适用 |
|---|---|---|---|
| P1 快召 | SQL 过滤 + 分词 LIKE（类型/强度/作品） | 毫秒 | "给我所有打脸类""强度 4 以上" |
| P2 精召 | SQLite FTS5 / BM25 + jieba 分词 + 领域同义词扩展 | 十毫秒 | "退婚打脸""拍卖会夺宝" |
| P3 深召 | 向量余弦召回 + BM25，RRF 融合，强度与来源多样性重排 | 几十毫秒 | "越阶反杀""开篇金手指"这类口语化查询 |

实现在 `app/retrieve.py`。查询会做**领域扩展**：例如"越阶反杀"会自动加入"绝境 / 底牌 / 逆转"等同义信号，避免字面不匹配。检索结果按来源作品做多样性约束，防止一本书刷屏。

> 语义向量优先：配置 `NOVELBUDDY_EMBED_MODEL`（OpenAI 兼容 `/embeddings`）后，入库去重和深召都走真语义向量；本地字符 n-gram 哈希向量只做离线兜底。入库时会同时保留本地向量，换模型后旧卡片仍可被召回。

---

## RAG 与记忆：怎么用、用什么

这个项目的知识单元是**结构化卡片**，不是原始文本块。纯 RAG（切块 + 向量 top-k）只能解决“找到相似文本”，解决不了“这张卡是否完整、是否可迁移、属于哪个粒度”。推荐分层：

- **结构化过滤**：先按 `kind / 类型 / 质量 / 角色 / 题材` 缩小范围；
- **混合召回**：BM25 + 向量；中文 embedding 可选 BGE-M3、bge-large-zh、Qwen3-Embedding；
- **重排**：bge-reranker-v2-m3 或模型自评，把“结构相似”排在“字面相似”前面；
- **RAG 只用于原文证据**：卡片正文是抽象结构，真正需要 RAG 深读的是原文片段和跨书细节。

开源组件取舍：

- **向量库**：`sqlite-vec`（和现有 SQLite 无缝）、Qdrant（多用户/过滤强）、Chroma（轻量原型）；
- **RAG 编排**：LlamaIndex / Haystack / RAGFlow；RAGFlow 更适合长篇小说解析和混合检索；
- **记忆**：AgentScope 自带 memory 管会话；跨会话长期记忆用 Mem0 或 Letta（用户偏好、项目圣经、已否决方案）；
- **不建议**直接引入重型 RAG 平台当核心：这个项目的壁垒是卡片 schema、角色标准化和质量闸门，RAG 只是召回层。

---

## Agent 设计

框架：**AgentScope 2.x**（`Agent` + `Toolkit` + `ReActConfig` + `LocalSkillLoader`）。

### 快速模式

写作搭档，可用工具：

- `analyze_draft`：诊断爽点密度、节奏、该补的位置
- `read_draft(source, start, length)`：读取编辑器全文或选中内容，改稿前拿完整原文
- `list_chapters` / `read_chapter`：查看章节文件、读取某一章
- `list_files` / `read_file`：浏览 章节/构思/记忆/追踪 工作区，读取任意 md/json 文件
- `workspace_status`：检查构思/记忆哪些还是空模板，决定要不要先做设定采集
- `recall(query)`：在构思/记忆里按相关性取事实与出处，避免整份加载
- `story_pre_write(chapter)`：写前守卫。检查目标章细纲（支持单章与区间细纲）、追踪状态是否损坏、上一章是否入账、正文是否被手改、伏笔是否到期、活跃角色是否缺快照，并附带续写状态卡
- `story_post_check(chapter, text)`：写后体检。扫描半截断章、引号不配对、大纲词漏入正文、AI 腔、破折号/连接词过密、段落过于工整与超长段落
- `update_story_tracking(chapter, summary, changes_json)`：把本章摘要、伏笔、角色快照、作者真相/读者已知事件、下一章承诺写入 `追踪状态.json` 并刷新派生视图
- `editor_review(target, chapter, text, focus)`：审稿编辑规则体检。审中间成果（大纲/细纲/人设/开篇方案）或最终章节，返回规则证据、P0/P1/P2 问题、评分初判与人工审稿清单
- `list_roles` / `read_role`：查看后台可管理的专职角色及完整职责、工具与边界
- `list_tool_defs` / `read_tool_def`：查看工具定义、启用状态、角色映射和自定义流程工具
- `search_book(query)`：全书检索，回答“这个角色上次出场在哪章”
- `consistency_check()`：章节序号、标点混用、超长段落、本书禁用词
- `web_search(query)`：联网查时效性信息（需配置搜索服务），结果带链接
- `list_skills` / `read_skill` / `write_skill`：技能自检与更新（写入自动备份）
- `list_skill_resources` / `read_skill_resource`：读取技能附带的题材包、参考文档等资源（只允许 md/json/txt/yaml，防止路径穿越）
- `propose_edit(new_text, target, chapter, note)`：提交改稿，支持选区 / 单章 / 全文
- `add_chapter` / `delete_chapter`：新增或删除章节文件
- `write_file` / `create_file` / `delete_file`：改写或增删 构思/记忆 文件
- `batch_replace(find, replace, chapters)`：多文件批量替换，以改稿提案提交
- `plot_outline`：生成分章大纲，并把知识库同类爽点作为参考嵌入
- `save_inspiration`：把方案存进灵感本
- `list_beat_types`：读取分类体系

不连接知识库，响应更轻。

### 深度模式

在快速模式之上增加：

- `search_beats(query, beat_type, precision, limit, kind)`：三级召回，`kind` 指定桥段卡/故事卡/人设卡
- `read_beat(beat_id)`：读取完整卡片（桥段卡含原文，故事卡含分步剧情，人设卡含性格与佐证）
- `kb_overview`：知识库规模、三种粒度分布与质量均分

系统提示要求“先检索、再建议、引用真实卡片”，并按粒度翻译成写作方案：桥段卡保留压制→反转→反应的节奏，故事卡保留节拍与明暗线，人设卡保留性格与行为逻辑。检索命中会通过 SSE 的 `refs` 事件回传到前端，渲染成可点击的引用卡片。

### 角色、技能、工具怎么协作

- **角色**（`agent_assets/roles/`）回答“谁来做、做到哪、不能做什么”：frontmatter 声明主要工具与参考技能，正文写职责、方法、输入输出与边界。主提示词注入启用角色索引，模型用 `list_roles` / `read_role` 按任务切换帽子。
- **技能**（`skills/`）回答“怎么做”：方法论与检查表（审稿诊断、连贯性体检、去AI味、章节创作流程等），题材包通过 `list_skill_resources` / `read_skill_resource` 按节读取。
- **工具**（`app/tools.py` + `agent_assets/tools/`）回答“能做什么”：读取/检索/守卫/审稿底稿/改稿提案/追踪更新。对正文和文件的写入统一走逐段提案，由作者接受后才落盘；工具定义可由后台管理启停与说明。
- **典型链路**：`/api/chat` 先组装筛选后的上下文与写前守卫 → 按任务读角色与相关技能 → 调工具取证据/提交提案 → 写后体检与审稿编辑意见 → 同步记忆与追踪。
- **会话上下文自动加载**：同一 `session_id` + 作品 + 模式（快速/深度）的对话会写入 `chat_messages`；每次请求服务端自动读取最近历史并与客户端携带的历史合并（去重、截断预算）后交给 agent。因此刷新页面、换标签页、前端未传 history 时也能接着上下文聊；前端进入作品/切换模式时从 `/api/history` 恢复缺失记录，「清空」会同时清理服务端该会话历史。
- **当前取舍**：采用单 agent 多角色帽子，而不是为每个角色起独立子 agent，节省 token 与延迟，适合网文日更交互；角色到工具的映射目前是提示词约束而非硬权限。可继续优化的方向：可选的角色级工具白名单、按任务自动推荐角色/技能、审稿与一致性检查并行、用历史采纳率回测角色/技能配置。

### 改稿闭环：Agent 直接改正文

Agent 不只对话，也能改左侧正文，但**不直接覆盖**：

1. 用户选中一段说“润色这段”、说“把第 3 章节奏收紧”，或说“新增一章”。
2. Agent 用 `read_draft` / `read_chapter` 取原文，改写后调用 `propose_edit(target=selection|chapter|draft)`，或用 `add_chapter` / `delete_chapter` 提交章节结构改动。
3. 服务端按段落做 diff（`app/diff.py`），通过 SSE `edit` 事件把逐段差异推给前端。
4. 前端自动切到正文区的「改稿审阅」视图：改动直接嵌在正文段落之间，每段有「接受 / 拒绝」，顶部有「全部接受 / 全部放弃 / 返回编辑」。对话里同时保留一份 diff 卡片。
5. 每次决定即时写回正文并触发自动保存；未接受的段落保持原样，已决定的段落可「撤销」重算。

章节从正文标题行派生（`app/chapters.py`），草稿始终是一个 text 字段，不改数据库结构。选区与章节改动都带绝对偏移，避免同一句在多处出现时改错位置。

本地演示引擎没有语义改写能力，只做排版级改动（统一缩进、按手机阅读长度重新分段），用来保证零配置也能完整体验这套改稿流程。

### 作品工作区：章节是文件，构思与记忆是文件夹

每部草稿在磁盘上是一个工作区（默认 `data/workspace/<novel_id>/`）：

```
章节/第1章 剑起微尘.md   一章一个文件，文件名就是章节名
构思/作品大纲.md         主线、分卷、爽点节奏
构思/章节细纲.md         每章功能、冲突、信息差、断章
构思/作品风格.md         文风、视角、句式
构思/创作规则.md         本书规则（对话时自动注入，禁用词参与体检）
记忆/人设状态.md         表面/真实身份、目标、弧光
记忆/主角状态.md         地点、实力、目标、情报、伤势
记忆/配角变化.md         生死、等级、立场、最近变化
记忆/时间线.md           时间、地点、事件、影响
记忆/伏笔记录.md         埋下/计划回收/状态
……（道具、组织、地点、关系、事件）
追踪/追踪状态.json       唯一事实源：章节摘要、伏笔、时间线事件、角色快照、上下文
追踪/上下文.md           自动派生的 7 栏状态卡，续写前直接读
追踪/伏笔.md             活跃伏笔清单
追踪/角色状态.md         当前活跃角色状态快照
追踪/作者真相.md         作者掌握的全部客观事实
追踪/读者已知.md         读者已看到的信息（未揭示事件只显示状态，不剧透）
```

`追踪/追踪状态.json` 是唯一事实源，五份 `.md` 由 `app/story_state.py` 自动生成，不要手改；检查点和恢复也会一起保存/还原 `追踪/`。损坏的 JSON 会被保留为 `追踪状态.json.corrupt.bak` 并阻断写作，不会静默覆盖。

`novels.content` 只作为所有章节的拼接缓存，供检索与旧接口使用；文件是唯一事实源。导入旧稿时按标题行自动切分并落盘；没有标题的稿子写成单章，内容保持不变。

**编辑器逐文件工作**：左侧「作品文件」列出章节/构思/记忆/追踪，点开哪个文件就编辑哪个；新增章节即新建 `章节/xxx.md`。agent 的改动带文件路径，接受后写回对应文件；如果改的是没打开的文件，直接写盘并刷新列表。改稿被接受后，审阅视图里那一块就变成普通正文排版，不再有红绿高亮和按钮。

### 写作工程：双时间线、写前守卫与写后体检

长连载最容易断的是“写过什么、读者知道什么、下一章该兑现什么”。本项目把 Oh Story 的追踪机制重写为本地 Python 实现：

- **双时间线**：同一事件分别记录 `objective_fact`（作者真相）与 `reader_knowledge`（读者已知），`未揭示` 的事件在 `读者已知.md` 中只显示待揭示状态，不泄露内容。
- **写前守卫**（`story_pre_write` / 对话自动注入）：目标章缺细纲、细纲模板未填、追踪状态损坏 → 阻断；上一章尚未入账、正文在入账后被修改（hash 漂移）、到期伏笔仍未回收、活跃角色缺快照、续写状态卡里存在风险 → 提醒/建议；支持 `## 第1-3章`、`第10章-第12章` 等区间细纲。
- **写后体检**（`story_post_check`，`propose_edit` 改章时也会自动附加报告）：半截断章、引号不配对、大纲写作术语漏进正文、AI 情绪直说/套话/连接词/破折号/英文省略号、段落过于工整、重复开头、超长段落。
- **8 个专职角色**：大纲架构师、正文写手、审稿编辑、一致性检查员、人设设计师、考据研究员、书稿检索员、拆书抽取员。角色配置存放在 `agent_assets/roles/`（Markdown + frontmatter），后台可增删改查；主对话提示词注入启用角色索引，按任务用 `list_roles` / `read_role` 切换帽子。
- **审稿编辑**：专业、准确、有见识的资深责编角色。审阅中间成果（大纲/细纲/人设/开篇方案）和最终正文；先 `editor_review` 取规则底稿，再按「审稿诊断」六维结合平台/频道给三档结论（可直接发/改后发/阻断整改）、P0/P1/P2 优先级、章段证据与最小改法；默认只出意见不擅自改稿。未配置模型时，本地审稿也会输出结构化规则底稿。
- **10 份五段式题材包**：通用长篇、都市脑洞系统、传统玄幻仙侠、历史架空权谋、悬疑灵异、古言宅斗重生、豪门虐恋追妻、短篇复仇打脸、短篇悬疑反转、短篇甜宠暗恋；排纲读 1–3 节、写正文读 4–5 节，agent 通过 `list_skill_resources` / `read_skill_resource` 按需读取。
- **界面入口**：主界面「工具 → 写作工程」打开状态面板，可查看写前检查、阻断/提醒/建议、活跃伏笔与续写状态卡。

### 长稿上下文：筛选而不是全量加载

写到几百章后，记忆文件会很大，整份塞进提示词既贵又吵。`app/memory_index.py` 把构思/记忆解析成结构化记录（文件、实体、字段、章节号、原文），每次对话按当前任务筛选：

- **实体命中**：问题、选中内容、当前章标题里出现的角色/道具/组织优先
- **字段权重**：当前地点、等级、生死、立场、目标这类状态优先
- **时间衰减**：最近 8 章最高，30 章内次之，更早只作背景
- **未回收伏笔**：始终单独列出，提醒回收
- **预算**：记忆 2200 字、构思 1500 字封顶；构思只取「一句话故事 + 主线 + 当前章细纲 + 风格要点」；再带上上一章结尾 500 字
- **状态索引**：只列文件「已填写/空模板」，细节让模型用 `recall(query)` 或 `read_file` 自己取

这样写第 137 章时，上下文里是「主角当前状态 + 本章出场人物 + 未回收伏笔 + 本章细纲」，而不是十份记忆文件的全量内容。

### 写作辅助：历史、规则、@ 引用、检索、体检

- **版本历史**：`checkpoints` 表按作品存快照。agent 第一次实际改动正文前自动存一版「改稿前」；恢复任何版本前也会把当前稿存成「回滚前自动保存」，回滚本身可撤销。每本保留最近 50 版。
- **本书规则**：`novels.rules` 纯文本，一行一条。每次对话都会注入系统上下文，优先级高于一般写作习惯；`禁用词：A、B` 会被一致性检查解析。
- **@ 引用**：输入框里打 `@` 弹出选择器，可选章节或知识库卡片（桥段/故事/人设），选中后以 chip 显示并随消息发送；服务端把引用内容注入上下文（最多 3 条，单条截断）。手打 `@第3章` 也能被识别。
- **全书检索**：按章定位，返回片段与字符位置，点结果跳回正文；`Cmd/Ctrl+F` 直接打开。
- **一致性检查**：不需要模型，检查章节序号断续/重名/空章、标题格式混用、英文直引号与省略号、超长段落、本书禁用词；结果可点击定位。
- **批量替换**：改名、统一称谓、删口头禅。可选全书或指定章节，先生成逐段 diff 走「改稿审阅」，确认后才写入。
- **同步记忆**：正文改完后点「工具 → 同步记忆」，agent 会按「连续性维护」检查并更新 记忆/ 里的人物状态、时间线、伏笔等；没有变化时会明确说「记忆无需更新」。

### Skills

`skills/` 下共 15 份方法论（来源与许可说明见 `skills/SOURCES.md`）：

- **写作工程**（`skills/写作工程/`）：文件系统即记忆、写前/写后守卫、8 个专职角色、任务边界与停点、平台与男女频速查；`references/题材包/` 内置 10 份五段式题材包
- **开篇与结构**：开篇钩子（开篇七式/黄金三章/章尾八式）、大纲规划（全书-卷-章三层大纲、爽点倒推、伏笔总表）、爽点设计（三段式、打脸四拍、升级链、代价守恒）
- **正文与审稿**：文风与台词（竖屏段落、物理感知、情绪演法、语言指纹）、去AI味（三层 deslop、人味/失控感）、审稿诊断（六维留存 + 行文/设定/合规体检）、连贯性体检（八项逻辑核对）、拆文拆书（拆参考书/逆向大纲）
- **创作流程**：章节创作流程（写前上下文 → 写中控制 → 写后检查 → 记忆回写）
- **设定与连续性**：设定采集（空文件访谈协议）、构思初始化、记忆初始化、连续性维护
- **自我优化**：技能优化——用 `list_skills` / `read_skill` / `write_skill` 读改技能，写入时自动备份 `SKILL.md.bak`

2026-12-17 参考了 5 个 MIT 许可的开源网文写作 skill 项目（zenstory-ai/oh-story-claudecode、tance-mang/chinese-webnovel-skills、PenglongHuang/chinese-novelist-skill、lulong-22/novel-writer-skill、xifeng-novel/novel-doctor）进行丰富；每份技能末尾标注来源，全部按 NovelBuddy 的工作区与工具重写，未复制上游全文。

通过 `LocalSkillLoader` 注册，agent 用 `skill_viewer` 按需读取。新增技能目录下次对话自动生效，不需要重启。

### 后台管理：模型配置 / 技能 / 角色 / 工具资产管理

主界面右上角「主菜单」进入管理界面（`/admin`），左上角可「返回工作台」；主界面右上角模型状态徽标也可直接跳到模型配置。管理界面顶部是 **Agent 模型配置**，下面资产管理分区顶部有三个页签：**技能 / 角色 / 工具**，共用同一套三栏界面（列表 + 编辑器 + 资产助手）。

- **模型配置**：选择服务商预设（DeepSeek / OpenAI / 通义千问 / Kimi / 智谱 / SiliconFlow / Ollama / 自定义 / 强制离线），填写 Key、Base URL、模型名与 Temperature，保存即生效；「测试连接」发送一次最小请求验证；「清除后台配置」恢复跟随 `.env`。Key 仅保存在本机 `data/model_config.json`（`data/` 已忽略），接口只返回掩码。
- **技能**（`skills/<目录>/SKILL.md`）：列出/搜索、查看、编辑（保存前备份 `.bak`）、新建、导入（自动补/规范 frontmatter）、删除（移入 `.trash`）。
- **角色**（`agent_assets/roles/<角色>.md`）：frontmatter 含 `name/title/description/stage/order/enabled/tools/skills`，正文写职责、工作方法、输入输出与边界；支持查询、新建、编辑、删除（`.trash` 备份）。已启用角色会自动注入主 agent 提示词索引。
- **工具**（`agent_assets/tools/<tool>.md`）：内置工具由 Python 执行，后台可修改说明、启用/停用、类别与角色映射（模型看到的工具描述会更新），删除会停用并移入 `.trash`；也可新建**自定义流程工具**（`kind: prompt`），它是可复用的提示词流程模板，只能调用现有内置工具，不执行任意代码，主 agent 通过 `list_tool_defs` / `read_tool_def` 发现和按流程执行。
- **资产助手（Agent 对话）**：右侧对话面板里的 agent 拥有 `list_skills / read_skill / write_skill / create_skill / import_skill / delete_skill`、`list_roles / read_role / write_role / create_role / delete_role`、`list_tool_defs / read_tool_def / write_tool_def / create_tool_def / delete_tool_def` 工具，可按对话完成三类资产的列出、查看、优化、导入、新建与删除；写入后自动刷新左侧列表与编辑器。未配置模型时使用本地资产助手，仍支持列出/查看/删除和粘贴带 frontmatter 的卡片导入。
- **作品删除**：左侧作品/知识库条目悬停出现 `×`，确认后删除；删除草稿会同时清理磁盘上的章节/构思/记忆/追踪工作区，删除参考书会清理其卡片、拆书检查点并取消仍在运行的拆书任务。

### 空设定怎么办

新建一部书时，构思/记忆文件只有模板。agent 会先调用 `workspace_status` 判断哪些是空的，然后按「设定采集」一次问一两个问题（能选就给默认值），确认后用 `write_file` 写回，不会凭空编设定。正文写完后按「连续性维护」只更新发生变化的那几行。

### 流式事件

`/api/chat` 返回 SSE，事件类型：

- `start` / `delta` / `thinking`
- `tool`（start/end，前端显示"正在检索知识库…"）
- `refs`（引用卡片）
- `edit`（改稿提案：target、old_text、new_text、逐段 hunks）
- `error` / `notice` / `done`

---

## 目录

```
app/
  main.py       FastAPI 路由、SSE、后台拆书任务
  agent.py      AgentScope agent、两种模式、本地兜底引擎
  tools.py      agent 工具 + Toolkit 组装
  workspace.py  章节/构思/记忆/追踪 文件工作区、快照与内容缓存
  story_state.py 追踪状态 JSON、双时间线派生视图、写前守卫与写后体检
  diff.py       段落级 diff，生成逐段改稿提案
  chapters.py   从正文标题行派生章节与偏移，供工具和 UI 共用
  editops.py    批量替换（全书 / 指定章节）
  search.py     全书检索，按章定位
  lint.py       离线一致性检查与禁用词解析
  mentions.py   @ 引用解析（章节 / 知识库卡片）
  extract.py    大模型卡片抽取 + 角色标准化 + 完整性校验 + 向量去重
  extract_state.py  拆书检查点（逐章续跑、用量与签名校验）
  skills_store.py   skills/ 技能目录读写、导入、备份与删除
  agent_assets.py   角色/工具定义资产读写、校验、启停、备份与运行时目录
  tool_catalog.py   内置工具元数据与默认启用/角色映射
  review.py         审稿编辑规则底稿（中间成果与章节）与本地审稿报告
  retrieve.py   三级召回与融合
  embedding.py  语义向量 / 本地向量兜底
  taxonomy.py   爽点分类体系 + 角色词表
  textproc.py   切章、切场景、分词、向量
  db.py         SQLite schema 与访问
  seed.py       原创示例作品
  config.py     模型与路径配置
static/         单页前端（原生 JS，无构建步骤）
skills/         Agent skills
tests/          170 个测试
agent_assets/   可后台管理的专职角色（roles/）与工具定义（tools/）
```

数据默认在 `data/novelbuddy.sqlite3`（SQLite + FTS5）。

---

## API 速查

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 模型状态、知识库统计、分类体系 |
| GET/POST | `/api/novels` | 作品列表 / 新建书稿 |
| GET/PUT/DELETE | `/api/novels/{id}` | 读取 / 保存 / 删除 |
| POST | `/api/novels/{id}/indent` | 一键排版（逐文件） |
| GET | `/api/novels/{id}/files` | 工作区文件树（章节/构思/记忆/追踪） |
| GET | `/api/novels/{id}/file?path=` | 读取单个文件 |
| PUT | `/api/novels/{id}/file` | 保存文件（可带 `base` 做冲突检测） |
| POST | `/api/novels/{id}/files` | 新建文件（章节/构思/记忆） |
| DELETE | `/api/novels/{id}/file?path=` | 删除文件 |
| GET/POST | `/api/novels/{id}/checkpoints` | 版本历史：列表 / 存快照 |
| POST | `/api/novels/{id}/checkpoints/{cp}/restore` | 恢复版本（先自动存档当前稿） |
| DELETE | `/api/novels/{id}/checkpoints/{cp}` | 删除版本 |
| GET/PUT | `/api/novels/{id}/rules` | 本书写作规则 |
| POST | `/api/novels/{id}/search` | 全书检索（按当前正文内容） |
| POST | `/api/novels/{id}/lint` | 一致性检查 |
| GET | `/api/novels/{id}/story-state` | 写作工程：写前检查、追踪状态与续写状态卡 |
| POST | `/api/novels/{id}/story-check` | 写作工程：对给定章节正文做写后体检 |
| POST | `/api/novels/{id}/story-tracking` | 写作工程：更新追踪状态并刷新派生视图 |
| POST | `/api/novels/{id}/batch-replace` | 批量替换预览，返回逐段 diff |
| POST | `/api/chapters/preview` | 按正文派生章节列表 |
| POST | `/api/kb/import` | 上传 txt 导入并拆书（multipart） |
| POST | `/api/kb/import-json` | 粘贴正文导入 |
| POST | `/api/kb/{id}/extract` | 拆书 / 续跑（`use_llm`、`force=true` 从头重拆） |
| GET | `/api/jobs/{id}` | 拆书任务进度（含 `resumable`、`active`、`cancel_requested`） |
| POST | `/api/jobs/{id}/cancel` | 取消任务，保存已完成章节的检查点 |
| POST | `/api/jobs/{id}/resume` | 从检查点继续拆解 |
| GET | `/api/admin/skills` | 管理端：技能列表 |
| GET/PUT/DELETE | `/api/admin/skills/{name}` | 管理端：读取 / 保存 / 删除技能 |
| POST | `/api/admin/skills` | 管理端：新建技能 |
| POST | `/api/admin/skills/import` | 管理端：导入 SKILL.md / Markdown |
| POST | `/api/admin/skills/chat` | 管理端：技能助手 SSE 对话 |
| GET/POST | `/api/admin/agents/roles` | 管理端：角色列表 / 新建角色 |
| GET/PUT/DELETE | `/api/admin/agents/roles/{name}` | 管理端：读取 / 更新 / 删除角色 |
| GET/POST | `/api/admin/agents/tools` | 管理端：工具定义列表 / 新建自定义流程工具 |
| GET/PUT/DELETE | `/api/admin/agents/tools/{name}` | 管理端：读取 / 更新 / 删除工具定义 |
| POST | `/api/admin/agents/chat` | 管理端：资产助手 SSE 对话（技能/角色/工具） |
| GET/PUT/DELETE | `/api/admin/model` | 管理端：读取 / 保存 / 清除 Agent 模型配置 |
| POST | `/api/admin/model/test` | 管理端：测试当前模型连接 |
| GET | `/api/beats` | 检索（`q`、`kind`、`type`、`precision`、`min_intensity`、`min_quality`、`limit`） |
| GET | `/api/beats/{id}` | 卡片详情（含结构、原文/分步剧情/人设佐证） |
| POST | `/api/chat` | SSE 对话（服务端自动加载同会话历史上下文） |
| GET/DELETE | `/api/history` | 对话历史（支持 `session_id`、`novel_id`、`mode`、`limit`）/ 清空当前会话历史 |
| GET/POST/DELETE | `/api/inspirations` | 灵感本 |

---

## 测试

```bash
.venv/bin/python -m pytest -q
# 170 passed
```

覆盖：切章/切场景/分词/向量、规则抽取门控与质量过滤、三种卡片粒度、三级召回与粒度过滤、段落级 diff 与改稿提案、文件工作区与快照恢复、章节派生与增删、版本快照、全书检索、一致性检查、批量替换、@ 引用解析、技能读写与空设定检测、管理端技能 CRUD/导入/删除/对话式管理、主菜单与管理页壳、作品删除、联网搜索三个服务商的响应归一化、工具、API、SSE、多文件批量导入、拆书检查点续跑/取消/旧结果保护/模型重试/卡死任务回收、追踪状态 JSON 与双时间线视图、区间细纲解析、写前阻断/提醒与正文 hash 漂移检测、损坏追踪状态保护、写后体检（半截断章/大纲词漏入/AI 腔）、技能资源读取与路径校验、追踪接口与快照恢复、角色/工具资产 CRUD 与默认种子（含审稿编辑）、工具启停与描述覆盖、资产助手本地对话、审稿编辑规则底稿与中间成果审阅、同一会话历史自动加载与合并、模式隔离历史、清空历史、后台模型配置覆盖/清除、连接测试与模型配置页面，以及用本地假模型服务验证 AgentScope 的完整工具循环与历史消息注入（模型发起调用 → 工具执行 → 结果回传 → 最终答案）。

---

## 产品判断

- **留存来自"可复用的结构"，不是摘要。** 摘要只能看，结构能写。
- **壁垒在分类体系与召回质量，不在模型。** 模型会趋同，作者的工作流和私有拆书库不会。
- **默认离线可跑。** 作者对稿子极度敏感，本地优先能降低试用门槛；模型是增强项，不是前提。
- **商务上**：个人订阅按"拆书额度 + 深度对话"计费；团队版卖"私有知识库 + 共用爽点卡 + 审稿工作流"。

## 已知边界

- 规则抽取对纯心理描写、意识流、弱冲突章节识别偏保守；接大模型后明显改善。
- 本地哈希向量不是真语义；远程 embedding 尚未接入召回主链路。
- 暂无登录与多租户；SQLite 单机部署，适合个人/小团队。
- 导入他人作品请确保拥有使用权；仓库内示例为原创文本。
