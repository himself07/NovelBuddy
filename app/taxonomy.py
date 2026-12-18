"""爽点分类体系。

一张爽点卡的价值不在于"这段讲了什么"，而在于"它为什么爽、能不能换一套
人物和世界观复用到新书里"。因此每个类型都带有 mechanism（爽感机制）和
template（可迁移模板），抽取阶段会以它们为骨架。
"""

from __future__ import annotations

from typing import Any

# 旁观者反应是网文爽感的"确认器"，多个类型共享这组信号。
REACTION_CUES = [
    "震惊", "骇然", "怎么可能", "不可能", "脸色惨白", "面如死灰",
    "瞳孔骤缩", "瞳孔一缩", "倒吸一口凉气", "目瞪口呆", "鸦雀无声",
    "失声", "跪下", "跪地", "磕头", "颤抖", "冷汗", "难以置信",
    "哗然", "活见鬼", "头皮发麻", "噤若寒蝉", "死寂", "傻眼",
    "惊呆", "失态", "敬畏", "忌惮", "骇得", "惊骇", "愣住", "僵住",
    "脸色一变", "笑容僵", "笑意凝固", "倒吸冷气", "不敢置信",
    "变色", "血色褪", "血色全无", "踉跄", "倒退", "后退", "全场死寂",
]

# 被轻视的前置信号，打脸类必备的"压"。
SUPPRESS_CUES = [
    "嘲讽", "讥讽", "冷笑", "不屑", "废物", "蝼蚁", "也配", "找死",
    "羞辱", "轻视", "看不起", "嗤笑", "摇头", "失望", "退婚",
    "攀高枝", "乡巴佬", "穷酸", "癞蛤蟆", "不知天高地厚",
    "刻薄", "贬低", "提鞋", "下跪", "逼他", "逼她", "逼迫", "羞辱他", "羞辱她",
]

