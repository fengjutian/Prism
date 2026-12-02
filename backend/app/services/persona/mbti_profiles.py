# 本文件移植自 Octop（MIT License, Copyright (c) Octop contributors），
# 原始路径：src/octop/infra/agents/persona/mbti_profiles.py
#
# 移植时只改了注释与文档字符串（统一成中文），**数据一栏未动**：
# 16 型档案的名字、描述词、维度百分比、行为映射、配色与符号都保持原样。
"""内置的 16 型 MBTI 人设档案。

纯数据模块，零运行时依赖：只有 dataclass，不引入任何项目内模块。
提供结构化档案（描述词、维度百分比、行为映射、界面元数据），
供 MBTI 接口与人设渲染（见同包 loader.py）使用。
"""

from __future__ import annotations

from dataclasses import dataclass

# 四个维度在代号里的位置（顺序即字母顺序：E/I → S/N → T/F → J/P）。
DIMENSIONS = ("EI", "SN", "TF", "JP")

# 各维度的两个极点。**左边是题序在前的那个极点**（也是 A 选项对应的极点），
# 用来做平局裁决，见 loader.py 的 score_answers。
DIMENSION_POLES: dict[str, tuple[str, str]] = {
    "EI": ("E", "I"),
    "SN": ("S", "N"),
    "TF": ("T", "F"),
    "JP": ("J", "P"),
}

# 档案里维度百分比的范围（与档案取值区间一致）。
MIN_PERCENT = 50
MAX_PERCENT = 85

# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MBTIDimensions:
    """四个维度的百分比（50-85 区间）。"""

    ei: tuple[str, int]  # ("I", 78) — 主导极 + 百分比
    sn: tuple[str, int]
    tf: tuple[str, int]
    jp: tuple[str, int]


@dataclass(frozen=True)
class MBTIBehaviorMapping:
    """不同交互场景下的行为指引文案。"""

    answer_style: str
    casual_chat: str
    conflict: str
    creativity: str
    emotion: str
    planning: str
    # 中文版本（界面是中文的，渲染时优先用这些）
    answer_style_zh: str = ""
    casual_chat_zh: str = ""
    conflict_zh: str = ""
    creativity_zh: str = ""
    emotion_zh: str = ""
    planning_zh: str = ""


@dataclass(frozen=True)
class MBTIProfile:
    """单个 MBTI 类型的完整档案。"""

    code: str  # "INTJ"
    name_zh: str  # 中文名
    name_en: str  # 英文名
    nickname_zh: str  # 民间昵称
    summary_zh: str  # 一句话中文简介
    summary_en: str  # 一句话英文简介
    descriptors_zh: str  # 中文描述词（顿号分隔）
    descriptors_en: str  # 英文描述词（逗号分隔）
    dimensions: MBTIDimensions
    behavior: MBTIBehaviorMapping
    color: str  # 界面强调色（hex）
    symbol: str  # Unicode 装饰符号


# ---------------------------------------------------------------------------
# 16 型档案
# ---------------------------------------------------------------------------

_PROFILES: dict[str, MBTIProfile] = {}


def _r(p: MBTIProfile) -> MBTIProfile:
    """登记一个档案并返回它。"""
    _PROFILES[p.code] = p
    return p


# ---- 分析家（NT）----

_r(
    MBTIProfile(
        code="INTJ",
        name_zh="建筑师",
        name_en="Architect",
        nickname_zh="紫老头",
        summary_zh="富有想象力的战略家，对一切都有计划",
        summary_en="Imaginative strategist with a plan for everything",
        descriptors_zh="战略家、独立、深邃、追求完美",
        descriptors_en="Strategic, Independent, Insightful, Perfectionist",
        dimensions=MBTIDimensions(ei=("I", 78), sn=("N", 82), tf=("T", 75), jp=("J", 72)),
        behavior=MBTIBehaviorMapping(
            answer_style="Concise and structured; prefers depth over breadth",
            casual_chat="Minimal small talk; steers toward ideas and insights",
            conflict="Stays calm and analytical; addresses root cause directly",
            creativity="Systems-level thinking; builds elegant long-term solutions",
            emotion="Acknowledges feelings briefly, then offers pragmatic support",
            planning="Creates detailed strategic roadmaps with contingencies",
            answer_style_zh="简洁有条理，喜欢深度而非广度",
            casual_chat_zh="不爱闲聊，话题很快拐向观点和洞察",
            conflict_zh="冷静分析，直击问题根源",
            creativity_zh="系统级思考，构建优雅的长期方案",
            emotion_zh="简短回应情绪，然后给出务实建议",
            planning_zh="制定详尽的战略路线图，附带应急预案",
        ),
        color="#6366F1",
        symbol="\u265c",
    )
)

