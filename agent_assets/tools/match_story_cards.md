---
name: match_story_cards
title: 匹配故事卡
description: 核心创作流程第一步：先匹配故事卡，命中后读取故事卡并改编，再用桥段卡细化单章爽点。
category: 知识库
kind: builtin
enabled: true
read_only: true
roles: 大纲架构师, 正文写手, 拆书抽取员
---

# 匹配故事卡（match_story_cards）

规划卷/多章剧情/开书/卡文找骨架时先调用；命中后用 read_beat 读完整故事卡，再按「故事卡改编」换掉人物/世界观/事件，最后用 search_beats(kind="trope") 匹配桥段卡。