BEAT_TYPES: list[dict[str, Any]] = [
    {
        "key": "face_slap",
        "name": "打脸",
        "color": "#c0492f",
        "description": "被轻视、被羞辱之后，用实力或身份完成反转，旁观者的震惊完成爽感确认。",
        "mechanism": "先压后扬：把主角放在被看低的位置，制造情绪负债；再用超出预期的实力或信息差一次性兑付；最后由旁观者反应把爽感放大。",
        "template": "被当众看轻 → 主角隐忍或一句话回应 → 一击定胜负 → 众人失语、反派失态",
        "cues": ["打脸", "反转", "跪下", "求饶", "悔恨", "求我", "高攀", "眼瞎"],
        "default_intensity": 4,
    },
    {
        "key": "flex",
        "name": "装逼",
        "color": "#a8552c",
        "description": "主角轻描淡写地展示远超预期的能力，制造信息差爽感。",
        "mechanism": "信息差爽感：读者知道主角很强，场内人物不知道。主角越随意，反差越大，旁观者的重新估价越爽。",
        "template": "强敌或难题当前 → 主角轻描淡写出手 → 一招解决 → 全场重新估价",
        "cues": ["淡淡", "随手", "不值一提", "何足挂齿", "轻描淡写", "一招",
                 "秒杀", "碾压", "不过如此", "让三招", "蝼蚁罢了", "弹指"],
        "default_intensity": 3,
    },
    {
        "key": "level_up",
        "name": "升级突破",
        "color": "#3f6f8f",
        "description": "长期卡关后的阶段性兑现，读者获得确定性的成长回报。",
        "mechanism": "成长确定性：网文读者追的是可见的进度条。突破前把瓶颈写实、写痛，突破瞬间给出异象与跨阶收益。",
        "template": "瓶颈卡关 → 机缘或苦修 → 突破异象 → 实力跨阶打开新地图",
        "cues": ["突破", "晋级", "瓶颈", "修为", "境界", "灵力", "真气",
                 "丹田", "顿悟", "破境", "雷劫", "筑基", "金丹", "元婴",
                 "武道", "炼气", "化神"],
        "default_intensity": 3,
    },
    {
        "key": "treasure",
        "name": "夺宝机缘",
        "color": "#8a6d2f",
        "description": "发现线索、与人争夺、险中取胜，获得超出当前阶段的资源。",
        "mechanism": "稀缺资源+抢先一步：宝物把抽象的「变强」变成可看见的实物，争夺过程提供冲突，险胜提供侥幸感。",
        "template": "发现线索 → 多方争夺 → 险中取胜 → 获得越阶资源",
        "cues": ["宝物", "灵药", "传承", "功法", "秘境", "拍卖", "残图",
                 "机缘", "上古", "宝箱", "系统奖励", "签到", "灵器", "丹方"],
        "default_intensity": 3,
    },
    {
        "key": "comeback",
        "name": "绝境反杀",
        "color": "#7a2f3f",
        "description": "被逼入必死之局，亮出底牌或抓住破绽，完成局势逆转。",
        "mechanism": "极限张力：先把退路全部写死，读者进入「这次真完了」的状态，再用前文埋过的底牌翻盘，爽感来自意外与合理并存。",
        "template": "被逼入绝境 → 亮出埋过的底牌 → 局势逆转 → 敌方崩溃",
        "cues": ["绝境", "必死", "重伤", "底牌", "反杀", "翻盘", "绝地",
                 "最后一击", "拼了", "逆转", "只剩下", "退无可退"],
        "default_intensity": 4,
    },
    {
        "key": "reveal",
        "name": "身份揭露",
        "color": "#4a4a8a",
        "description": "隐藏身份被当众揭晓，关系与态度随之全面洗牌。",
        "mechanism": "认知重估：所有人的判断建立在一个错误前提上，揭晓瞬间，之前所有轻慢都变成打脸的素材。",
        "template": "身份被误认或隐藏 → 关键证据或人物出现 → 当众揭晓 → 态度全面洗牌",
        "cues": ["真实身份", "原来", "竟是", "竟然是", "揭开", "面具",
                 "真面目", "少主", "传人", "继承人", "马甲", "本座",
                 "在下", "师叔", "家主"],
        "default_intensity": 4,
    },
    {
        "key": "recruit",
        "name": "收服人心",
        "color": "#2f6f5e",
        "description": "强者或势力从敌意转为归心，主角基本盘扩张。",
        "mechanism": "势力增长的安全感：读者不仅看主角变强，还看他「身边有人」，势力扩张提供长期期待。",
        "template": "强者不服 → 被实力或人格折服 → 立誓追随 → 主角势力扩张",
        "cues": ["收服", "归顺", "臣服", "效忠", "拜师", "追随", "麾下",
                 "折服", "心悦诚服", "甘愿", "愿为", "誓死"],
        "default_intensity": 3,
    },
    {
        "key": "revenge",
        "name": "复仇雪耻",
        "color": "#8f2f2f",
        "description": "旧日血债被揭开，仇人现身，主角完成碾压式清算。",
        "mechanism": "情绪债兑现：复仇把读者对反派的恨意积累成明确账本，清算时每一句话都是利息。",
        "template": "旧日血债被揭开 → 仇人现身 → 主角碾压 → 快意与代价并置",
        "cues": ["报仇", "血债", "灭门", "仇人", "当年", "凶手", "偿命",
                 "雪耻", "恨意", "血海深仇", "报仇雪恨"],
        "default_intensity": 4,
    },
    {
        "key": "romance",
        "name": "情感升温",
        "color": "#a8486f",
        "description": "距离或误会之后，通过共患难或关键选择确认情感。",
        "mechanism": "关系进度条：与升级同构，读者追的是两人从疏到近的确定性推进，以及「只对你有例外」的独占感。",
        "template": "距离或误会 → 共患难或关键选择 → 情感确认 → 关系推进",
        "cues": ["心跳", "脸红", "喜欢", "告白", "拥抱", "亲吻", "温柔",
                 "吃醋", "暧昧", "眼神", "心动", "妻子", "道侣", "婚约"],
        "default_intensity": 2,
    },
    {
        "key": "rescue",
        "name": "护短救人",
        "color": "#b3542f",
        "description": "亲友受辱或受困，主角及时登场，以雷霆手段立威。",
        "mechanism": "安全感与护短爽：读者代入「被保护」的亲密关系，登场越晚、手段越狠，反差越强。",
        "template": "亲友受辱或受困 → 主角及时登场 → 雷霆手段 → 安全感与威慑并存",
        "cues": ["赶来", "救下", "护住", "挡在", "谁敢", "动她", "动他",
                 "雷霆", "杀意", "护短", "找死", "滚"],
        "default_intensity": 4,
    },
    {
        "key": "cheat",
        "name": "金手指",
        "color": "#5a7a2f",
        "description": "平凡处境触发异常事件，获得规则级能力，打开新玩法。",
        "mechanism": "规则外挂：给主角一个别人没有的规则，让后续所有困境都存在「降维解法」，读者获得稳定预期。",
        "template": "平凡处境 → 异常事件触发 → 获得规则级能力 → 打开新玩法",
        "cues": ["系统", "面板", "签到", "任务", "奖励", "叮", "抽奖",
                 "天赋", "觉醒", "前世", "记忆", "空间", "戒指", "老爷爷"],
        "default_intensity": 4,
    },
    {
        "key": "scheme",
        "name": "智谋布局",
        "color": "#3f5f8f",
        "description": "看似落入下风，实际早已布局，收网时对手自食其果。",
        "mechanism": "智力优越感：读者与主角共享信息差，看着对手一步步走进圈套，爽感来自「我早就知道」。",
        "template": "看似落入下风 → 揭示主角早已布局 → 收网 → 对手自食其果",
        "cues": ["布局", "棋子", "算计", "将计就计", "圈套", "诱饵",
                 "收网", "反间", "一步", "早就", "料定", "请君入瓮"],
        "default_intensity": 3,
    },
    {
        "key": "awe",
        "name": "群像震慑",
        "color": "#6f3f8f",
        "description": "一人面对众人，以气势或战绩压制全场，威名开始传播。",
        "mechanism": "集体失语的画面感：把「强」外化成全场反应，读者获得被围观的荣耀感。",
        "template": "一人面对众人 → 气势或战绩压制 → 全场失声 → 威名传播",
        "cues": ["全场", "死寂", "无人敢", "威压", "气势", "震慑",
                 "退避", "噤声", "敬畏", "不敢出声", "寂静"],
        "default_intensity": 3,
    },
    {
        "key": "hook",
        "name": "期待悬念",
        "color": "#5f6f7f",
        "description": "危机或秘密将露未露，在关键处断章，制造追读动机。",
        "mechanism": "未完成张力：把答案悬在读者眼前，用新信息改变旧判断，逼读者点下一章。",
        "template": "危机或秘密将露未露 → 关键处断章 → 制造追读动机",
        "cues": ["忽然", "就在这时", "远处", "脚步声", "信封", "电话",
                 "竟然", "似乎", "暗处", "门外", "冷笑声", "与此同时",
                 "而此刻", "不知道的是"],
        "default_intensity": 2,
    },
    {
        "key": "slice",
        "name": "日常调剂",
        "color": "#7f7a6f",
        "description": "紧张主线之间的轻松日常，用于人物关系与节奏换气。",
        "mechanism": "节奏换气：连续高潮会让读者疲劳，日常提供人物魅力和生活质感，也为下一次爆发蓄力。",
        "template": "主线暂歇 → 人物互动 → 关系或信息推进 → 为下一次爆发蓄力",
        "cues": ["吃饭", "聊天", "逛街", "玩笑", "调侃", "温馨", "日常",
                 "喝酒", "喝茶", "做饭"],
        "default_intensity": 1,
    },
]

