# NovelBuddy · 网文灵感引擎

面向网文作者的工作台：**把已有作品拆成可迁移的爽点结构，再把这些结构用回自己的新书。**

左侧作品与知识库，中间是编辑器，右侧是 agent。快速模式聊写作本身，深度模式接入爽点知识库，检索真实作品的桥段结构。

---

## 为什么不是"章节摘要工具"

作者需要的不是"这一章讲了什么"，而是：

- 这段为什么爽？
- 爽感由哪几个动作完成？
- 换掉人物和世界观，这个结构还能不能用？

所以知识库的原子单位是**爽点卡**，不是章节摘要：

| 字段 | 作用 |
|---|---|
| `type` | 爽点类型（打脸 / 升级 / 身份揭露 / 绝境反杀…） |
| `title` | 具体、有画面感的短标题 |
| `summary` | 谁在什么处境下做了什么，造成什么反应 |
| `mechanism` | 爽感机制：为什么爽 |
| `template` | 可迁移模板：压制 → 反转 → 反应 |
| `excerpt` / `scene_text` | 原文出处，供核对与深读 |
| `intensity` | 强度 1–5 |
| `tags` | 类型、势力、场景等标签 |
| `position` | 在全书中的阅读进度，用于排序与节奏分析 |

---

## 三个闭环

1. **拆书**：导入 txt → 切章、切场景 → 规则引擎识别候选 →（可选）大模型精炼 → 去重、入库、建索引。
2. **检索**：三级召回，按"快 → 准 → 深"切换。
3. **迁移**：深度对话里让 agent 检索同类结构，生成大纲/桥段/台词，满意的方案存进灵感本。

---

## 快速开始

需要 Python 3.11+（推荐 3.12）与 [uv](https://docs.astral.sh/uv/)。

```bash
./run.sh
# 打开 http://127.0.0.1:8787
```

首次启动会自动创建数据库，并导入一部原创示例作品《剑起微尘》，用规则引擎拆出约 15 张爽点卡，同时生成一个空白书稿和两条灵感。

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

## 配置模型（可选）

**不配置也能用**：拆书走规则引擎，对话走本地演示引擎（规则 + 检索 + 结构化建议）。

配置任意 OpenAI 兼容端点后，拆书会自动增加大模型精炼，对话切换为 AgentScope 的 ReAct agent：

```bash
export NOVELBUDDY_API_KEY=sk-...
export NOVELBUDDY_BASE_URL=https://api.deepseek.com/v1
export NOVELBUDDY_MODEL=deepseek-chat
```

也可以直接设置各家 Key，应用会自动识别：`DEEPSEEK_API_KEY`、`DASHSCOPE_API_KEY`、`MOONSHOT_API_KEY`、`ZHIPUAI_API_KEY`、`OPENAI_API_KEY`、`SILICONFLOW_API_KEY`，以及本地 `OLLAMA_API_KEY` + base URL。

完整变量见 `.env.example`。

---

## 三级召回

| 精度 | 方法 | 典型耗时 | 适用 |
|---|---|---|---|
| P1 快召 | SQL 过滤 + 分词 LIKE（类型/强度/作品） | 毫秒 | "给我所有打脸类""强度 4 以上" |
| P2 精召 | SQLite FTS5 / BM25 + jieba 分词 + 领域同义词扩展 | 十毫秒 | "退婚打脸""拍卖会夺宝" |
| P3 深召 | 向量余弦召回 + BM25，RRF 融合，强度与来源多样性重排 | 几十毫秒 | "越阶反杀""开篇金手指"这类口语化查询 |

实现在 `app/retrieve.py`。查询会做**领域扩展**：例如"越阶反杀"会自动加入"绝境 / 底牌 / 逆转"等同义信号，避免字面不匹配。检索结果按来源作品做多样性约束，防止一本书刷屏。

> 默认向量是本地字符 n-gram 哈希向量（384 维，无需联网、确定性、零依赖）。它擅长词面相近，不擅长真正语义。`app/llm.py` 已预留远程 embedding 接口，接上 `NOVELBUDDY_EMBED_MODEL` 后可替换为真语义向量。

---

## Agent 设计

框架：**AgentScope 2.x**（`Agent` + `Toolkit` + `ReActConfig` + `LocalSkillLoader`）。

### 快速模式

写作搭档，可用工具：

- `analyze_draft`：诊断爽点密度、节奏、该补的位置
- `plot_outline`：生成分章大纲，并把知识库同类爽点作为参考嵌入
- `save_inspiration`：把方案存进灵感本
- `list_beat_types`：读取分类体系

不连接知识库，响应更轻。

### 深度模式

在快速模式之上增加：

- `search_beats(query, beat_type, precision, limit)`：三级召回
- `read_beat(beat_id)`：读取完整卡片与原文场景
- `kb_overview`：知识库规模与类型分布

系统提示要求"先检索、再建议、引用真实卡片"，并把检索结果翻译成结构建议，而不是复述摘要。检索命中会通过 SSE 的 `refs` 事件回传到前端，渲染成可点击的引用卡片。

### Skills

`skills/` 下四份方法论：开篇钩子、爽点设计、大纲规划、文风与台词。通过 `LocalSkillLoader` 注册，agent 用 `skill_viewer` 工具按需读取。

### 流式事件

`/api/chat` 返回 SSE，事件类型：

- `start` / `delta` / `thinking`
- `tool`（start/end，前端显示"正在检索知识库…"）
- `refs`（引用卡片）
- `error` / `notice` / `done`

---

## 目录

```
app/
  main.py       FastAPI 路由、SSE、后台拆书任务
  agent.py      AgentScope agent、两种模式、本地兜底引擎
  tools.py      agent 工具 + Toolkit 组装
  extract.py    规则抽取 + 大模型精炼 + 入库
  retrieve.py   三级召回与融合
  taxonomy.py   爽点分类体系（机制/模板/信号词）
  textproc.py   切章、切场景、分词、向量
  db.py         SQLite schema 与访问
  seed.py       原创示例作品
  config.py     模型与路径配置
static/         单页前端（原生 JS，无构建步骤）
skills/         Agent skills
tests/          42 个测试
```

数据默认在 `data/novelbuddy.sqlite3`（SQLite + FTS5）。

---

## API 速查

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 模型状态、知识库统计、分类体系 |
| GET/POST | `/api/novels` | 作品列表 / 新建书稿 |
| GET/PUT/DELETE | `/api/novels/{id}` | 读取 / 保存 / 删除 |
| POST | `/api/novels/{id}/indent` | 一键排版 |
| POST | `/api/kb/import` | 上传 txt 导入并拆书（multipart） |
| POST | `/api/kb/import-json` | 粘贴正文导入 |
| POST | `/api/kb/{id}/extract` | 重新拆书 |
| GET | `/api/jobs/{id}` | 拆书任务进度 |
| GET | `/api/beats` | 检索（`q`、`type`、`precision`、`min_intensity`、`limit`） |
| GET | `/api/beats/{id}` | 爽点卡详情（含原文场景） |
| POST | `/api/chat` | SSE 对话 |
| GET | `/api/history` | 对话历史 |
| GET/POST/DELETE | `/api/inspirations` | 灵感本 |

---

## 测试

```bash
.venv/bin/python -m pytest -q
# 42 passed
```

覆盖：切章/切场景/分词/向量、规则抽取门控、三级召回、工具、API、SSE、多文件批量导入，以及用一个本地假模型服务验证 AgentScope 的完整工具循环（模型发起调用 → 工具执行 → 结果回传 → 最终答案）。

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
