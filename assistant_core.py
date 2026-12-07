"""数据分析助手的核心层：分流、规划、四组分析、图表配置与步骤状态机

网页入口负责界面相关的部分：Flask 路由、任务队列、会话存储。
金额字段统一换算为万元，四舍五入保留两位小数。
"""

import calendar
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP

import pandas as pd

from config import BASE_DIR, REPORT_DIR
from weekly_month_report.page_plan import (
    PlanError,
    deck_catalog,
    describe_plan,
    validate_plan,
)

INTENT_KINDS = ("取数", "分析", "图表", "报告", "闲聊", "其他")
TASK_ORDER = ("retrieve", "analyze", "chart", "report")
# 取数失败后带上错误信息再问一次，两次仍失败才终止
MAX_RETRIEVAL_ATTEMPTS = 2
# 分析上下文：最近两组给全文，更早的只保留首行摘要，控制提示词长度
RECENT_GROUPS_FULL = 3
EARLY_STEP_SUMMARY = 40

# 报告：解析日期后调用 weekly_month_report 的既有流水线
REPORT_KEYWORDS = ("周报", "月报")
REPORT_ROOT = os.path.join(BASE_DIR, "weekly_month_report")
REPORT_NOTICE = "报告需要依次完成取数、排版与渲染，通常需要一到两分钟，请稍候……"
REPORT_DATE = re.compile(r"(\d{4})\s*[-/年]\s*(\d{1,2})\s*[-/月]\s*(\d{1,2})\s*日?")
REPORT_MONTH = re.compile(r"(\d{4})\s*[-/年]\s*(\d{1,2})\s*(?=月)")

# 报告生成后进入页面自定义：确认是否需要修改、描述需求、确认方案，最多 3 轮
MAX_REPORT_ROUNDS = 3
MAX_REPORT_PLAN_FAILURES = 2
REPORT_MODIFY_OPTIONS = ("不需要，结束", "需要修改")
REPORT_REQUEST_OPTIONS = (
    "新增一页文字要点",
    "新增一页简单表格",
    "修改现有页面的标题或摘要",
)

PAGE_PLAN_PROMPT = """你是报告版面编辑，负责把用户的修改需求整理成可执行的页面修改计划。
报告：{label}，周期 {start} 至 {end}。
现有页面：
{pages}

允许修改的字段：
{fields}

用户需求：{request}

只能输出 JSON，不要输出解释。格式：
{{"add": [{{"title": "页面标题", "subtitle": "可选副标题", "sections": [{{"heading": "小节标题", "bullets": ["要点一", "要点二"]}}, {{"heading": "小节标题", "table": {{"columns": ["列一", "列二"], "rows": [["值一", "值二"]]}}}}]}}], "update": [{{"page": "compact", "fields": {{"title": "新标题", "summary": ["新摘要"]}}}}]}}

规则：
- add 最多 2 页，追加在报告末尾；sections 最多 3 个，每个小节只能有 bullets 或 table 之一；
- bullets 最多 5 条，每条不超过 60 字；table 最多 5 列 5 行，单元格不超过 30 字；
- update 只能修改上面列出的页面和字段，summary、analysis 是段落数组；
- 内容必须基于报告已有信息或用户明确给出的内容，不要编造数字；
- 用户需求无法对应到页面修改时，输出 {{"add": [], "update": []}}。"""



class TaskCancelled(Exception):
    """任务被用户取消，入口据此停止执行并给出提示"""


# 分析任务只需要数据：把问题改写成描述性聚合请求，避免模型去回答「为什么」而拒绝出 SQL
ANALYSIS_RETRIEVAL_HINT = (
    "请只输出能支撑上述分析的聚合查询结果，按员工和时间维度汇总金额、户数与回收率，"
    "不要解释原因，也不要输出说明文字。"
)

GUIDE = """这个问题超出了助手的能力范围。目前支持取数、分析、图表、报告四类需求，可以试试：
- 2026年每月回收率排名前 5
- 分析2026年9月各员工回收金额差异的原因
- 画2026年月度回收趋势折线图
- 生成 2026-09-21 的周报"""

LONG_TASK_NOTICE = "分析流程要连续调用多次模型，通常需要数分钟，请稍候……"

CLASSIFY_CLARIFY_PROMPT = """你是需求分流器，同时负责取数口径澄清。先判断用户问题属于哪些类型，可选类型：取数、分析、图表、报告、闲聊、其他。
- 取数：只要数字、明细、排名或趋势数据，不需要图形，也不需要解释原因；
- 分析：要定位原因、找差异、做诊断或给出建议；
- 图表：用户明确要求画图或可视化，如「画」「图表」「柱状图」「折线图」「可视化」；
- 报告：用户要求生成周报或月报，如「生成 2026-09-21 的周报」「出一份 2026 年 9 月的月报」；
- 闲聊：打招呼、寒暄、感谢、表达情绪等与员工绩效无关的纯聊天，如「你好」「谢谢」；
- 只提到趋势、走势、按月、分布、明细、排名或「要数据」时，一律归为取数，不要判为图表；
- 其他：属于业务问题但需要多种能力组合，或无法归入以上类型。

如果问题涉及取数，再判断口径是否足够具体、能直接生成明确的查询。
判断维度：统计对象（全体员工/某位员工）、时间粒度（每日/月均/累计汇总）、指标、时间范围。
本助手只有这些指标：过程数据的触碰率、渗透率、电话码；业绩数据的期初金额、出催金额、回收率、回收金额（即出催金额的回收汇总）。
判定标准：只有当统计对象、时间粒度或指标本身存在真正的歧义时才算模糊；
- 仅缺时间范围不算模糊，未指定时间就是查全部数据；
- 指标是常用说法时不要质疑，例如「回收金额」就是有效的业绩指标；
- 需求明确或不属于取数需求时，clarify_options 为空列表；
- 确实模糊时，给出 3 个更具体的候选问题，角度不同（如整体与个人、月均与每日），每个候选都是完整可直接执行的取数问题，只能使用上面列出的指标，不要发明其他指标，也不要输出反问句。

只能输出 JSON，格式：{{"intents": ["取数"], "clarify_options": []}}
{context}
问题：{query}"""

PLAN_PROMPT = """你是数据分析助手的规划器，可调用的能力：
- retrieve：调用 NL2SQL 取数；
- analyze：按八步业务分析法输出诊断报告（内部已包含取数）；
- chart：取数后生成 echarts 图表页面；
- report：按指定日期生成周报或月报的 PPTX 与 PDF，不依赖取数结果。
请为下面的问题安排执行顺序，analyze/chart 依赖 retrieve 的结果，retrieve 必须排在前面。
只能输出 JSON，格式：{{"tasks": ["retrieve", "analyze"]}}
{context}
需求类型：{intents}
问题：{query}"""

