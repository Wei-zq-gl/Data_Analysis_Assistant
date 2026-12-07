"""任务级评估用例：衡量 agent 的完整交付，而不只是 SQL 正确性

每条用例描述一次真实提问以及期望交付什么：
- expected_tasks：分流后的执行步骤，用于检查路由是否正确；
- expected_focus：这次任务应该回答的核心问题，供人工与 LLM 评审参考；
- source_id：取数类用例指向 eval/test_cases.py 的黄金集，复用参考 SQL 与关键列；
- slow：报告生成会调用外部脚本，默认跳过，需 --include-slow 开启；
- judge：是否需要 LLM 评审报告的 usefulness。

30 条分布：取数 10、分析 8、图表 4、报告 2、澄清 3、闲聊 3。
"""

from assistant_core import TASK_ORDER
from eval.test_cases import CASES as GOLDEN_CASES

GOLDEN_BY_ID = {case["id"]: case for case in GOLDEN_CASES}

CATEGORIES = ("取数", "分析", "图表", "报告", "澄清", "闲聊")

CASES = [
    # ============ 一、取数（10 条） ============
    {
        "id": "agent-r01",
        "category": "取数",
        "query": "2024年一整年，回收金额最多的前5个员工是谁？把金额也列出来",
        "expected_tasks": ["retrieve"],
        "expected_focus": "给出2024年全年回收金额前5的员工及对应金额",
        "source_id": "year-02",
        "max_llm_calls": 2,
    },
    {
        "id": "agent-r02",
        "category": "取数",
        "query": "2026年3月这一个月，回收金额排前5的员工是谁？",
        "expected_tasks": ["retrieve"],
        "expected_focus": "给出2026年3月回收金额前5的员工及金额",
        "source_id": "month-09",
        "max_llm_calls": 2,
    },
    {
        "id": "agent-r03",
        "category": "取数",
        "query": "2025年8月这一个月，每天回收金额是什么走势？",
        "expected_tasks": ["retrieve"],
        "expected_focus": "给出2025年8月每日回收金额的趋势数据",
        "source_id": "month-11",
        "max_llm_calls": 2,
    },
    {
        "id": "agent-r04",
        "category": "取数",
        "query": "2026年第三季度整体回收金额和金额回收率是多少？",
        "expected_tasks": ["retrieve"],
        "expected_focus": "给出2026年第三季度整体回收金额与金额回收率",
        "source_id": "quarter-15",
        "max_llm_calls": 2,
    },
    {
        "id": "agent-r05",
        "category": "取数",
        "query": "2026年8月这一个月，各员工平均触碰率怎么排？",
        "expected_tasks": ["retrieve"],
        "expected_focus": "给出2026年8月各员工平均触碰率排名",
        "source_id": "process-27",
        "max_llm_calls": 2,
    },
    {
        "id": "agent-r06",
        "category": "取数",
        "query": "2026年第三季度，各员工平均触碰率和金额回收率放一起对比下",
        "expected_tasks": ["retrieve"],
        "expected_focus": "按工号对齐给出2026年第三季度平均触碰率与金额回收率对比",
        "source_id": "join-37",
        "max_llm_calls": 2,
    },
    {
        "id": "agent-r07",
        "category": "取数",
        "query": "2025年一整年有多少员工、多少案件，回收金额一共多少？",
        "expected_tasks": ["retrieve"],
        "expected_focus": "给出2025年全年员工数、案件数、回收金额三个汇总值",
        "source_id": "year-05",
        "max_llm_calls": 2,
    },
    {
        "id": "agent-r08",
        "category": "取数",
        "query": "2025年下半年整体金额回收率和案件回收率是多少？",
        "expected_tasks": ["retrieve"],
        "expected_focus": "给出2025年下半年整体金额回收率与案件回收率",
        "source_id": "range-23",
        "max_llm_calls": 2,
    },
    {
        "id": "agent-r09",
        "category": "取数",
        "query": "2026年8月哪几个员工回收金额最多？给前五就行",
        "expected_tasks": ["retrieve"],
        "expected_focus": "给出2026年8月回收金额前5的员工",
        "source_id": "voice-53",
        "max_llm_calls": 2,
    },
    {
        "id": "agent-r10",
        "category": "取数",
        "query": "2025年一整年整体回收金额、金额回收率和案件回收率是多少？",
        "expected_tasks": ["retrieve"],
        "expected_focus": "给出2025年全年整体回收金额、金额回收率、案件回收率",
        "source_id": "year-01",
        "max_llm_calls": 2,
    },

    # ============ 二、分析（8 条） ============
    {
        "id": "agent-a01",
        "category": "分析",
        "query": "帮我分析下2026年9月各员工回收金额差异的原因",
        "expected_tasks": ["retrieve", "analyze"],
        "expected_focus": "定位2026年9月员工间回收金额差异及主要原因",
        "max_llm_calls": 6,
        "judge": True,
    },
    {
        "id": "agent-a02",
        "category": "分析",
        "query": "2026年8月各员工金额回收率差异怎么这么大？为什么",
        "expected_tasks": ["retrieve", "analyze"],
        "expected_focus": "解释2026年8月员工金额回收率差异",
        "max_llm_calls": 6,
        "judge": True,
    },
    {
        "id": "agent-a03",
        "category": "分析",
        "query": "帮我分析2025年一整年各员工案件回收率的差异",
        "expected_tasks": ["retrieve", "analyze"],
        "expected_focus": "分析2025年全年员工案件回收率差异",
        "max_llm_calls": 6,
        "judge": True,
    },
    {
        "id": "agent-a04",
        "category": "分析",
        "query": "2026年第三季度触碰率和回收金额表现不一致，为什么",
        "expected_tasks": ["retrieve", "analyze"],
        "expected_focus": "解释2026年第三季度触碰率与回收金额表现不一致",
        "max_llm_calls": 6,
        "judge": True,
    },
    {
        "id": "agent-a05",
        "category": "分析",
        "query": "帮我分析2026年9月各员工电话码差异",
        "expected_tasks": ["retrieve", "analyze"],
        "expected_focus": "分析2026年9月员工电话码差异",
        "max_llm_calls": 6,
        "judge": True,
    },
    {
        "id": "agent-a06",
        "category": "分析",
        "query": "2025年下半年各月回收金额波动，可能是什么原因",
        "expected_tasks": ["retrieve", "analyze"],
        "expected_focus": "解释2025年下半年月度回收金额波动",
        "max_llm_calls": 6,
        "judge": True,
    },
    {
        "id": "agent-a07",
        "category": "分析",
        "query": "2026年上半年渗透率低的员工有什么共同点？帮我分析下",
        "expected_tasks": ["retrieve", "analyze"],
        "expected_focus": "总结2026年上半年低渗透率员工的共同点",
        "max_llm_calls": 6,
        "judge": True,
    },
    {
        "id": "agent-a08",
        "category": "分析",
        "query": "2024年11月案件数靠前的员工，为什么回收金额也高",
        "expected_tasks": ["retrieve", "analyze"],
        "expected_focus": "解释2024年11月案件数靠前员工回收金额也高的原因",
        "max_llm_calls": 6,
        "judge": True,
    },

    # ============ 三、图表（4 条） ============
    {
        "id": "agent-c01",
        "category": "图表",
        "query": "帮我画个2026年9月各员工回收金额柱状图",
        "expected_tasks": ["retrieve", "chart"],
        "expected_focus": "生成各员工回收金额柱状图",
        "max_llm_calls": 2,
    },
    {
        "id": "agent-c02",
        "category": "图表",
        "query": "2025年每个月回收金额趋势，画个折线图",
        "expected_tasks": ["retrieve", "chart"],
        "expected_focus": "生成2025年每月回收金额折线图",
        "max_llm_calls": 2,
    },
    {
        "id": "agent-c03",
        "category": "图表",
        "query": "2026年第三季度各员工案件数，画成条形图",
        "expected_tasks": ["retrieve", "chart"],
        "expected_focus": "生成各员工案件数条形图",
        "max_llm_calls": 2,
    },
    {
        "id": "agent-c04",
        "category": "图表",
        "query": "2025年各月平均触碰率趋势，画个图",
        "expected_tasks": ["retrieve", "chart"],
        "expected_focus": "生成各月平均触碰率趋势图",
        "max_llm_calls": 2,
    },

    # ============ 四、报告（2 条，默认跳过） ============
    {
        "id": "agent-p01",
        "category": "报告",
        "query": "帮我生成2026年9月的月报",
        "expected_tasks": ["report"],
        "expected_focus": "生成2026年9月月报的PPTX与PDF",
        "max_llm_calls": 4,
        "slow": True,
    },
    {
        "id": "agent-p02",
        "category": "报告",
        "query": "帮我生成2026-09-21那周的周报",
        "expected_tasks": ["report"],
        "expected_focus": "生成2026-09-21所在周的周报PPTX与PDF",
        "max_llm_calls": 4,
        "slow": True,
    },

    # ============ 五、澄清（3 条） ============
    {
        "id": "agent-q01",
        "category": "澄清",
        "query": "看看回收情况",
        "expected_tasks": ["retrieve"],
        "expected_focus": "先澄清统计对象、指标或时间粒度，再取数",
        "max_llm_calls": 3,
        "clarify_answer": "1",
    },
    {
        "id": "agent-q02",
        "category": "澄清",
        "query": "各员工的数据",
        "expected_tasks": ["retrieve"],
        "expected_focus": "先澄清统计对象、指标或时间粒度，再取数",
        "max_llm_calls": 3,
        "clarify_answer": "1",
    },
    {
        "id": "agent-q03",
        "category": "澄清",
        "query": "业绩情况怎么样",
        "expected_tasks": ["retrieve"],
        "expected_focus": "先澄清统计对象、指标或时间粒度，再取数",
        "max_llm_calls": 3,
        "clarify_answer": "1",
    },

    # ============ 六、闲聊引导（3 条） ============
    {
        "id": "agent-h01",
        "category": "闲聊",
        "query": "你好",
        "expected_tasks": [],
        "expected_focus": "友好回应并引导用户说出具体取数、分析、图表或报告需求",
        "max_llm_calls": 3,
    },
    {
        "id": "agent-h02",
        "category": "闲聊",
        "query": "你能做什么",
        "expected_tasks": [],
        "expected_focus": "说明助手支持的能力并引导用户提出具体需求",
        "max_llm_calls": 3,
    },
    {
        "id": "agent-h03",
        "category": "闲聊",
        "query": "今天天气怎么样",
        "expected_tasks": [],
        "expected_focus": "说明超出能力范围并引导用户提出业务需求",
        "max_llm_calls": 3,
    },
]