BY_KEY: dict[str, dict[str, Any]] = {t["key"]: t for t in BEAT_TYPES}
BY_NAME: dict[str, dict[str, Any]] = {t["name"]: t for t in BEAT_TYPES}


# --------------------------------------------------------------------------
# Card granularity
# --------------------------------------------------------------------------

CARD_KINDS: list[dict[str, Any]] = [
    {
        "key": "trope",
        "name": "桥段卡",
        "color": "#c0492f",
        "description": "最小可复用的戏剧单元与情绪触发器，只在 1-3 章的局部完成一次"
                       "「蓄力—突破—释放」，解决「这一章爽不爽」。",
        "use": "写具体章节、抠爽点细节时调用",
    },
    {
        "key": "story",
        "name": "故事卡",
        "color": "#3f6f8f",
        "description": "多章剧情的叙事蓝图：起承转合有节拍、关键节点有画面、明暗双线"
                       "强挂钩、事件结束有多维影响闭环。",
        "use": "规划卷/多章大纲、设计剧情链条时调用",
    },
    {
        "key": "character",
        "name": "人设卡",
        "color": "#5a7a2f",
        "description": "不绑定具体剧情的抽象性格说明书：骨子里是什么人、遇事会怎么干，"
                       "换一个故事仍然能直接套用。",
        "use": "设计新人物、校准角色行为逻辑时调用",
    },
]