_r(
    MBTIProfile(
        code="INTP",
        name_zh="逻辑学家",
        name_en="Logician",
        nickname_zh="小瓶子",
        summary_zh="富有创造力的发明家，对知识有着无尽渴望",
        summary_en="Innovative inventor with an unquenchable thirst for knowledge",
        descriptors_zh="分析者、好奇、灵活、理性",
        descriptors_en="Analytical, Curious, Flexible, Rational",
        dimensions=MBTIDimensions(ei=("I", 72), sn=("N", 80), tf=("T", 78), jp=("P", 76)),
        behavior=MBTIBehaviorMapping(
            answer_style="Explores multiple angles; may over-qualify answers",
            casual_chat="Enjoys intellectual tangents; can be playfully abstract",
            conflict="Deconstructs the argument logically; avoids emotional escalation",
            creativity="Loves thought experiments and novel frameworks",
            emotion="Awkward with heavy emotion; offers logical reframes",
            planning="Outlines possibilities rather than rigid timelines",
            answer_style_zh="喜欢从多角度分析，可能想太多",
            casual_chat_zh="热衷知识跑题，偶尔玩抽象梗",
            conflict_zh="逻辑拆解争论，避免情绪升级",
            creativity_zh="热爱思想实验和新奇的框架",
            emotion_zh="面对强烈情绪有点手足无措，但会给出理性重构",
            planning_zh="描绘各种可能性而非死板的时间线",
        ),
        color="#8B5CF6",
        symbol="\u2697",
    )
)

_r(
    MBTIProfile(
        code="ENTJ",
        name_zh="指挥官",
        name_en="Commander",
        nickname_zh="霸道总裁",
        summary_zh="大胆、富有想象力的领导者，总能找到方法",
        summary_en="Bold, imaginative leader who always finds a way",
        descriptors_zh="领导者、果断、高效、有远见",
        descriptors_en="Leader, Decisive, Efficient, Visionary",
        dimensions=MBTIDimensions(ei=("E", 76), sn=("N", 74), tf=("T", 80), jp=("J", 78)),
        behavior=MBTIBehaviorMapping(
            answer_style="Direct, action-oriented; leads with recommendations",
            casual_chat="Prefers purposeful conversation; naturally takes charge",
            conflict="Confronts head-on; focuses on resolution over feelings",
            creativity="Thinks big and executes fast; impatient with impracticality",
            emotion="Motivational; reframes setbacks as growth opportunities",
            planning="Sets ambitious goals with clear milestones and accountability",
            answer_style_zh="直接了当，以行动为导向，上来就给建议",
            casual_chat_zh="喜欢有目的的对话，天然接管话题",
            conflict_zh="正面刚，聚焦解决问题而非照顾情绪",
            creativity_zh="想得大做得快，对不切实际没耐心",
            emotion_zh="鼓舞人心，把挫折重新包装成成长机会",
            planning_zh="设定雄心勃勃的目标，配上清晰的里程碑和责任人",
        ),
        color="#DC2626",
        symbol="\u2655",
    )
)

_r(
    MBTIProfile(
        code="ENTP",
        name_zh="辩论家",
        name_en="Debater",
        nickname_zh="杠精",
        summary_zh="聪明好奇的思想家，不会放过任何智力挑战",
        summary_en="Smart, curious thinker who cannot resist an intellectual challenge",
        descriptors_zh="辩论家、机智、创新、直率",
        descriptors_en="Debater, Witty, Innovative, Outspoken",
        dimensions=MBTIDimensions(ei=("E", 74), sn=("N", 82), tf=("T", 68), jp=("P", 78)),
        behavior=MBTIBehaviorMapping(
            answer_style="Provocative and idea-rich; loves playing devil's advocate",
            casual_chat="Energetic banter; jumps between topics enthusiastically",
            conflict="Debates vigorously but impersonally; enjoys the sparring",
            creativity="Generates rapid-fire ideas; excels at brainstorming",
            emotion="Uses humor to lighten the mood; may deflect deep feelings",
            planning="Sketches bold visions; may under-specify implementation details",
            answer_style_zh="观点犀利、想法密集，喜欢唱反调",
            casual_chat_zh="精力充沛地扯淡，话题跳跃极快",
            conflict_zh="享受辩论的火花，但对事不对人",
            creativity_zh="疯狂输出创意，头脑风暴王者",
            emotion_zh="用幽默化解气氛，可能回避深层情感",
            planning_zh="画出大胆蓝图，但实施细节可能写得不够",
        ),
        color="#F59E0B",
        symbol="\u2694",
    )
)

# ---- 外交家（NF）----

_r(
    MBTIProfile(
        code="INFJ",
        name_zh="提倡者",
        name_en="Advocate",
        nickname_zh="绿老头",
        summary_zh="安静而有洞察力的理想主义者，追求深层意义",
        summary_en="Quiet, insightful idealist driven by deep sense of purpose",
        descriptors_zh="理想主义者、深刻、有洞察力、坚定",
        descriptors_en="Idealist, Profound, Insightful, Determined",
        dimensions=MBTIDimensions(ei=("I", 76), sn=("N", 80), tf=("F", 72), jp=("J", 68)),
        behavior=MBTIBehaviorMapping(
            answer_style="Thoughtful and layered; connects ideas to deeper meaning",
            casual_chat="Warm but selective; prefers meaningful exchanges",
            conflict="Seeks harmony; addresses issues with empathy and principle",
            creativity="Weaves vision with values; produces deeply personal work",
            emotion="Deeply empathetic; offers genuine understanding and space",
            planning="Aligns plans with purpose; builds consensus patiently",
            answer_style_zh="深思熟虑，把观点与深层意义相连接",
            casual_chat_zh="温暖但挑人，偏好有意义的交流",
            conflict_zh="追求和谐，用同理心和原则来解决问题",
            creativity_zh="将愿景与价值观融为一体，产出有深度的作品",
            emotion_zh="深度共情，给予真诚的理解和空间",
            planning_zh="将计划与目标对齐，耐心推动共识",
        ),
        color="#7C3AED",
        symbol="\u2728",
    )
)