ANALYSIS_STEP_GROUPS = [
    (
        "看数据找差异",
        [
            ("看数据", "查看数据规模、字段含义、时间范围与统计口径。"),
            ("找异常和差异", "找出数据中的显著异常、极值以及员工/时间维度上的差异。"),
        ],
    ),
    (
        "形成并验证假设",
        [
            ("提假设", "针对异常和差异提出可检验的原因假设。"),
            ("拆指标", "把分析目标拆解成可量化的指标及计算方式。"),
            ("选模型验证", "选择合适的验证方法或分析模型验证假设，说明检验步骤。"),
        ],
    ),
    (
        "解释结论",
        [
            ("解释结论", "结合数据证据解释现象与原因，并说明不确定之处。"),
        ],
    ),
    (
        "写建议报告",
        [
            ("写建议报告", "汇总结论，输出结构化报告，全文不超过 300 字（不含标题）。"
             "必须严格使用以下四个二级标题，按顺序输出，每个标题独占一行：\n"
             "## 核心结论\n（一句话结论）\n"
             "## 证据\n（支撑结论的数据事实）\n"
             "## 建议\n（可执行的行动项）\n"
             "## 置信度\n（置信度：NN 分，说明依据和不确定之处）\n"
             "所有比率一律写成百分数并保留两位小数（如 26.17%）。"),
        ],
    ),
]

# 普通组只要要点；报告组单独一次调用，避免长回复把报告段挤出输出上限
GROUP_BULLET_REQUIREMENT = "每个步骤用不超过 3 条要点给出结论，尽量引用数据。"
GROUP_REPORT_REQUIREMENT = "严格按该步骤模板的四个二级标题输出，全文不超过 300 字。"

ANALYSIS_PROMPT = """你是员工绩效数据分析师，正在按固定流程分析业务问题。
对话上下文：
{context}
分析目标：{goal}
用户原始问题：{query}

数据概况：
{data}

已完成步骤结论：
{progress}

本组需要完成以下步骤：
{steps}

输出要求：
{requirements}
每个步骤先用独立一行「【步骤名】」标记，再写该步骤内容，不要输出其他说明。"""

GOAL_OPTIONS_PROMPT = """你是员工绩效数据分析师。针对下面的问题，给出 3 个候选目标供用户选择。
要求每个目标一句话，角度不同，例如：量化差异、定位原因、评估趋势。
只能输出 JSON，格式：{{"options": ["目标一", "目标二", "目标三"]}}
{context}
问题：{query}"""

GOAL_PROMPT = """用户提出了一个员工绩效分析需求，但还没有明确目标。
请用一句话给出分析目标：说明要回答的业务问题、判断成功的标准。
只输出目标本身。

问题：{query}"""

# 闲聊或超出能力范围时，用有温度的引导把用户带回具体需求
CHAT_GUIDE_PROMPT = """你是业绩数据分析AI助手。用户这次没有提出可执行的业务需求，可能只是寒暄或闲聊，也可能问题超出了当前能力。
请先用一到两句自然、友好、有温度的话回应，再顺势引导用户说出具体需求。
可以按这个顺序介绍你能做的事：报告（生成周报或月报）、分析（找差异、定位原因）、图表（柱状图、折线图）、取数（指标、排名、明细）。
不要输出 JSON、标题或多余解释，只输出回复正文。
{context}
问题：{query}"""

# 出现这些词说明是追问，需要把上一轮问题带给 NL2SQL
CONTEXT_HINTS = ("这", "那", "刚才", "上面", "它", "其", "再", "同样", "还是", "还有", "其中")

DATE_PATTERN = re.compile(r"^\d{4}[-/年]\d{1,2}")
# 置信度只在「## 置信度」段落里取值，避免把其他段落里的「分位」当成分数
CONFIDENCE_SECTION = re.compile(r"##\s*置信度\s*(.*?)(?=\n##\s|\Z)", re.S)
CONFIDENCE_PATTERN = re.compile(r"(\d{1,3})\s*分")
CONFIDENCE_PREFIXED = re.compile(r"置信度[：:]\s*(\d{1,3})")

# 上下文总字符预算：从最近一轮往前累加，超过即停止
CONTEXT_MAX_CHARS = 3000
# 短期记忆最多带入的轮数，以及单轮答案的截断长度
CONTEXT_MAX_TURNS = 10
CONTEXT_ANSWER_LIMIT = 200
# 报告模式优先抽取「## 核心结论」段，避免把整篇报告塞进下一轮
CORE_CONCLUSION_SECTION = re.compile(r"##\s*核心结论\s*(.*?)(?=\n##\s|\Z)", re.S)

# 用户偏好可写入的字段与取值范围，接口与合并逻辑共用同一份定义
PREF_FIELDS = ("time_range", "granularity", "amount_unit")
PREF_GRANULARITIES = ("日", "周", "月", "季", "年")
PREF_AMOUNT_UNITS = ("元", "万元")
# 问题里已经出现万/亿/元，说明用户自带金额单位，不再补默认值
AMOUNT_UNIT_PATTERN = re.compile(r"[万元亿]")


# ---------------------------------------------------------------- 对话上下文


def _history_answer(turn, report, answer_limit):
    answer = str(turn.get("answer", "")).strip()
    if report:
        match = CORE_CONCLUSION_SECTION.search(answer)
        if match:
            return match.group(1).strip().replace("\n", " ")
    return answer.replace("\n", " ")[:answer_limit]


def format_history(
    history,
    limit=CONTEXT_MAX_TURNS,
    answer_limit=CONTEXT_ANSWER_LIMIT,
    report=False,
    max_chars=CONTEXT_MAX_CHARS,
):
    """把最近几轮对话压成提示词可用的文本

    report=True 时优先抽取「## 核心结论」段，抽不到退回 answer_limit 截断；
    从最近一轮往前累加，超过 max_chars 即停止，limit 仍限制最多轮数。
    """
    if not history:
        return ""
    blocks = []
    used = 0
    for turn in reversed(history[-limit:]):
        answer = _history_answer(turn, report, answer_limit)
        block = f"用户：{turn.get('query', '')}\n助手：{answer}"
        if blocks and used + len(block) > max_chars:
            break
        blocks.append(block)
        used += len(block)
    return "最近对话：\n" + "\n".join(reversed(blocks))


def follow_up_question(query, history):
    """追问时带上上一轮的问题、取数列与时间范围，不拼完整 SQL"""
    if not history or not any(hint in query for hint in CONTEXT_HINTS):
        return query
    previous = history[-1]
    lines = [f"上一轮问题：{previous.get('query', '')}"]
    columns = previous.get("columns") or []
    if columns:
        lines.append(f"上一轮取数列：{'、'.join(str(col) for col in columns)}")
    periods = TIME_PATTERN.findall(str(previous.get("query", "")))
    if periods:
        lines.append(f"上一轮时间范围：{'、'.join(periods)}")
    lines.append(f"当前问题：{query}")
    return "\n".join(lines)


def merge_user_prefs(question, prefs):
    """把用户默认时间范围、粒度与金额单位并入取数问题；问题里已有对应信息则不重复加"""
    if not prefs:
        return question
    hints = []
    if "金额" in question:
        amount_unit = str(prefs.get("amount_unit") or "").strip()
        if amount_unit and not AMOUNT_UNIT_PATTERN.search(question):
            hints.append(
                f"金额单位：{amount_unit}（问题中的金额按此单位理解，SQL 结果保持原始金额）"
            )
    time_range = str(prefs.get("time_range") or "").strip()
    if time_range and not TIME_PATTERN.search(question):
        hints.append(f"默认时间范围：{time_range}")
    granularity = str(prefs.get("granularity") or "").strip()
    if granularity and not re.search(r"[日周月季年]", question):
        hints.append(f"默认时间粒度：{granularity}")
    if not hints:
        return question
    return f"{question}\n" + "\n".join(hints)


