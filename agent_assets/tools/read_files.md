---
name: read_files
title: 批量读取工作区文件
description: 一次读取多个工作区文件或整个目录（如 构思/、记忆/），支持分页和总字数预算。
category: 工作区
kind: builtin
enabled: true
read_only: true
roles: 正文写手, 大纲架构师, 人设设计师, 考据研究员, 书稿检索员
---

# 批量读取工作区文件（read_files）

需要读 2 个及以上文件时优先用本工具：paths 用逗号/换行分隔，也可直接写目录名（如 "构思,记忆/人设状态.md"）；不要逐个调用 read_file。超出字符预算时会提示剩余文件和续读方式。