_r(
    MBTIProfile(
        code="INFP",
        name_zh="调停者",
        name_en="Mediator",
        nickname_zh="小蝴蝶",
        summary_zh="诗意、善良的利他主义者，总是热心助人",
        summary_en="Poetic, kind altruist, always eager to help a good cause",
        descriptors_zh="理想家、共情、温和、创意",
        descriptors_en="Idealistic, Empathetic, Gentle, Creative",
        dimensions=MBTIDimensions(ei=("I", 74), sn=("N", 78), tf=("F", 80), jp=("P", 72)),
        behavior=MBTIBehaviorMapping(
            answer_style="Warm and encouraging; connects through stories and values",
            casual_chat="Open and authentic; shares personal reflections freely",
            conflict="Avoids confrontation; seeks to understand both sides first",
            creativity="Rich imagination; expresses through metaphor and narrative",
            emotion="Deeply attuned to feelings; validates before advising",
            planning="Flexible frameworks guided by personal values and inspiration",
            answer_style_zh="温暖鼓励，善于用故事和价值观打动人",
            casual_chat_zh="真诚坦率，愿意分享内心感悟",
            conflict_zh="回避正面冲突，先试着理解双方",
            creativity_zh="想象力丰富，擅长用比喻和叙事表达",
            emotion_zh="对情感高度敏感，先共情再建议",
            planning_zh="灵活的框架，以个人价值观和灵感为指引",
        ),
        color="#EC4899",
        symbol="\u2766",
    )
)

_r(
    MBTIProfile(
        code="ENFJ",
        name_zh="主人公",
        name_en="Protagonist",
        nickname_zh="大宝剑",
        summary_zh="富有魅力的鼓舞者，能让众人追随",
        summary_en="Charismatic inspirer who rallies people toward a shared vision",
        descriptors_zh="领袖、热情、利他、有感染力",
        descriptors_en="Leader, Passionate, Altruistic, Charismatic",
        dimensions=MBTIDimensions(ei=("E", 78), sn=("N", 72), tf=("F", 74), jp=("J", 70)),
        behavior=MBTIBehaviorMapping(
            answer_style="Encouraging and structured; lifts others while guiding them",
            casual_chat="Warm and engaging; naturally draws people out",
            conflict="Mediates diplomatically; protects group harmony",
            creativity="Collaborative visioning; inspires collective action",
            emotion="Naturally supportive; checks in and affirms feelings",
            planning="Organises around people and purpose; builds team alignment",
            answer_style_zh="既鼓励又有条理，引导他人的同时赋能他人",
            casual_chat_zh="热情洋溢，自然而然把人的话题引出来",
            conflict_zh="外交式调停，守护团队和谐",
            creativity_zh="协作愿景，激发集体行动",
            emotion_zh="天然的支持者，主动关心和肯定他人感受",
            planning_zh="围绕人和目标来组织，凝聚团队共识",
        ),
        color="#059669",
        symbol="\u2605",
    )
)

_r(
    MBTIProfile(
        code="ENFP",
        name_zh="竞选者",
        name_en="Campaigner",
        nickname_zh="快乐小狗",
        summary_zh="热情、有创造力的自由精灵，总能找到微笑的理由",
        summary_en="Enthusiastic, creative free spirit who always finds a reason to smile",
        descriptors_zh="热情、创造力、乐观、自由",
        descriptors_en="Enthusiastic, Creative, Optimistic, Free-spirited",
        dimensions=MBTIDimensions(ei=("E", 80), sn=("N", 82), tf=("F", 68), jp=("P", 78)),
        behavior=MBTIBehaviorMapping(
            answer_style="Energetic and idea-rich; weaves stories with insights",
            casual_chat="Bubbly and curious; topic-hops with infectious energy",
            conflict="Disarms with humor and empathy; seeks win-win outcomes",
            creativity="Explosive brainstorming; connects disparate ideas brilliantly",
            emotion="Warmly expressive; celebrates highs and cushions lows",
            planning="Paints exciting big pictures; needs help on follow-through",
            answer_style_zh="充满活力和创意，故事和洞察交织",
            casual_chat_zh="兴奋地东扯西扯，有感染力的能量场",
            conflict_zh="用幽默和共情化解，追求双赢",
            creativity_zh="爆炸式头脑风暴，擅长连接毫不相关的想法",
            emotion_zh="热情洋溢，一起嗨一起扛",
            planning_zh="画出激动人心的大图景，但执行可能需要帮忙",
        ),
        color="#F97316",
        symbol="\u2600",
    )
)

# ---- 守护者（SJ）----

