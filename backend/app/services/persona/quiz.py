# 本文件移植自 Octop（MIT License, Copyright (c) Octop contributors），
# 原始路径：src/octop/api/routers/mbti.py
#
# 移植时只改了注释与文档字符串（统一成中文），**题目与选项一栏未动**；
# 打分算法按本项目的规格重写（平局有确定的裁决规则，见 score_answers）。
"""MBTI 测评：28 题题库与打分。

题库是 4 个维度 × 7 题的强制二选一（每个维度各 7 题）：

- EI（E/I）：外向 ↔ 内向
- SN（S/N）：实感 ↔ 直觉
- TF（T/F）：思考 ↔ 情感
- JP（J/P）：判断 ↔ 感知

打分只做一件事：每个维度把 7 题的选项累加到两个极点上，**票多的一极**决定
该维度的字母；四个维度依次拼起来就是 4 字母代号（如 INTJ）。
"""

from __future__ import annotations

from dataclasses import dataclass

# 四个维度在代号里的位置（顺序即字母顺序：E/I → S/N → T/F → J/P）。
DIMENSIONS = ("EI", "SN", "TF", "JP")

# 各维度的两个极点。**左边是题序在前的那个极点**（也是 A 选项对应的极点），
# 用来做平局裁决，见 score_answers。
DIMENSION_POLES: dict[str, tuple[str, str]] = {
    "EI": ("E", "I"),
    "SN": ("S", "N"),
    "TF": ("T", "F"),
    "JP": ("J", "P"),
}

# 档案里维度百分比的范围（与 mbti_profiles 里的取值区间一致）。
MIN_PERCENT = 50
MAX_PERCENT = 85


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

_BY_ID: dict[int, MBTIQuestion] = {q.id: q for q in QUESTIONS}


def get_questions() -> list[MBTIQuestion]:
    """返回全部 28 道题（按题号顺序）。"""
    return list(QUESTIONS)


def question_ids() -> set[int]:
    """合法的题号集合。"""
    return set(_BY_ID)


def score_answers(answers: dict[str, str]) -> tuple[str, dict[str, tuple[str, int]]]:
    """打分，返回 (四字母代号, 各维度明细)。

    明细是 `{维度: (极点字母, 百分比)}`，百分比落在 50-85，与档案里的
    维度百分比同一套刻度。

    **平局裁决规则**（必须有确定答案，不能靠随机）：某一维度两个极点票数
    相同时，取**题序在前的那一极**（即 A 选项对应的极点：E / S / T / J）。
    问卷顺序是固定的，所以同一份答案永远得到同一个结果。
    """
    counts: dict[str, dict[str, int]] = {
        dim: {pole: 0 for pole in DIMENSION_POLES[dim]} for dim in DIMENSIONS
    }

    for raw_id, choice in answers.items():
        question = _BY_ID[int(raw_id)]
        pole = question.a_pole if choice.upper() == "A" else question.b_pole
        counts[question.dimension][pole] += 1

    code = ""
    details: dict[str, tuple[str, int]] = {}
    for dim in DIMENSIONS:
        first_pole, second_pole = DIMENSION_POLES[dim]
        first_count = counts[dim][first_pole]
        second_count = counts[dim][second_pole]
        total = first_count + second_count
        # 平局取题序在前的一极（first_pole）。
        dominant = first_pole if first_count >= second_count else second_pole
        dominant_count = max(first_count, second_count)
        if total == 0:
            percent = MIN_PERCENT
        else:
            percent = round(MIN_PERCENT + dominant_count / total * (MAX_PERCENT - MIN_PERCENT))
            percent = max(MIN_PERCENT, min(MAX_PERCENT, percent))
        code += dominant
        details[dim] = (dominant, percent)
    return code, details