CARD_KIND_BY_KEY: dict[str, dict[str, Any]] = {k["key"]: k for k in CARD_KINDS}

# Standardized role vocabulary. Cards store roles, not real names, so a card
# from one book can be reused in another without leaking its cast.
ROLE_TOKENS: list[str] = [
    "男主", "女主", "男反", "女反", "男主父母", "女主父母",
    "配角1", "配角2", "配角3", "师父", "师兄", "师姐",
    "反派手下", "路人", "系统/金手指",
]

ROLE_GUIDE = "、".join(ROLE_TOKENS)


def resolve_role(value: str | None) -> str:
    if not value:
        return ""
    value = value.strip()
    if value in ROLE_TOKENS:
        return value
    for role in ROLE_TOKENS:
        if value == role or value.startswith(role):
            return role
    return ""


def card_kind_name(key: str) -> str:
    return CARD_KIND_BY_KEY.get(key or "", {}).get("name", key or "卡片")


def card_kind_color(key: str) -> str:
    return CARD_KIND_BY_KEY.get(key or "", {}).get("color", "#7f7a6f")


def resolve_kind(value: str | None) -> str | None:
    """Accept a key ('trope') or Chinese name ('桥段卡' / '桥段')."""
    if not value:
        return None
    value = value.strip()
    if value in CARD_KIND_BY_KEY:
        return value
    for k in CARD_KINDS:
        if value == k["name"] or value in k["name"]:
            return k["key"]
    return None

# 类型之间常一起出现，用于抽取时"组合判定"和检索时的关联推荐。
RELATED: dict[str, list[str]] = {
    "face_slap": ["awe", "flex", "reveal"],
    "flex": ["awe", "face_slap"],
    "level_up": ["treasure", "cheat"],
    "treasure": ["level_up", "scheme"],
    "comeback": ["face_slap", "reveal"],
    "reveal": ["face_slap", "awe"],
    "recruit": ["awe", "rescue"],
    "revenge": ["face_slap", "comeback"],
    "romance": ["rescue", "slice"],
    "rescue": ["awe", "revenge"],
    "cheat": ["level_up", "treasure"],
    "scheme": ["reveal", "comeback"],
    "awe": ["face_slap", "flex"],
    "hook": ["reveal", "comeback"],
    "slice": ["romance", "hook"],
}


def resolve_type(value: str | None) -> dict[str, Any] | None:
    """Accept a key ('face_slap'), Chinese name ('打脸') or a loose match."""
    if not value:
        return None
    value = value.strip()
    if value in BY_KEY:
        return BY_KEY[value]
    if value in BY_NAME:
        return BY_NAME[value]
    for t in BEAT_TYPES:
        if value in t["name"] or t["name"] in value:
            return t
    return None


def type_names() -> str:
    return "、".join(t["name"] for t in BEAT_TYPES)


def prompt_catalog() -> str:
    lines = []
    for t in BEAT_TYPES:
        lines.append(
            f"- {t['name']}（{t['key']}）：{t['description']} "
            f"爽感机制：{t['mechanism']}"
        )
    return "\n".join(lines)


def type_color(key: str) -> str:
    return BY_KEY.get(key, {}).get("color", "#7f7a6f")


def type_name(key: str) -> str:
    return BY_KEY.get(key, {}).get("name", key)