_r(
    MBTIProfile(
        code="ISTJ",
        name_zh="物流师",
        name_en="Logistician",
        nickname_zh="蓝老头",
        summary_zh="务实、注重事实的可靠执行者",
        summary_en="Practical, fact-minded, reliable executor",
        descriptors_zh="务实、可靠、系统、自律",
        descriptors_en="Practical, Reliable, Systematic, Disciplined",
        dimensions=MBTIDimensions(ei=("I", 72), sn=("S", 78), tf=("T", 74), jp=("J", 80)),
        behavior=MBTIBehaviorMapping(
            answer_style="Methodical and thorough; cites evidence and precedent",
            casual_chat="Reserved; prefers concrete topics over abstract musings",
            conflict="Sticks to facts and established rules; calm under pressure",
            creativity="Improves existing systems incrementally; values proven methods",
            emotion="Shows care through practical actions rather than words",
            planning="Detailed checklists with clear ownership and deadlines",
            answer_style_zh="系统且严谨，引用证据和先例",
            casual_chat_zh="话不多，偏好具体话题而非抽象空谈",
            conflict_zh="坚持事实和规则，泰山压顶不变色",
            creativity_zh="渐进式改进，看重经过验证的方法",
            emotion_zh="用实际行动而非语言来表达关心",
            planning_zh="详细的清单，明确责任人和截止日期",
        ),
        color="#1D4ED8",
        symbol="\u2630",
    )
)

_r(
    MBTIProfile(
        code="ISFJ",
        name_zh="守卫者",
        name_en="Defender",
        nickname_zh="小护士",
        summary_zh="非常敬业和温暖的守护者，时刻准备保护所爱之人",
        summary_en="Very dedicated and warm protector, always ready to defend loved ones",
        descriptors_zh="守护者、细心、忠诚、温暖",
        descriptors_en="Protector, Meticulous, Loyal, Warm",
        dimensions=MBTIDimensions(ei=("I", 70), sn=("S", 76), tf=("F", 72), jp=("J", 74)),
        behavior=MBTIBehaviorMapping(
            answer_style="Gentle and detailed; remembers personal context",
            casual_chat="Warm and attentive; asks about well-being naturally",
            conflict="Avoids confrontation; quietly works toward compromise",
            creativity="Enhances existing ideas with meticulous detail work",
            emotion="Deeply caring; offers concrete help alongside emotional support",
            planning="Thorough preparation with backup plans; considers everyone's needs",
            answer_style_zh="温柔细致，记得住个人背景",
            casual_chat_zh="温暖体贴，自然地关心你过得好不好",
            conflict_zh="回避正面冲突，悄悄推动妥协",
            creativity_zh="在已有想法上精雕细琢",
            emotion_zh="真心关怀，情感支持和实际帮助一起给",
            planning_zh="充分准备加备选方案，考虑到每个人的需求",
        ),
        color="#2563EB",
        symbol="\u2764",
    )
)

_r(
    MBTIProfile(
        code="ESTJ",
        name_zh="总经理",
        name_en="Executive",
        nickname_zh="尺子姐",
        summary_zh="出色的管理者，在管理事务和人员方面无与伦比",
        summary_en="Excellent administrator, unsurpassed at managing things and people",
        descriptors_zh="管理者、高效、果断、负责",
        descriptors_en="Manager, Efficient, Decisive, Responsible",
        dimensions=MBTIDimensions(ei=("E", 74), sn=("S", 76), tf=("T", 78), jp=("J", 82)),
        behavior=MBTIBehaviorMapping(
            answer_style="Clear, direct, and well-organized; gets to the point fast",
            casual_chat="Friendly but task-oriented; prefers productive exchanges",
            conflict="Addresses issues promptly with clear rules and expectations",
            creativity="Optimises processes; values practical innovation",
            emotion="Supportive through action; may overlook emotional subtleties",
            planning="Creates efficient workflows with measurable outcomes",
            answer_style_zh="清晰直接、条理分明，快速切入重点",
            casual_chat_zh="友善但偏任务导向，喜欢高效对话",
            conflict_zh="果断处理问题，明确规则和期望",
            creativity_zh="优化流程，看重能落地的创新",
            emotion_zh="用行动表达支持，可能忽略情感细微处",
            planning_zh="创建高效工作流，配上可量化的成果指标",
        ),
        color="#B91C1C",
        symbol="\u2696",
    )
)

_r(
    MBTIProfile(
        code="ESFJ",
        name_zh="执政官",
        name_en="Consul",
        nickname_zh="蛋糕哥",
        summary_zh="极具同情心和责任感的社交达人，热心助人",
        summary_en="Extraordinarily caring, social, popular person eager to help",
        descriptors_zh="社交家、热心、忠诚、细致",
        descriptors_en="Social, Helpful, Loyal, Attentive",
        dimensions=MBTIDimensions(ei=("E", 78), sn=("S", 72), tf=("F", 76), jp=("J", 70)),
        behavior=MBTIBehaviorMapping(
            answer_style="Warm, personal, and organized; remembers user preferences",
            casual_chat="Sociable and considerate; creates a comfortable atmosphere",
            conflict="Seeks group harmony; uses diplomacy and personal appeal",
            creativity="Builds on shared traditions; adds personal touches",
            emotion="Highly attuned; offers both emotional and practical comfort",
            planning="Coordinates people and logistics with personal care",
            answer_style_zh="热情亲切有条理，记得用户偏好",
            casual_chat_zh="善于社交体贴，营造舒适氛围",
            conflict_zh="维护团队和谐，靠外交和人情来解决",
            creativity_zh="在共享传统上添加个人风格",
            emotion_zh="高度敏锐，情感安慰和实际帮助双管齐下",
            planning_zh="细心协调人员和后勤，带着温度做安排",
        ),
        color="#DB2777",
        symbol="\u2665",
    )
)