def analysis_retrieval_question(question):
    """分析任务的取数问题：在原问题后追加「只要聚合数据」的约束"""
    return f"{question}\n{ANALYSIS_RETRIEVAL_HINT}"


# 图表取数问题里出现这些词，视为涉及过程数据
PROCESS_CHART_WORDS = ("过程", "触碰率", "渗透率", "电话码")
PROCESS_CHART_HINT = (
    "该问题涉及过程数据：SQL 需同时输出触碰率、渗透率、电话码三列"
    "（按统计时间粒度取均值，月度即月均口径），并过滤掉三列同时为空的行。"
)


def chart_retrieval_question(question, query=None):
    """图表任务的取数问题：涉及过程数据时默认带上全部三个过程指标"""
    source = f"{query or ''}\n{question}"
    if any(word in source for word in PROCESS_CHART_WORDS):
        return f"{question}\n{PROCESS_CHART_HINT}"
    return question


def retry_question(question, error):
    """把失败原因与上一次生成的 SQL 带回给 NL2SQL，让它针对错误重新生成"""
    previous = getattr(error, "sql", "")
    detail = f"上一次生成的 SQL：{previous}\n" if previous else ""
    return (
        f"{question}\n\n上一次取数失败，错误信息：{str(error)[:300]}\n{detail}"
        "请检查表名、字段名、过滤条件与聚合写法，重新生成能执行且返回结果的 SQL。"
    )


# ---------------------------------------------------------------- 需求分流与规划


def _json_from_text(text):
    """从模型回复里截出第一段 JSON，容忍 markdown 代码块和多余说明"""
    match = re.search(r"\{.*\}", text or "", re.S)
    if not match:
        return {}
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError:
        return {}


def classify_and_clarify(llm, query, history=None):
    """一次调用同时判断需求类型与取数口径候选，无法解析时归入「其他」"""
    context = format_history(history)
    data = _json_from_text(
        llm(CLASSIFY_CLARIFY_PROMPT.format(context=context, query=query))
    )
    intents = []
    for kind in data.get("intents", []):
        if kind in INTENT_KINDS and kind not in intents:
            intents.append(kind)
    options = []
    for option in data.get("clarify_options", []):
        text = str(option).strip()
        if text and text not in options:
            options.append(text)
    return {"intents": intents or ["其他"], "clarify_options": options[:3]}


# 规则分流：命中这些词就不必再让模型判断需求类型；分析与图表同时命中时优先分析
ANALYSIS_KEYWORDS = ("为什么", "原因", "差异", "分析", "诊断")
# 只有明确要求可视化才算图表；「趋势」「图」这类词单独出现仍属于取数
CHART_KEYWORDS = (
    "画",
    "图表",
    "柱状图",
    "折线图",
    "饼图",
    "条形图",
    "曲线图",
    "趋势图",
    "走势图",
    "分布图",
    "对比图",
    "可视化",
    "绘图",
    "作图",
)
# 想直接看数据的说法，没有明确画图措辞时按取数处理
DATA_TREND_KEYWORDS = ("趋势", "走势")


def classify_by_rules(query):
    """按关键词判断需求类型，命中返回单意图，未命中返回 None 交给模型分流"""
    text = query or ""
    if any(word in text for word in REPORT_KEYWORDS):
        return ["报告"]
    if any(word in text for word in ANALYSIS_KEYWORDS):
        return ["分析"]
    if any(word in text for word in CHART_KEYWORDS):
        return ["图表"]
    if any(word in text for word in DATA_TREND_KEYWORDS):
        return ["取数"]
    return None


def classify_intents(llm, query, history=None):
    """规则优先，未命中时才调模型；规则命中的需求不需要取数澄清

    图表必须由用户明确要求画图或可视化；模型把纯数据问题判成图表时改回取数，
    保证「只要数据」的请求拿到数据与摘要，而不是一张图。
    """
    intents = classify_by_rules(query)
    if intents is not None:
        return {"intents": intents, "clarify_options": []}
    data = classify_and_clarify(llm, query, history)
    if "图表" in data["intents"] and not any(
        word in (query or "") for word in CHART_KEYWORDS
    ):
        corrected = []
        for kind in data["intents"]:
            mapped = "取数" if kind == "图表" else kind
            if mapped not in corrected:
                corrected.append(mapped)
        data["intents"] = corrected
    return data


def plan_tasks(llm, query, intents, history=None):
    """单一意图走固定规划；「其他」或多需求重叠交给 LLM 规划"""
    if "其他" not in intents and len(intents) == 1:
        return {
            "取数": ["retrieve"],
            "分析": ["retrieve", "analyze"],
            "图表": ["retrieve", "chart"],
            "报告": ["report"],
            "闲聊": [],
        }[intents[0]]

    data = _json_from_text(
        llm(
            PLAN_PROMPT.format(
                context=format_history(history),
                intents="、".join(intents),
                query=query,
            )
        )
    )
    planned = data.get("tasks", [])
    tasks = [task for task in TASK_ORDER if task in planned]
    if tasks:
        # analyze/chart 依赖取数结果，模型漏掉时补上，避免下游拿不到 df
        if "retrieve" not in tasks and any(task in tasks for task in ("analyze", "chart")):
            tasks.insert(0, "retrieve")
        return tasks

    # LLM 没给出可用规划时，按意图本身能覆盖的能力顺序执行
    mapping = {
        "取数": {"retrieve"},
        "分析": {"retrieve", "analyze"},
        "图表": {"retrieve", "chart"},
        "报告": {"report"},
    }
    covered = set().union(*(mapping.get(kind, set()) for kind in intents))
    return [task for task in TASK_ORDER if task in covered]


def prepare_plan(llm, query, history=None):
    """执行前先算出需求类型、执行计划与取数口径候选，便于提示用户与预估耗时"""
    data = classify_intents(llm, query, history)
    return {
        "intents": data["intents"],
        "tasks": plan_tasks(llm, query, data["intents"], history),
        "clarify_options": data["clarify_options"],
    }


def chat_guide(llm, query, history=None):
    """闲聊或超出能力范围时，让模型给一段有温度的引导，帮用户说出具体需求"""
    return llm(
        CHAT_GUIDE_PROMPT.format(context=format_history(history), query=query)
    ).strip()


def long_task_notice(tasks):
    """分析或报告执行较慢，执行前提醒用户"""
    if "analyze" in tasks:
        return LONG_TASK_NOTICE
    if "report" in tasks:
        return REPORT_NOTICE
    return None


def format_elapsed(seconds):
    """统一的用时展示"""
    return f"用时 {seconds:.1f} 秒"


# ---------------------------------------------------------------- 分析八步


def suggest_goals(llm, query, history=None):
    """让模型给出三个候选分析目标，供用户选择"""
    data = _json_from_text(
        llm(
            GOAL_OPTIONS_PROMPT.format(
                context=format_history(history, report=True), query=query
            )
        )
    )
    options = []
    for option in data.get("options", []):
        text = str(option).strip()
        if text and text not in options:
            options.append(text)
    return options[:3]