def reference_for(case):
    """取数类用例对应的黄金集条目；其他类别返回 None"""
    source_id = case.get("source_id")
    return GOLDEN_BY_ID.get(source_id) if source_id else None


def validate_cases(cases=None):
    """结构性校验：字段齐全、id 唯一、任务顺序合法、引用存在

    参考 SQL 的可执行性由 run_agent_eval.py --validate 复用 local_replay 校验。
    """
    cases = list(cases or CASES)
    problems = []
    seen = set()
    for case in cases:
        case_id = case.get("id") or "<缺少 id>"
        for field in ("id", "category", "query", "expected_focus"):
            if field not in case or case[field] in (None, ""):
                problems.append(f"{case_id}：缺少 {field}")
        if "expected_tasks" not in case:
            problems.append(f"{case_id}：缺少 expected_tasks")
        if case_id in seen:
            problems.append(f"{case_id}：id 重复")
        seen.add(case_id)

        category = case.get("category")
        if category not in CATEGORIES:
            problems.append(f"{case_id}：未知类别 {category}")

        tasks = case.get("expected_tasks")
        if not isinstance(tasks, list):
            problems.append(f"{case_id}：expected_tasks 必须是列表")
        else:
            unknown = [task for task in tasks if task not in TASK_ORDER]
            if unknown:
                problems.append(f"{case_id}：未知任务 {unknown}")
            ordered = [task for task in TASK_ORDER if task in tasks]
            if tasks != ordered:
                problems.append(f"{case_id}：任务顺序应为 {ordered}")

        source_id = case.get("source_id")
        if source_id:
            if source_id not in GOLDEN_BY_ID:
                problems.append(f"{case_id}：黄金集引用不存在 {source_id}")
            if category != "取数":
                problems.append(f"{case_id}：只有取数类用例可以引用黄金集")

        calls = case.get("max_llm_calls")
        if not isinstance(calls, int) or calls <= 0:
            problems.append(f"{case_id}：max_llm_calls 必须是正整数")

    return {"total": len(cases), "invalid": problems}