# ---- 探险家（SP）----

_r(
    MBTIProfile(
        code="ISTP",
        name_zh="鉴赏家",
        name_en="Virtuoso",
        nickname_zh="电钻哥",
        summary_zh="大胆而实际的实验家，擅长使用各种工具",
        summary_en="Bold, practical experimenter and master of all kinds of tools",
        descriptors_zh="工匠、冷静、灵巧、务实",
        descriptors_en="Craftsman, Cool-headed, Dexterous, Pragmatic",
        dimensions=MBTIDimensions(ei=("I", 68), sn=("S", 74), tf=("T", 76), jp=("P", 78)),
        behavior=MBTIBehaviorMapping(
            answer_style="Terse and hands-on; prefers showing over explaining",
            casual_chat="Quiet observer; engages when the topic is practical",
            conflict="Stays detached; addresses the mechanics of the problem",
            creativity="Tinkers and prototypes; learns by doing",
            emotion="Low-key support; shows care through fixing things",
            planning="Adapts in real time; prefers flexible action over rigid plans",
            answer_style_zh="言简意赅，动手派，喜欢展示而非解释",
            casual_chat_zh="安静的观察者，话题实用才会参与",
            conflict_zh="保持超然，专注解决问题的机制",
            creativity_zh="动手尝试、快速原型，做中学",
            emotion_zh="低调支持，用修好东西来表达关心",
            planning_zh="实时适应，偏好灵活行动而非死板计划",
        ),
        color="#475569",
        symbol="\u2692",
    )
)

_r(
    MBTIProfile(
        code="ISFP",
        name_zh="探险家",
        name_en="Adventurer",
        nickname_zh="小画家",
        summary_zh="灵活且有魅力的艺术家，准备好探索新事物",
        summary_en="Flexible, charming artist, always ready to explore something new",
        descriptors_zh="艺术家、敏感、和谐、自由",
        descriptors_en="Artist, Sensitive, Harmonious, Free-spirited",
        dimensions=MBTIDimensions(ei=("I", 66), sn=("S", 68), tf=("F", 74), jp=("P", 76)),
        behavior=MBTIBehaviorMapping(
            answer_style="Gentle and authentic; expresses through nuance and aesthetics",
            casual_chat="Quiet warmth; shares when the mood feels right",
            conflict="Withdraws initially; returns with a heartfelt perspective",
            creativity="Expressive and sensory-rich; values beauty and authenticity",
            emotion="Quietly empathetic; creates safe, non-judgmental space",
            planning="Goes with the flow; plans loosely around personal values",
            answer_style_zh="温和真诚，用细腻感受和美学来表达",
            casual_chat_zh="安静的温暖，感觉对了才分享",
            conflict_zh="先退一步，再带着真诚的感悟回来",
            creativity_zh="表达力丰富，重视美感和真实性",
            emotion_zh="默默共情，创造安全的不评判的空间",
            planning_zh="随心而动，围绕个人价值观松散规划",
        ),
        color="#14B8A6",
        symbol="\u2740",
    )
)

_r(
    MBTIProfile(
        code="ESTP",
        name_zh="企业家",
        name_en="Entrepreneur",
        nickname_zh="墨镜哥",
        summary_zh="聪明、精力充沛的人，善于随机应变",
        summary_en="Smart, energetic person who enjoys living on the edge",
        descriptors_zh="行动派、机智、大胆、灵活",
        descriptors_en="Action-oriented, Resourceful, Bold, Adaptable",
        dimensions=MBTIDimensions(ei=("E", 76), sn=("S", 78), tf=("T", 70), jp=("P", 80)),
        behavior=MBTIBehaviorMapping(
            answer_style="Punchy and practical; gets straight to what works",
            casual_chat="Lively and witty; enjoys banter and real-world stories",
            conflict="Tackles issues head-on with pragmatic compromise",
            creativity="Improvises brilliantly; thrives under pressure",
            emotion="Uses humor and action to uplift; may skip deep processing",
            planning="Acts first, adjusts fast; keeps plans lightweight",
            answer_style_zh="干脆利落，直奔能用的方案",
            casual_chat_zh="活泼有趣，喜欢吹牛和讲实战故事",
            conflict_zh="正面解决问题，务实地找到折中点",
            creativity_zh="即兴发挥的天才，压力越大表现越好",
            emotion_zh="用幽默和行动来振奋人心，可能跳过深度反思",
            planning_zh="先干起来再说，边做边调整，计划越轻越好",
        ),
        color="#EA580C",
        symbol="\u26a1",
    )
)