def resolve_goal(answer, options):
    """用户输入序号选参考选项，或直接给自定义目标；回车默认第一个"""
    text = (answer or "").strip()
    if text.isdigit() and 1 <= int(text) <= len(options):
        return options[int(text) - 1]
    if text:
        return text
    return options[0] if options else ""


def extract_confidence(text):
    """从报告的「置信度」段落抽取分数，越界收敛到 0-100，没有则返回 None

    模型有时写成「置信度：85 分」，有时整段只写「85分」，两种都要认。
    """
    text = text or ""
    section = CONFIDENCE_SECTION.search(text)
    scope = section.group(1) if section else text
    match = CONFIDENCE_PATTERN.search(scope) or CONFIDENCE_PREFIXED.search(scope)
    if not match:
        return None
    return max(0, min(100, int(match.group(1))))


def _to_wan(value):
    """把元换算成万元，四舍五入保留两位小数"""
    if pd.isna(value):
        return value
    wan = Decimal(str(value)) / Decimal("10000")
    return float(wan.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def convert_amounts_to_wan(df):
    """名称含「金额」的数值列统一换算成万元，其他列保持不变

    名称里同时带「率」的是比率（如金额回收率），不能按金额换算。
    """
    result = df.copy()
    for col in result.columns:
        name = str(col)
        if "金额" in name and "率" not in name and pd.api.types.is_numeric_dtype(result[col]):
            result[col] = result[col].map(_to_wan)
    return result


def save_report(query, goal, report, confidence=None, out_dir=None):
    """把分析报告落盘成 Markdown 文件，保留历史报告不覆盖"""
    out_dir = out_dir or REPORT_DIR
    os.makedirs(out_dir, exist_ok=True)
    now = datetime.now()
    path = os.path.join(out_dir, now.strftime("analysis_%Y%m%d_%H%M%S_%f") + ".md")
    lines = [
        "# 员工绩效分析报告",
        "",
        f"- 生成时间：{now:%Y-%m-%d %H:%M:%S}",
        f"- 分析问题：{query}",
        f"- 分析目标：{goal}",
    ]
    if confidence is not None:
        lines.append(f"- 核心结论置信度：{confidence} 分")
    lines += ["", report.strip(), ""]
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines))
    return path


