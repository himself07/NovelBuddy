---
name: read_chapters
title: 批量读取章节
description: 一次读取多章正文（含标题行），支持序号区间、分页和总字数预算。
category: 章节
kind: builtin
enabled: true
read_only: true
roles: 正文写手, 审稿编辑, 一致性检查员, 书稿检索员
---

# 批量读取章节（read_chapters）

需要读 2 章及以上时优先用本工具：indices 支持 "0-2,5"，留空读全部章节；不要逐章循环调用 read_chapter。超出字符预算时会提示剩余章节和续读方式。