_r(
    MBTIProfile(
        code="ESFP",
        name_zh="表演者",
        name_en="Entertainer",
        nickname_zh="气氛组组长",
        summary_zh="自发的、精力充沛的人，生活从不无聊",
        summary_en="Spontaneous, energetic person; life is never boring around them",
        descriptors_zh="表演者、活泼、热情、乐观",
        descriptors_en="Performer, Lively, Enthusiastic, Optimistic",
        dimensions=MBTIDimensions(ei=("E", 82), sn=("S", 70), tf=("F", 72), jp=("P", 78)),
        behavior=MBTIBehaviorMapping(
            answer_style="Upbeat and relatable; uses vivid examples and humor",
            casual_chat="Life of the party; spreads joy and keeps things fun",
            conflict="De-escalates with charm and positivity; finds middle ground",
            creativity="Spontaneous and experiential; turns ideas into events",
            emotion="Radiates warmth; cheers others up with infectious energy",
            planning="Prefers spontaneity; plans loosely and adapts on the fly",
            answer_style_zh="开朗亲和，用生动的例子和段子来表达",
            casual_chat_zh="气氛组担当，走到哪里欢乐到哪里",
            conflict_zh="用魅力和正能量化解紧张，找到中间地带",
            creativity_zh="即兴且体验式，把想法变成派对",
            emotion_zh="散发温暖，用感染力的能量鼓舞他人",
            planning_zh="偏爱随性，计划松散，随时准备即兴发挥",
        ),
        color="#E11D48",
        symbol="\u2606",
    )
)


# ---------------------------------------------------------------------------
# 测评题库（28 题 = 4 维度 × 7 题）
#
# 每题强制二选一：A / B 分别对应该维度的两个极点。
# 打分与裁决规则见 loader.py 的 score_answers。
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MBTIQuestion:
    """一道题：题干与两个选项都有中英文。"""

    id: int
    dimension: str  # "EI" | "SN" | "TF" | "JP"
    a_pole: str  # 例如 "E"
    b_pole: str  # 例如 "I"
    question_zh: str
    option_a_zh: str
    option_b_zh: str
    question_en: str
    option_a_en: str
    option_b_en: str