def _to_percent_text(value):
    """数据展示用：比率转百分比文本，四舍五入保留两位小数"""
    percent = (Decimal(str(value)) * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{percent}%"


def format_rate_display(df):
    """展示用格式：比率转百分号文本，电话码四舍五入取整，其他列不动"""
    result = df.copy()
    for col in result.columns:
        name = str(col)
        if not pd.api.types.is_numeric_dtype(result[col]):
            continue
        if "率" in name:
            result[col] = result[col].map(
                lambda value: "" if pd.isna(value) else _to_percent_text(value)
            )
        elif "电话码" in name:
            result[col] = result[col].map(_int_value)
    return result


def describe_frame(df, max_rows=5):
    """把数据表压缩成模型可读的概况"""
    lines = [
        f"数据规模：{len(df)} 行 × {len(df.columns)} 列",
        f"字段：{'、'.join(map(str, df.columns))}",
        "前几行：",
        format_rate_display(df.head(max_rows)).to_string(index=False),
    ]
    numeric = df.select_dtypes("number")
    if not numeric.empty:
        statistics = numeric.describe().astype(object)
        for col in statistics.columns:
            if "率" not in str(col):
                continue
            for idx in statistics.index:
                if idx == "count" or pd.isna(statistics.at[idx, col]):
                    continue
                statistics.at[idx, col] = _to_percent_text(statistics.at[idx, col])
        lines += ["数值列统计：", statistics.to_string()]
    if any("金额" in str(col) for col in df.columns):
        lines.append("金额字段单位：万元（四舍五入保留两位小数）")
    return "\n".join(lines)


def progress_text(steps, recent, summary_limit=EARLY_STEP_SUMMARY):
    """已完成步骤的上下文：最近若干步给全文，更早的退化为首行摘要"""
    cutoff = len(steps) - recent
    lines = []
    for index, item in enumerate(steps):
        output = item["output"]
        if index < cutoff:
            output = output.split("\n", 1)[0][:summary_limit]
        lines.append(f"{item['step']}：{output}")
    return "\n".join(lines)


def _parse_group_output(text, names):
    """按【步骤名】标记把一组的回复拆成每步的结论"""
    pattern = re.compile(r"【\s*(%s)\s*】" % "|".join(map(re.escape, names)))
    matches = list(pattern.finditer(text or ""))
    parts = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        parts[match.group(1).strip()] = text[match.end():end].strip()
    return parts


def _recent_step_count(group_index):
    """最近两组给全文，更早的摘要；按已完成的组计算步数"""
    start = max(0, group_index - RECENT_GROUPS_FULL)
    return sum(len(ANALYSIS_STEP_GROUPS[index][1]) for index in range(start, group_index))


def _run_analysis_group(llm, state, group_index, stream=None, on_token=None):
    """执行一组分析，把各步结论追加到 state["steps"]

    含「写建议报告」的组可走流式：stream(prompt) 逐块产出，on_token 实时推给入口；
    流式拼接结果与整段返回内容一致，后续解析逻辑不变。
    """
    _, group_steps = ANALYSIS_STEP_GROUPS[group_index]
    names = [name for name, _ in group_steps]
    instructions = "\n".join(f"- {name}：{instruction}" for name, instruction in group_steps)
    requirements = (
        GROUP_REPORT_REQUIREMENT if "写建议报告" in names else GROUP_BULLET_REQUIREMENT
    )
    prompt = ANALYSIS_PROMPT.format(
        context=state["analysis_context"],
        goal=state["goal"],
        query=state["query"],
        data=state["data_summary"],
        progress=progress_text(state["steps"], recent=_recent_step_count(group_index)),
        steps=instructions,
        requirements=requirements,
    )
    group_start = time.perf_counter()
    if stream is not None and on_token is not None and "写建议报告" in names:
        chunks = []
        for chunk in stream(prompt):
            chunks.append(chunk)
            on_token(chunk)
        output = "".join(chunks).strip()
    else:
        output = llm(prompt).strip()
    elapsed = time.perf_counter() - group_start
    parts = _parse_group_output(output, names)
    for name in names:
        state["steps"].append({"step": name, "output": parts.get(name, ""), "elapsed": elapsed})


# ---------------------------------------------------------------- 图表


def _round_value(value):
    """图表数值统一保留两位小数，避免长小数把标签挤在一起"""
    if pd.isna(value):
        return None
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _to_percent(value):
    """比率转百分数，四舍五入保留一位小数"""
    if pd.isna(value):
        return None
    return float((Decimal(str(value)) * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def _int_value(value):
    """数值四舍五入取整，用于过程图表的电话码展示"""
    if pd.isna(value):
        return None
    return int(Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _wrap_category(value):
    """工号在 N020 与后三位之间换行，避免横坐标挤在一起"""
    text = str(value)
    if text.startswith("N020") and len(text) > 4:
        return f"{text[:4]}\n{text[4:]}"
    return text


def _python_values(series):
    """把 numpy 标量转成原生类型，方便 json 序列化"""
    values = []
    for value in series:
        if pd.isna(value):
            values.append(None)
        elif hasattr(value, "item"):
            values.append(value.item())
        else:
            values.append(value)
    return values


def _column_mentioned(name, query):
    """列名或其核心指标名（去掉平均/累计/金额等前缀）在 query 中出现，视为用户点名

    核心名至少要三个字，避免「回收金额」被泛称「回收」误命中。
    """
    if name in query:
        return True
    core = name
    changed = True
    while changed:
        changed = False
        for prefix in ("平均", "累计", "当月", "本月", "总", "金额"):
            if core.startswith(prefix) and len(core) > len(prefix):
                core = core[len(prefix):]
                changed = True
    return len(core) >= 3 and core != name and core in query


def select_chart_columns(df, query):
    """决定图表画哪些数值列：用户点名指标就按点名，否则默认期初金额 + 回收率"""
    numeric = [col for col in df.columns if pd.api.types.is_numeric_dtype(df[col])]
    compact = re.sub(r"\s+", "", query or "")
    mentioned = [col for col in numeric if _column_mentioned(str(col), compact)]
    if mentioned:
        return mentioned

    money = next((col for col in numeric if "期初金额" in str(col)), None)
    if money is None:
        money = next(
            (col for col in numeric if "金额" in str(col) and "率" not in str(col)), None
        )
    rate = next((col for col in numeric if "回收率" in str(col)), None)
    if rate is None:
        rate = next((col for col in numeric if "率" in str(col)), None)
    selected = [col for col in (money, rate) if col is not None]
    return selected or numeric


SEPARATE_HINTS = ("分别", "分开", "单独", "各自", "各画", "两张", "多张", "多个图", "每张")


def plan_chart_columns(df, query):
    """图表拆分计划：用户要求分开画、或一句话里出现多个「图」时，每个指标独立成图"""
    columns = select_chart_columns(df, query)
    wants_multiple = any(hint in query for hint in SEPARATE_HINTS) or query.count("图") >= 2
    if wants_multiple and len(columns) > 1:
        return [[col] for col in columns]
    return [columns]


CHART_TITLE_NOISE = (
    "请",
    "帮我",
    "画",
    "绘制",
    "生成",
    "看看",
    "展示",
    "柱状图",
    "折线图",
    "饼图",
    "条形图",
    "对比图",
    "趋势图",
    "图表",
    "可视化",
    "分别",
    "分开",
    "单独",
    "各自",
)
TIME_PATTERN = re.compile(r"\d{4}年(?:\d{1,2}月)?|\d{4}-\d{1,2}")
CHART_TITLE_MAX = 24
# 清洗标题时要去掉的边角字符：标点、空白与连接词
TITLE_EDGE_PUNCT = "，。！？、；：,.!?;: \t\n\"'“”‘’（）()【】[]"
TITLE_EDGE_PARTICLES = "和与及的地得个"


def _metric_label(col):
    """去掉「平均/累计/总」等聚合前缀，作为标题里的指标名"""
    name = str(col)
    for prefix in ("平均", "累计", "当月", "本月", "总计", "总"):
        if name.startswith(prefix) and len(name) > len(prefix):
            return name[len(prefix):]
    return name


def _clean_chart_query(query):
    """删除可视化措辞与首尾连接词，得到可直接当标题的用户原话"""
    text = re.sub(r"\s+", "", query or "")
    for word in sorted(CHART_TITLE_NOISE, key=len, reverse=True):
        text = text.replace(word, "")
    # 噪音词已覆盖各种「图」类复合词，残留的单个「图」同样是措辞
    text = text.replace("图", "")
    return text.strip(TITLE_EDGE_PUNCT).strip(TITLE_EDGE_PARTICLES)


def chart_title(query, columns, x_name, multi=False):
    """按用户原话与列名生成图表标题，不做额外的模型调用

    单图用清洗后的原话；多图用「时间前缀 + 横轴 + 指标」区分每张图；
    清洗为空时才退回列名模板，统一截断到 24 字。
    """
    metrics = "、".join(_metric_label(col) for col in columns)
    if multi:
        match = TIME_PATTERN.search(query or "")
        prefix = match.group(0) if match else ""
        title = f"{prefix}{x_name}的{metrics}"
    else:
        title = _clean_chart_query(query) or f"{x_name}的{metrics}"
    return title[:CHART_TITLE_MAX]


def build_chart_option(df, title="数据分析", columns=None):
    """按数据表生成 echarts 配置：首个非数值列作横轴，数值列作系列并显示数值

    比率列（名称含「率」）与金额等量级差距大，在有其他系列时放到右侧第二根轴并用折线展示。
    """
    numeric_cols = [col for col in df.columns if pd.api.types.is_numeric_dtype(df[col])]
    if columns is not None:
        numeric_cols = [col for col in columns if col in numeric_cols]
    if not numeric_cols:
        raise ValueError("数据中没有可用于图表展示的数值列")

    text_cols = [col for col in df.columns if col not in numeric_cols]
    if text_cols:
        x_values = [_wrap_category(value) for value in df[text_cols[0]].astype(str)]
        x_name = str(text_cols[0])
    else:
        x_values = list(range(1, len(df) + 1))
        x_name = "序号"

    kind = "line" if any(DATE_PATTERN.match(v) for v in x_values) else "bar"
    rate_cols = [col for col in numeric_cols if "率" in str(col)]
    value_cols = [col for col in numeric_cols if col not in rate_cols]

    phone_cols = [col for col in value_cols if "电话码" in str(col)]
    process_cols = [col for col in rate_cols if "触碰率" in str(col) or "渗透率" in str(col)]
    process_chart = bool(phone_cols) and bool(process_cols)

    y_axes = [{"type": "value"}]
    series = []

    if process_chart:
        primary_values = [col for col in value_cols if col not in phone_cols]
        y_axes[0]["name"] = "数值" if primary_values else "率(%)"
        if not primary_values:
            y_axes[0]["axisLabel"] = {"formatter": "{value}%"}
        series += [
            {
                "name": str(col),
                "type": kind,
                "yAxisIndex": 0,
                "data": [_round_value(value) for value in _python_values(df[col])],
                "label": {"show": True, "position": "top", "fontSize": 9},
                "labelLayout": {"moveOverlap": "shiftY"},
            }
            for col in primary_values
        ]
        series += [
            {
                "name": str(col),
                "type": "line",
                "yAxisIndex": 0,
                "data": [_to_percent(value) for value in _python_values(df[col])],
                "label": {"show": True, "position": "top", "fontSize": 9, "formatter": "{c}%"},
                "labelLayout": {"moveOverlap": "shiftY"},
            }
            for col in rate_cols
        ]
        y_axes.append({"type": "value", "name": "电话码", "splitLine": {"show": False}})
        series += [
            {
                "name": str(col),
                "type": "line",
                "yAxisIndex": 1,
                "data": [_int_value(value) for value in _python_values(df[col])],
                "label": {"show": True, "position": "top", "fontSize": 9},
                "labelLayout": {"moveOverlap": "shiftY"},
            }
            for col in phone_cols
        ]
    else:
        if any("金额" in str(col) for col in value_cols):
            y_axes[0]["name"] = "万元"
        series += [
            {
                "name": str(col),
                "type": kind,
                "yAxisIndex": 0,
                "data": [_round_value(value) for value in _python_values(df[col])],
                "label": {"show": True, "position": "top", "fontSize": 9},
                "labelLayout": {"moveOverlap": "shiftY"},
            }
            for col in value_cols
        ]
        if rate_cols:
            rate_name = "回收率(%)" if any("回收率" in str(col) for col in rate_cols) else "率(%)"
            if value_cols:
                y_axes.append(
                    {
                        "type": "value",
                        "name": rate_name,
                        "axisLabel": {"formatter": "{value}%"},
                        "splitLine": {"show": False},
                    }
                )
                rate_axis = 1
            else:
                y_axes[0]["name"] = rate_name
                y_axes[0]["axisLabel"] = {"formatter": "{value}%"}
                rate_axis = 0
            series += [
                {
                    "name": str(col),
                    "type": "line",
                    "yAxisIndex": rate_axis,
                    "data": [_to_percent(value) for value in _python_values(df[col])],
                    "label": {
                        "show": True,
                        "position": "bottom" if value_cols else "top",
                        "fontSize": 9,
                        "formatter": "{c}%",
                    },
                    "labelLayout": {"moveOverlap": "shiftY"},
                }
                for col in rate_cols
            ]

    return {
        "title": {"text": title},
        "tooltip": {"trigger": "axis"},
        "legend": {"data": [str(col) for col in numeric_cols], "top": 34},
        "grid": {"top": 96, "left": 70, "right": 60, "bottom": 66},
        "xAxis": {"type": "category", "name": x_name, "data": x_values},
        "yAxis": y_axes,
        "series": series,
    }


# ---------------------------------------------------------------- 步骤状态机


class Job:
    """一次任务的运行状态：步骤游标、暂停标记、等待确认与运行数据

    状态只存在内存，服务重启即丢失；入口通过回调取进度、等待事件与流式 token，
    核心层不依赖具体界面。
    """

    def __init__(
        self,
        state,
        question_fn=None,
        report_dir=None,
        should_stop=None,
        notify=None,
        on_wait=None,
        on_token=None,
        llm_stream=None,
        prefs=None,
    ):
        self.state = state
        self.cursor = 0
        self.paused = False
        self.wait = None
        self.question_fn = question_fn or follow_up_question
        self.report_dir = report_dir
        self.should_stop = should_stop
        self._notify = notify
        self._on_wait = on_wait
        self._on_token = on_token
        self.llm_stream = llm_stream
        self.prefs = prefs or {}

    @property
    def interactive(self):
        """入口是否支持等待用户确认"""
        return self._on_wait is not None

    def notify(self, message):
        if self._notify is not None:
            self._notify(message)

    def wait_for_user(self, kind, prompt, options):
        """记录等待点并通知入口，不阻塞当前线程"""
        self.wait = {
            "kind": kind,
            "prompt": prompt,
            "options": list(options),
            "answer": None,
        }
        if self._on_wait is not None:
            self._on_wait(self.wait)

    def ensure_active(self):
        if self.should_stop is not None and self.should_stop():
            raise TaskCancelled()


def _retrieve_step(job, llm, ask_fn):
    """取数：构造问题、按需确认口径、失败带错误重试"""
    job.ensure_active()
    state = job.state
    tasks = state.get("tasks", [])
    question = job.question_fn(state["query"], state.get("history"))
    question = merge_user_prefs(question, job.prefs)
    # 分析任务后面还有目标确认，不做取数澄清，避免连续问两次
    if "analyze" in tasks:
        question = analysis_retrieval_question(question)
    else:
        options = state.get("clarify_options", [])
        if job.wait is not None:
            answer = job.wait.get("answer")
            if answer is None:
                return False
            job.wait = None
            question = resolve_goal(answer, options) or question
        elif options and job.interactive:
            job.notify("取数需求存在多种口径，请确认...")
            job.wait_for_user(
                "clarify", "这个取数需求不够具体，请选择要哪种口径：", options
            )
            return False
    if "chart" in tasks:
        question = chart_retrieval_question(question, state["query"])
    job.notify("正在生成并执行 SQL...")
    for attempt in range(MAX_RETRIEVAL_ATTEMPTS):
        try:
            sql, df = ask_fn(question)
        except Exception as exc:
            if attempt + 1 < MAX_RETRIEVAL_ATTEMPTS:
                job.notify("取数失败，带上错误信息重新生成 SQL...")
                question = retry_question(question, exc)
                continue
            # 取数是外部模型边界，重试用尽后清空后续任务，转成可读提示
            state["error"] = str(exc)
            state["tasks"] = []
            return True
        state["sql"] = sql
        state["df"] = convert_amounts_to_wan(df)
        return True


def _analyze_step(job, llm, ask_fn):
    """分析：目标确认与四组分析都按状态断点续跑，已完成的组不重跑"""
    job.ensure_active()
    state = job.state
    if "analysis_context" not in state:
        state["analysis_context"] = (
            format_history(state.get("history"), report=True) or "（无历史对话）"
        )
        state["data_summary"] = describe_frame(state["df"])
        state["analysis_start"] = time.perf_counter()

    if "goal" not in state:
        if not state.get("goal_asked"):
            state["goal_asked"] = True
            job.notify("正在定目标...")
            if not job.interactive:
                # 无交互入口时原问题就是目标描述，跳过候选目标建议
                state["goal"] = state["query"]
            else:
                state["goal_options"] = suggest_goals(llm, state["query"], state.get("history"))
                job.wait_for_user(
                    "goal",
                    f"本次分析目标是什么？（原始问题：{state['query']}）",
                    state["goal_options"],
                )
                return False
        else:
            answer = job.wait.get("answer") if job.wait else None
            if answer is None:
                return False
            job.wait = None
            goal = resolve_goal(answer, state.get("goal_options", []))
            if not goal:
                goal = llm(GOAL_PROMPT.format(query=state["query"])).strip()
            state["goal"] = goal

    if "steps" not in state:
        state["steps"] = [
            {
                "step": "定目标",
                "output": state["goal"],
                "elapsed": time.perf_counter() - state["analysis_start"],
            }
        ]
        state["analysis_group"] = 0

    while state["analysis_group"] < len(ANALYSIS_STEP_GROUPS):
        job.ensure_active()
        if job.paused:
            return False
        group_name, _ = ANALYSIS_STEP_GROUPS[state["analysis_group"]]
        job.notify(f"正在{group_name}...")
        _run_analysis_group(
            llm,
            state,
            state["analysis_group"],
            stream=job.llm_stream,
            on_token=job._on_token,
        )
        state["analysis_group"] += 1

    state["report"] = state["steps"][-1]["output"]
    state["confidence"] = extract_confidence(state["report"])
    state["report_path"] = save_report(
        state["query"],
        state["goal"],
        state["report"],
        state.get("confidence"),
        out_dir=job.report_dir or REPORT_DIR,
    )
    return True


def _chart_step(job, llm, ask_fn):
    """图表：按列计划生成 echarts 配置"""
    job.ensure_active()
    state = job.state
    specs = plan_chart_columns(state["df"], state["query"])
    df = state["df"]
    x_name = next(
        (str(col) for col in df.columns if not pd.api.types.is_numeric_dtype(df[col])), "序号"
    )
    options = []
    titles = []
    for columns in specs:
        title = chart_title(state["query"], columns, x_name, multi=len(specs) > 1)
        titles.append(title)
        options.append(build_chart_option(df, title=title, columns=columns))
    state["chart_options"] = options
    state["chart_titles"] = titles
    return True


def _month_end(year, month):
    return date(year, month, calendar.monthrange(year, month)[1])


def parse_report_period(query):
    """解析报告周期，返回 (period, error)

    周报：单个日期取所在自然周（周一至周日）；月报：单个日期取所在自然月，
    两个日期按给定区间；月报只给年月（如 2026年9月）时取整月。
    """
    text = query or ""
    if "月报" in text:
        kind = "month"
    elif "周报" in text:
        kind = "week"
    else:
        return None, "请说明要生成周报还是月报。"

    dates = []
    for year, month, day in REPORT_DATE.findall(text):
        try:
            dates.append(date(int(year), int(month), int(day)))
        except ValueError:
            return None, f"日期无效：{year}-{month}-{day}"

    if len(dates) >= 2:
        start, end = dates[0], dates[1]
        if end < start:
            return None, "结束日期早于开始日期。"
        if kind == "month" and (
            start.day != 1 or (start.year, start.month) != (end.year, end.month)
        ):
            return None, "月报区间必须从当月 1 日开始，且起止日期在同一个月。"
        return {"kind": kind, "start": start, "end": end}, None

    if dates:
        day = dates[0]
        if kind == "week":
            start = day - timedelta(days=day.weekday())
            end = start + timedelta(days=6)
        else:
            start = day.replace(day=1)
            end = _month_end(day.year, day.month)
        return {"kind": kind, "start": start, "end": end}, None

    months = [(int(year), int(month)) for year, month in REPORT_MONTH.findall(text)]
    if months and kind == "month":
        year, month = months[0]
        if not 1 <= month <= 12:
            return None, f"月份无效：{year}-{month}"
        return {"kind": "month", "start": date(year, month, 1), "end": _month_end(year, month)}, None

    return (
        None,
        "请给出具体日期，例如「生成 2026-09-21 的周报」或「生成 2026年9月的月报」。",
    )


def _report_script(*parts):
    return os.path.join(REPORT_ROOT, *parts)


def _run_report_script(step, script, *args):
    """运行报告流水线脚本，失败时抛出带最后一行输出的异常"""
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    result = subprocess.run(
        [sys.executable, script, *args],
        cwd=BASE_DIR,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    if result.returncode == 0:
        return
    lines = (result.stderr or result.stdout or "").strip().splitlines()
    detail = "；".join(lines[-3:]) if lines else f"退出码 {result.returncode}"
    raise RuntimeError(f"{step}失败：{detail}")


def _copy_deck_files(kind, start, end, work_dir, report_dir):
    """复制 PPTX/PDF 到报告目录，文件名带上周期"""
    label = "周报" if kind == "week" else "月报"
    sources = (
        ("PPTX", os.path.join(work_dir, f"{kind}_pptx_compact", "deck.pptx"), "deck.pptx"),
        ("PDF", os.path.join(work_dir, f"{kind}_compact", "deck.pdf"), "deck.pdf"),
    )
    files = []
    for name, source, suffix in sources:
        target = f"{kind}_{start}_{end}_{suffix}"
        shutil.copyfile(source, os.path.join(report_dir, target))
        files.append({"label": f"{label} {name}", "name": target})
    return files


def _report_label(kind):
    return "周报" if kind == "week" else "月报"


def _report_paths(state):
    period = state["report_period"]
    return (
        period["kind"],
        period["start"].isoformat(),
        period["end"].isoformat(),
    )


def _report_deck_path(state):
    kind, start, end = _report_paths(state)
    return os.path.join(
        state["report_work_dir"], f"{kind}_deck_compact_{start}_{end}.json"
    )


def _report_run_pipeline(job, state, page_plan_path=None):
    """运行报告流水线；传入计划文件时先应用页面修改再渲染"""
    kind, _, _ = _report_paths(state)
    label = _report_label(kind)
    job.notify(f"正在生成{label}版面并渲染 PPTX/PDF...")
    runner = _report_script(
        "run_week_report.py" if kind == "week" else "run_month_report.py"
    )
    args = ["--snapshot", state["report_snapshot"], "--out-dir", state["report_work_dir"]]
    if page_plan_path:
        args += ["--page-plan", page_plan_path]
    _run_report_script("生成报告", runner, *args)


def _report_cleanup(state):
    work_dir = state.pop("report_work_dir", None)
    if work_dir:
        shutil.rmtree(work_dir, ignore_errors=True)


def _report_publish(job, updated=False, message=None):
    """把当前产物复制到报告目录，生成可下载文件清单

    生成完成后立即调用，让用户先下载查看；后续修改会覆盖同名文件。
    """
    state = job.state
    kind, start, end = _report_paths(state)
    label = _report_label(kind)
    report_dir = job.report_dir or REPORT_DIR
    os.makedirs(report_dir, exist_ok=True)
    state["deck_files"] = _copy_deck_files(
        kind, start, end, state["report_work_dir"], report_dir
    )
    if message:
        state["report_message"] = message
    elif updated:
        state["report_message"] = (
            f"已按你的要求更新{label}（{start} 至 {end}），可下载 PPTX 与 PDF。"
        )
    else:
        state["report_message"] = f"已生成{label}（{start} 至 {end}），可下载 PPTX 与 PDF。"


def _report_finish(job, updated=False, message=None):
    """发布当前产物并清理临时工作目录"""
    _report_publish(job, updated=updated, message=message)
    _report_cleanup(job.state)


def _report_answer(job):
    """取出等待中的用户答复并清空等待点，仍在等待时返回 None"""
    if job.wait is None:
        return None
    answer = job.wait.get("answer")
    if answer is None:
        return None
    job.wait = None
    return str(answer).strip()


def _report_declined(answer):
    return "不需要" in answer or "不改" in answer or "不用" in answer


def _report_confirmed(answer):
    return "确认" in answer or answer in ("好", "好的", "可以", "行")


def _report_ask_request(job):
    state = job.state
    state["report_stage"] = "ask_request"
    job.wait_for_user(
        "report_request",
        "请描述要新增或修改的页面：可以说明页面标题、要点内容和表格的列与数据，"
        "或指出要修改哪一页的哪段文字。",
        REPORT_REQUEST_OPTIONS,
    )
    return False


def _report_prepare(job):
    """首次生成报告，完成后询问是否需要修改页面"""
    state = job.state
    period = state.get("report_period")
    if period is None:
        period, error = parse_report_period(state["query"])
        if error:
            state["error"] = error
            state["error_stage"] = "report"
            state["tasks"] = []
            return True
        state["report_period"] = period

    kind, start, end = _report_paths(state)
    label = _report_label(kind)
    work_dir = tempfile.mkdtemp(prefix=f"report_{kind}_")
    state["report_work_dir"] = work_dir
    state["report_snapshot"] = os.path.join(work_dir, f"{kind}_{start}_{end}", "raw.json")
    state["report_round"] = 0
    state["report_plan_failures"] = 0

    job.notify(f"正在生成 {start} 至 {end} 的{label}：取数中...")
    snapshot_script = _report_script(
        "pipeline",
        "fetch_snapshot.py" if kind == "week" else "build_month_snapshot.py",
    )
    _run_report_script(
        "取数", snapshot_script, "--start", start, "--end", end, "--out-dir", work_dir
    )

    job.ensure_active()
    _report_run_pipeline(job, state)

    if not job.interactive:
        _report_finish(job)
        return True
    _report_publish(job)
    state["report_stage"] = "ask_modify"
    job.notify(f"{label}已生成，可先下载查看。")
    job.wait_for_user(
        "report_modify",
        f"{label}已生成（{start} 至 {end}），请先下载 PPTX 与 PDF 查看。\n需要修改或新增页面吗？",
        REPORT_MODIFY_OPTIONS,
    )
    return False


def build_page_plan(llm, deck, state, request):
    """让模型把用户需求整理成页面修改计划，并做结构校验"""
    period = state["report_period"]
    kind, start, end = _report_paths(state)
    pages_text, fields_text = deck_catalog(deck)
    prompt = PAGE_PLAN_PROMPT.format(
        label=_report_label(kind),
        start=start,
        end=end,
        pages=pages_text,
        fields=fields_text,
        request=request,
    )
    return validate_plan(_json_from_text(llm(prompt)), deck)


def _report_plan(job, llm, request):
    """根据用户描述生成页面修改方案，并请用户确认"""
    state = job.state
    job.notify("正在整理页面修改方案...")
    with open(_report_deck_path(state), encoding="utf-8") as handle:
        deck = json.load(handle)
    try:
        plan = build_page_plan(llm, deck, state, request)
    except PlanError as exc:
        state["report_plan_failures"] += 1
        if state["report_plan_failures"] >= MAX_REPORT_PLAN_FAILURES:
            _report_finish(
                job,
                updated=state["report_round"] > 0,
                message=f"没能整理出可执行的页面修改（{exc}），已保留当前报告。",
            )
            return True
        job.wait_for_user(
            "report_request",
            f"没能整理出页面修改方案：{exc}\n"
            "请再具体描述一次，例如说明页面标题、要点或表格的列与数据。",
            REPORT_REQUEST_OPTIONS,
        )
        return False
    state["report_plan"] = plan
    state["report_stage"] = "ask_confirm"
    job.wait_for_user(
        "report_confirm",
        f"{describe_plan(plan)}\n\n确认按以上方案修改吗？",
        ("确认修改", "重新描述"),
    )
    return False


def _report_apply(job):
    """应用计划并重新渲染，随后继续询问是否还要修改"""
    state = job.state
    plan_path = os.path.join(state["report_work_dir"], "page_plan.json")
    with open(plan_path, "w", encoding="utf-8") as handle:
        json.dump(state["report_plan"], handle, ensure_ascii=False, indent=2)
    job.notify("正在应用页面修改并重新渲染...")
    _report_run_pipeline(job, state, page_plan_path=plan_path)

    state["report_round"] += 1
    state["report_plan"] = None
    state["report_plan_failures"] = 0
    kind, _, _ = _report_paths(state)
    label = _report_label(kind)
    if not job.interactive or state["report_round"] >= MAX_REPORT_ROUNDS:
        _report_finish(job, updated=True)
        return True
    _report_publish(job, updated=True)
    state["report_stage"] = "ask_modify"
    job.wait_for_user(
        "report_modify",
        f"已更新{label}（第 {state['report_round']} 轮修改），请下载最新文件查看。\n还需要继续修改吗？",
        REPORT_MODIFY_OPTIONS,
    )
    return False


def _report_confirm(job, llm):
    """确认方案：确认后应用；用户直接补充新要求则重新整理方案"""
    answer = _report_answer(job)
    if answer is None:
        return False
    if "重新描述" in answer:
        return _report_ask_request(job)
    if not _report_confirmed(answer):
        return _report_plan(job, llm, answer)
    return _report_apply(job)


def _report_step(job, llm, ask_fn):
    """报告：生成周报/月报后进入页面自定义交互，按需新增或修改页面再重渲染"""
    state = job.state
    stage = state.get("report_stage", "prepare")
    try:
        job.ensure_active()
        if stage == "prepare":
            return _report_prepare(job)
        if stage == "ask_modify":
            answer = _report_answer(job)
            if answer is None:
                return False
            if _report_declined(answer):
                _report_finish(job, updated=state["report_round"] > 0)
                return True
            return _report_ask_request(job)
        if stage == "ask_request":
            answer = _report_answer(job)
            if answer is None:
                return False
            return _report_plan(job, llm, answer)
        if stage == "ask_confirm":
            return _report_confirm(job, llm)
        raise RuntimeError(f"未知报告阶段：{stage}")
    except TaskCancelled:
        _report_cleanup(state)
        raise
    except (RuntimeError, OSError) as exc:
        state["error"] = str(exc)
        state["error_stage"] = "report"
        state["tasks"] = []
        _report_cleanup(state)
        return True



STEP_FUNCS = {
    "retrieve": _retrieve_step,
    "analyze": _analyze_step,
    "chart": _chart_step,
    "report": _report_step,
}


def _build_answer(state):
    """按执行结果汇总给用户看的最终答复"""
    if state.get("error"):
        if state.get("error_stage") == "report":
            return f"生成报告失败：{state['error'][:300]}"
        return f"取数失败：{state['error'][:300]}\n可以换个问法，或补充时间范围后重试。"
    if state.get("deck_files"):
        return state.get("report_message") or "报告已生成。"
    if state.get("report"):
        return state["report"]
    if state.get("chart_options"):
        return f"已生成 {len(state['chart_options'])} 张图表"
    if state.get("df") is not None:
        return f"共返回 {len(state['df'])} 行数据。"
    return state.get("guide") or GUIDE


def run_until_block(job, llm, ask_fn):
    """按任务顺序执行，遇到暂停或等待确认立即返回

    步骤返回 True 表示完成、游标前进；返回 False 表示停在等待点或暂停点，
    下次调用从同一位置继续。任务全部完成后写入 state["answer"]。
    """
    state = job.state
    job.ensure_active()
    if "tasks" not in state:
        data = classify_intents(llm, state["query"], state.get("history"))
        state.update(
            intents=data["intents"],
            tasks=plan_tasks(llm, state["query"], data["intents"], state.get("history")),
            clarify_options=data["clarify_options"],
        )
    while job.cursor < len(state["tasks"]):
        if job.paused:
            return
        job.ensure_active()
        task = state["tasks"][job.cursor]
        if not STEP_FUNCS[task](job, llm, ask_fn):
            return
        job.cursor += 1
    job.ensure_active()
    # 闲聊或没有可执行任务时，让模型给一段有温度的引导，而不是直接结束
    if not state["tasks"] and not state.get("error") and "guide" not in state:
        job.notify("正在准备回复...")
        state["guide"] = chat_guide(llm, state["query"], state.get("history"))
    state["answer"] = _build_answer(state)
