---
name: read_beats
title: 批量读取卡片详情
description: 一次读取多张桥段卡/故事卡/人设卡的完整内容，节省工具调用轮次。
category: 知识库
kind: builtin
enabled: true
read_only: true
roles: 大纲架构师, 正文写手, 拆书抽取员
---

# 批量读取卡片详情（read_beats）

命中多张卡时一次传入多个 beat_id（逗号或换行分隔），不要逐张调用 read_beat；超出预算会提示剩余卡片。