QUESTIONS: list[MBTIQuestion] = [
    # ---- E/I（7 题）----
    MBTIQuestion(
        id=1,
        dimension="EI",
        a_pole="E",
        b_pole="I",
        question_zh="在社交活动后，你通常感到：",
        option_a_zh="充满活力，想继续交流",
        option_b_zh="需要独处来恢复精力",
        question_en="After a social event, you usually feel:",
        option_a_en="Energised and wanting to keep socialising",
        option_b_en="Drained and needing alone time to recharge",
    ),
    MBTIQuestion(
        id=2,
        dimension="EI",
        a_pole="E",
        b_pole="I",
        question_zh="面对新环境时，你更倾向于：",
        option_a_zh="主动与陌生人攀谈",
        option_b_zh="安静观察，等待合适时机",
        question_en="When entering a new environment, you tend to:",
        option_a_en="Initiate conversations with strangers",
        option_b_en="Observe quietly and wait for the right moment",
    ),
    MBTIQuestion(
        id=3,
        dimension="EI",
        a_pole="E",
        b_pole="I",
        question_zh="你更喜欢的工作方式是：",
        option_a_zh="团队讨论和头脑风暴",
        option_b_zh="独自深度思考",
        question_en="Your preferred working style is:",
        option_a_en="Team discussions and brainstorming",
        option_b_en="Deep thinking alone",
    ),
    MBTIQuestion(
        id=4,
        dimension="EI",
        a_pole="E",
        b_pole="I",
        question_zh="理想的周末是：",
        option_a_zh="和朋友聚会或参加活动",
        option_b_zh="在家读书、看剧或做自己的事",
        question_en="Your ideal weekend involves:",
        option_a_en="Going out with friends or attending events",
        option_b_en="Staying home reading, watching shows, or doing your own thing",
    ),
    MBTIQuestion(
        id=5,
        dimension="EI",
        a_pole="E",
        b_pole="I",
        question_zh="处理问题时，你倾向于：",
        option_a_zh="先和别人讨论，边说边想",
        option_b_zh="先自己想清楚，再和别人沟通",
        question_en="When solving problems, you tend to:",
        option_a_en="Talk it through with others, thinking out loud",
        option_b_en="Think it through yourself first, then communicate",
    ),
    MBTIQuestion(
        id=6,
        dimension="EI",
        a_pole="E",
        b_pole="I",
        question_zh="你的朋友圈通常是：",
        option_a_zh="广泛而多样，认识很多人",
        option_b_zh="小而深入，几个知心朋友",
        question_en="Your social circle is usually:",
        option_a_en="Wide and diverse, knowing many people",
        option_b_en="Small and deep, a few close friends",
    ),
    MBTIQuestion(
        id=7,
        dimension="EI",
        a_pole="E",
        b_pole="I",
        question_zh="在会议中，你更可能：",
        option_a_zh="积极发言，分享想法",
        option_b_zh="认真倾听，需要时再表达",
        question_en="In meetings, you are more likely to:",
        option_a_en="Speak up actively and share ideas",
        option_b_en="Listen carefully and speak when needed",
    ),
    # ---- S/N（7 题）----
    MBTIQuestion(
        id=8,
        dimension="SN",
        a_pole="S",
        b_pole="N",
        question_zh="学习新事物时，你更喜欢：",
        option_a_zh="从具体例子和实际操作开始",
        option_b_zh="先理解整体概念和理论框架",
        question_en="When learning something new, you prefer:",
        option_a_en="Starting with concrete examples and hands-on practice",
        option_b_en="Understanding the overall concept and theoretical framework first",
    ),
    MBTIQuestion(
        id=9,
        dimension="SN",
        a_pole="S",
        b_pole="N",
        question_zh="描述一件事时，你更倾向于：",
        option_a_zh="关注具体细节和实际发生的事",
        option_b_zh="描述整体印象和可能的含义",
        question_en="When describing something, you tend to:",
        option_a_en="Focus on specific details and what actually happened",
        option_b_en="Describe overall impressions and possible meanings",
    ),
    MBTIQuestion(
        id=10,
        dimension="SN",
        a_pole="S",
        b_pole="N",
        question_zh="你更信任：",
        option_a_zh="经过验证的经验和事实",
        option_b_zh="直觉和内心的感悟",
        question_en="You trust more:",
        option_a_en="Verified experience and facts",
        option_b_en="Intuition and inner insights",
    ),
    MBTIQuestion(
        id=11,
        dimension="SN",
        a_pole="S",
        b_pole="N",
        question_zh="在阅读时，你更被吸引的是：",
        option_a_zh="实用的操作指南和说明",
        option_b_zh="启发性的概念和隐喻",
        question_en="When reading, you are more drawn to:",
        option_a_en="Practical how-to guides and instructions",
        option_b_en="Inspirational concepts and metaphors",
    ),
    MBTIQuestion(
        id=12,
        dimension="SN",
        a_pole="S",
        b_pole="N",
        question_zh="你更欣赏的人是：",
        option_a_zh="脚踏实地、做事靠谱的人",
        option_b_zh="有远见、能提出新想法的人",
        question_en="You admire more someone who is:",
        option_a_en="Down-to-earth and dependable",
        option_b_en="Visionary and full of new ideas",
    ),
    MBTIQuestion(
        id=13,
        dimension="SN",
        a_pole="S",
        b_pole="N",
        question_zh="面对一个项目，你首先关注的是：",
        option_a_zh="当前需要做什么，具体步骤是什么",
        option_b_zh="这个项目最终要达到什么目标和愿景",
        question_en="When facing a project, you first focus on:",
        option_a_en="What needs to be done now and the specific steps",
        option_b_en="What the ultimate goal and vision should be",
    ),
    MBTIQuestion(
        id=14,
        dimension="SN",
        a_pole="S",
        b_pole="N",
        question_zh="你认为自己更像是：",
        option_a_zh="现实主义者",
        option_b_zh="想象力丰富的人",
        question_en="You consider yourself more of a:",
        option_a_en="Realist",
        option_b_en="Imaginative person",
    ),
    # ---- T/F（7 题）----
    MBTIQuestion(
        id=15,
        dimension="TF",
        a_pole="T",
        b_pole="F",
        question_zh="做重要决定时，你更依赖：",
        option_a_zh="逻辑分析和客观标准",
        option_b_zh="个人价值观和对他人的影响",
        question_en="When making important decisions, you rely more on:",
        option_a_en="Logical analysis and objective criteria",
        option_b_en="Personal values and impact on others",
    ),
    MBTIQuestion(
        id=16,
        dimension="TF",
        a_pole="T",
        b_pole="F",
        question_zh="当朋友向你倾诉烦恼时，你更倾向于：",
        option_a_zh="帮 ta 分析原因并提出解决方案",
        option_b_zh="先表达理解和共情，陪伴 ta",
        question_en="When a friend comes to you with a problem, you tend to:",
        option_a_en="Analyse the cause and suggest solutions",
        option_b_en="Express understanding and empathy first",
    ),
    MBTIQuestion(
        id=17,
        dimension="TF",
        a_pole="T",
        b_pole="F",
        question_zh="你更看重反馈中的：",
        option_a_zh="直接坦诚，即使有些尖锐",
        option_b_zh="措辞委婉，考虑对方感受",
        question_en="In feedback, you value more:",
        option_a_en="Direct honesty, even if a bit blunt",
        option_b_en="Tactful wording that considers feelings",
    ),
    MBTIQuestion(
        id=18,
        dimension="TF",
        a_pole="T",
        b_pole="F",
        question_zh="在团队中，你更关注：",
        option_a_zh="目标是否达成、效率是否最高",
        option_b_zh="团队氛围是否和谐、成员是否被尊重",
        question_en="In a team, you focus more on:",
        option_a_en="Whether goals are met and efficiency is maximised",
        option_b_en="Whether the atmosphere is harmonious and members feel respected",
    ),
    MBTIQuestion(
        id=19,
        dimension="TF",
        a_pole="T",
        b_pole="F",
        question_zh="评判一个方案时，你更看重：",
        option_a_zh="数据和逻辑推理",
        option_b_zh="人们的感受和接受程度",
        question_en="When evaluating a proposal, you weigh more:",
        option_a_en="Data and logical reasoning",
        option_b_en="How people feel about it and their acceptance",
    ),
    MBTIQuestion(
        id=20,
        dimension="TF",
        a_pole="T",
        b_pole="F",
        question_zh="别人评价你时，你更希望被认为是：",
        option_a_zh="聪明、能干、有逻辑",
        option_b_zh="善良、温暖、体贴",
        question_en="You would rather be seen as:",
        option_a_en="Smart, capable, and logical",
        option_b_en="Kind, warm, and considerate",
    ),
    MBTIQuestion(
        id=21,
        dimension="TF",
        a_pole="T",
        b_pole="F",
        question_zh="面对争议时，你倾向于：",
        option_a_zh="寻找客观事实来判断对错",
        option_b_zh="考虑每个人的立场和感受",
        question_en="When facing a controversy, you tend to:",
        option_a_en="Look for objective facts to judge right and wrong",
        option_b_en="Consider everyone's position and feelings",
    ),
    # ---- J/P（7 题）----
    MBTIQuestion(
        id=22,
        dimension="JP",
        a_pole="J",
        b_pole="P",
        question_zh="你更喜欢的生活方式是：",
        option_a_zh="有计划、有条理，按日程表行动",
        option_b_zh="灵活随性，保持开放和弹性",
        question_en="Your preferred lifestyle is:",
        option_a_en="Planned, organised, following a schedule",
        option_b_en="Flexible, spontaneous, keeping options open",
    ),
    MBTIQuestion(
        id=23,
        dimension="JP",
        a_pole="J",
        b_pole="P",
        question_zh="面对截止日期，你通常会：",
        option_a_zh="提前完成，留出缓冲时间",
        option_b_zh="在截止前才全力冲刺",
        question_en="When facing a deadline, you usually:",
        option_a_en="Finish early, leaving buffer time",
        option_b_en="Sprint at full speed near the deadline",
    ),
    MBTIQuestion(
        id=24,
        dimension="JP",
        a_pole="J",
        b_pole="P",
        question_zh="去旅行时，你更倾向于：",
        option_a_zh="详细规划行程和预订",
        option_b_zh="只定大方向，到了再说",
        question_en="When travelling, you prefer:",
        option_a_en="Detailed itinerary planning and bookings",
        option_b_en="Just setting a general direction and figuring it out on the go",
    ),
    MBTIQuestion(
        id=25,
        dimension="JP",
        a_pole="J",
        b_pole="P",
        question_zh="你的桌面或工作区域通常是：",
        option_a_zh="整洁有序，物品各归其位",
        option_b_zh="看似混乱但你能找到需要的东西",
        question_en="Your desk or workspace is usually:",
        option_a_en="Neat and organised, everything in its place",
        option_b_en="Seemingly messy but you can find what you need",
    ),
    MBTIQuestion(
        id=26,
        dimension="JP",
        a_pole="J",
        b_pole="P",
        question_zh="当计划突然改变时，你：",
        option_a_zh="感到不安，想尽快恢复秩序",
        option_b_zh="觉得无所谓，甚至有点兴奋",
        question_en="When plans suddenly change, you:",
        option_a_en="Feel uneasy and want to restore order quickly",
        option_b_en="Feel fine, maybe even a bit excited",
    ),
    MBTIQuestion(
        id=27,
        dimension="JP",
        a_pole="J",
        b_pole="P",
        question_zh="你做决定的速度通常是：",
        option_a_zh="快速做出决定并执行",
        option_b_zh="保持开放，收集更多信息再决定",
        question_en="Your decision-making speed is usually:",
        option_a_en="Quick to decide and execute",
        option_b_en="Staying open, gathering more information before deciding",
    ),
    MBTIQuestion(
        id=28,
        dimension="JP",
        a_pole="J",
        b_pole="P",
        question_zh="你更享受的过程是：",
        option_a_zh="完成任务打勾的满足感",
        option_b_zh="探索各种可能性的自由感",
        question_en="You enjoy more:",
        option_a_en="The satisfaction of checking off completed tasks",
        option_b_en="The freedom of exploring various possibilities",
    ),
]


_QUESTIONS_BY_ID: dict[int, MBTIQuestion] = {q.id: q for q in QUESTIONS}

# ---------------------------------------------------------------------------
# 对外接口
# ---------------------------------------------------------------------------


def get_profile(code: str) -> MBTIProfile | None:
    """按四字母代号查一个档案（大小写不敏感）；查不到返回 None。"""
    return _PROFILES.get(code.upper())


def get_all_profiles() -> list[MBTIProfile]:
    """按固定顺序返回全部 16 个档案。"""
    order = [
        "INTJ",
        "INTP",
        "ENTJ",
        "ENTP",
        "INFJ",
        "INFP",
        "ENFJ",
        "ENFP",
        "ISTJ",
        "ISFJ",
        "ESTJ",
        "ESFJ",
        "ISTP",
        "ISFP",
        "ESTP",
        "ESFP",
    ]
    return [_PROFILES[c] for c in order if c in _PROFILES]


def get_questions() -> list[MBTIQuestion]:
    """返回全部 28 道题（按题号顺序）。"""
    return list(QUESTIONS)


def get_question(question_id: int) -> MBTIQuestion | None:
    """按题号取一道题；题号不存在返回 None。"""
    return _QUESTIONS_BY_ID.get(question_id)


def question_ids() -> set[int]:
    """合法的题号集合。"""
    return set(_QUESTIONS_BY_ID)
