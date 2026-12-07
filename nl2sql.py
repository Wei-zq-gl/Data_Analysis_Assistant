"""NL2SQL：模型输出结构化意图 spec，由代码按注册表生成 SQL

聚合口径（回收率、月均金额等）只写在注册表里，模型只选择指标、维度与过滤条件，
不参与 SQL 拼装，避免「结果像样但算错」的静默错误。
"""

import json
import random
import re
import sqlite3
import sys
import threading
import time
from collections import OrderedDict
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import pandas as pd
from openai import APIConnectionError, APITimeoutError, OpenAI

from config import (
    DATA_DB_PATH,
    DEFAULT_MODEL,
    LLM_BASE_URL,
    THINKING_DISABLED,
    llm_api_key,
)

# 常用过滤与关联列的索引：日期列支持范围查询，工号列支持分组与两表关联
INDEX_STATEMENTS = [
    "CREATE INDEX IF NOT EXISTS idx_过程_日期 ON 过程数据_员工过程(日期)",
    "CREATE INDEX IF NOT EXISTS idx_过程_工号 ON 过程数据_员工过程(工号)",
    "CREATE INDEX IF NOT EXISTS idx_业绩_日期 ON 结果指标汇总_员工业绩(日期)",
    "CREATE INDEX IF NOT EXISTS idx_业绩_工号 ON 结果指标汇总_员工业绩(工号)",
]


def create_client():
    """按配置创建 OpenAI 兼容客户端，Key 缺失时直接报错"""
    return OpenAI(base_url=LLM_BASE_URL, api_key=llm_api_key())


def ensure_indexes(db_path):
    """给常用过滤与关联列建索引，已存在则跳过"""
    conn = sqlite3.connect(db_path)
    try:
        for statement in INDEX_STATEMENTS:
            conn.execute(statement)
        conn.commit()
    finally:
        conn.close()


def _connect(db_path):
    """以只读方式打开数据库；取数只读，多连接可并发"""
    return sqlite3.connect(f"{Path(db_path).resolve().as_uri()}?mode=ro", uri=True)


def load_ddls(db_path=DATA_DB_PATH):
    """读取所有业务表的建表语句；索引 DDL 对写 SQL 没有参考价值，不带入提示词"""
    conn = _connect(db_path)
    try:
        rows = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND sql IS NOT NULL"
        ).fetchall()
    finally:
        conn.close()
    return [row[0] for row in rows]


class RetrievalError(ValueError):
    """取数失败，附带已生成的 SQL，上层可带着它重新生成"""

    def __init__(self, message, sql=""):
        super().__init__(message)
        self.sql = sql


class SpecError(ValueError):
    """模型输出的 spec 不合法；消息里带字段名与合法取值范围，便于回传模型修正"""


# 模型偶尔用 markdown 代码块包裹 JSON，去掉围栏后再解析
CODE_FENCE = re.compile(r"^```(?:json|sql|sqlite)?\s*(.*?)```$", re.S | re.I)


def _strip_code_fence(text):
    """去掉模型偶尔加上的 markdown 代码块围栏"""
    content = (text or "").strip()
    fenced = CODE_FENCE.match(content)
    return fenced.group(1).strip() if fenced else content


# 模型调用统一封装：并发闸门 + 有限重试，Web 与取数共用
LLM_MAX_ATTEMPTS = 5
LLM_CONCURRENCY = 8
RETRY_BASE_DELAY = 1.0
_LLM_SEMAPHORE = threading.Semaphore(LLM_CONCURRENCY)
_CLIENT = None
_CLIENT_LOCK = threading.Lock()


class LLMError(RuntimeError):
    """模型调用在重试后仍然失败"""


def get_client():
    """惰性创建并复用 OpenAI 兼容客户端"""
    global _CLIENT
    with _CLIENT_LOCK:
        if _CLIENT is None:
            _CLIENT = create_client()
        return _CLIENT


def _retryable(exc):
    """只重试限流、服务端错误与连接/超时；其他 4xx 属于配置或请求错误"""
    status = getattr(exc, "status_code", None)
    if status is not None:
        return status == 429 or status >= 500
    return isinstance(
        exc, (APIConnectionError, APITimeoutError, TimeoutError, ConnectionError)
    )


def _complete(prompt, client=None, model=DEFAULT_MODEL, temperature=None):
    """统一模型调用：每次尝试占用并发闸门，退避 1/2/4/8 秒后重试"""
    client = client or get_client()
    kwargs = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "extra_body": THINKING_DISABLED,
    }
    if temperature is not None:
        kwargs["temperature"] = temperature
    for attempt in range(1, LLM_MAX_ATTEMPTS + 1):
        try:
            with _LLM_SEMAPHORE:
                response = client.chat.completions.create(**kwargs)
            return response.choices[0].message.content
        except Exception as exc:
            if not _retryable(exc):
                raise
            if attempt >= LLM_MAX_ATTEMPTS:
                raise LLMError(f"模型调用重试 {LLM_MAX_ATTEMPTS} 次仍失败：{exc}") from exc
            time.sleep(RETRY_BASE_DELAY * 2 ** (attempt - 1) + random.uniform(0, 0.5))


def chat(prompt, client=None, temperature=None):
    """Web 与服务共用的一次问答调用；取数传 temperature=0 保证可复现"""
    return _complete(prompt, client=client, temperature=temperature)


def chat_stream(prompt, client=None):
    """流式模型调用：与 chat 共用并发闸门

    尚未产出任何内容时可按网络错误重试；已经吐出 token 后失败直接报错，
    避免重试造成重复输出。
    """
    client = client or get_client()
    kwargs = {
        "model": DEFAULT_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "extra_body": THINKING_DISABLED,
        "stream": True,
    }
    for attempt in range(1, LLM_MAX_ATTEMPTS + 1):
        emitted = False
        try:
            with _LLM_SEMAPHORE:
                response = client.chat.completions.create(**kwargs)
                for chunk in response:
                    # 部分兼容服务会推送只有 usage 的空 choices 分片，跳过即可
                    if not chunk.choices:
                        continue
                    text = chunk.choices[0].delta.content
                    if text:
                        emitted = True
                        yield text
            return
        except Exception as exc:
            if not _retryable(exc):
                raise
            if emitted:
                raise LLMError(f"流式输出中断：{exc}") from exc
            if attempt >= LLM_MAX_ATTEMPTS:
                raise LLMError(f"模型调用重试 {LLM_MAX_ATTEMPTS} 次仍失败：{exc}") from exc
            time.sleep(RETRY_BASE_DELAY * 2 ** (attempt - 1) + random.uniform(0, 0.5))


# 业务口径说明：模型不看数据也能知道指标含义与必须加的过滤条件
BUSINESS_DOCS = [
    """
    数据表「过程数据_员工过程」的业务定义：
    - 每名员工每天一行，覆盖 2024-01-01 至 2026-09-30，工号格式 N0201xx，共 28 名员工。
    - 「触碰率」：均值 0.751，为比率型指标。
    - 「渗透率」：均值 2.399，超过 1，不是比率，而是次数/户数类的指标。
    - 「电话码」：均值 149.97，为次数类指标。
    - 约 30.87% 的行三列（触碰率/渗透率/电话码）同时为空，代表未出勤/无数据日。
      任何基于过程数据的分析，都必须先过滤掉这三列同时为空的行，否则会严重低估员工表现。
    - 看某个月的过程指标是月均值：分子是当月该指标累加，分母是当月该指标大于 0 且不为空的行数。
      例如「触碰率」= SUM(触碰率) / COUNT(触碰率 > 0 且不为空)，渗透率、电话码按各自口径同样计算，
      不能先按天求平均再对日均值平均。
    """,
    """
    数据表「结果指标汇总_员工业绩」的业务定义：
    - 一行一案件，案件号已脱敏（如 ***433531***），共 52404 个案件。
    - 「是否回收」：'是' 14812 件（27.4%），'否' 39031 件（72.6%）。
    - 「出催金额」：仅在「是否回收 = 是」的案件上有值；查询回收金额时必须加过滤条件。
    - 「期初金额」范围 1015 ~ 499970，均值约 222315。
    - 两张表的工号完全一致，可通过「工号」关联；「日期」也可作为关联键，但需注意过程表一行一员工一天、
      业绩表一行一案件，直接按日期关联会造成扇出。
    """,
    """
    「回收率」口径：
    - 回收率 = 回收金额 / 总期初金额。回收金额 = SUM(出催金额)，
      因为「出催金额」只在「是否回收 = '是'」的案件上有值，且这些案件的出催金额等于期初金额（全额回收）；
      分母必须是全部案件的 SUM(期初金额)，不能加「是否回收 = '是'」过滤，否则分子分母口径不一致。
    - 金额口径的整体回收率约 27.6%。
    """,
]

# ---------------------------------------------------------------- 指标与维度注册表

PROCESS_TABLE = "过程数据_员工过程"
BUSINESS_TABLE = "结果指标汇总_员工业绩"

# 聚合口径只在这里定义，模型看不到公式，只能选择指标 key
METRICS = {
    "recovery_rate": {
        "alias": "回收率",
        "table": BUSINESS_TABLE,
        "expr": "SUM(出催金额) * 1.0 / NULLIF(SUM(期初金额), 0)",
    },
    "case_recovery_rate": {
        "alias": "案件回收率",
        "table": BUSINESS_TABLE,
        "expr": "COUNT(CASE WHEN 是否回收 = '是' THEN 1 END) * 1.0 / NULLIF(COUNT(*), 0)",
    },
    "monthly_recovery_amount": {
        "alias": "月均回收金额",
        "table": BUSINESS_TABLE,
        "expr": "SUM(出催金额) / NULLIF(COUNT(DISTINCT substr(日期, 1, 7)), 0)",
    },
    "recovery_amount": {
        "alias": "回收金额",
        "table": BUSINESS_TABLE,
        "expr": "SUM(出催金额)",
    },
    "collection_amount": {
        "alias": "出催金额",
        "table": BUSINESS_TABLE,
        "expr": "SUM(出催金额)",
    },
    "opening_amount": {
        "alias": "期初金额",
        "table": BUSINESS_TABLE,
        "expr": "SUM(期初金额)",
    },
    "case_count": {
        "alias": "案件数",
        "table": BUSINESS_TABLE,
        "expr": "COUNT(*)",
    },
    "employee_count": {
        "alias": "员工数",
        "table": BUSINESS_TABLE,
        "expr": "COUNT(DISTINCT 工号)",
    },
    "touch_rate": {
        "alias": "平均触碰率",
        "table": PROCESS_TABLE,
        "expr": "SUM(触碰率) * 1.0 / NULLIF(COUNT(CASE WHEN 触碰率 > 0 THEN 1 END), 0)",
    },
    "penetration_rate": {
        "alias": "平均渗透率",
        "table": PROCESS_TABLE,
        "expr": "SUM(渗透率) * 1.0 / NULLIF(COUNT(CASE WHEN 渗透率 > 0 THEN 1 END), 0)",
    },
    "phone_code": {
        "alias": "平均电话码",
        "table": PROCESS_TABLE,
        "expr": "SUM(电话码) * 1.0 / NULLIF(COUNT(CASE WHEN 电话码 > 0 THEN 1 END), 0)",
    },
}

# 过程指标按「日期」分组时表示当天均值，别名不带「平均」
PROCESS_METRIC_KEYS = ("touch_rate", "penetration_rate", "phone_code")

# 两表都有「日期」「工号」，年份/月份由日期派生
DIMENSIONS = {
    "工号": {"expr": "工号", "tables": (BUSINESS_TABLE, PROCESS_TABLE)},
    "日期": {"expr": "substr(日期, 1, 10)", "tables": (BUSINESS_TABLE, PROCESS_TABLE)},
    "月份": {"expr": "substr(日期, 1, 7)", "tables": (BUSINESS_TABLE, PROCESS_TABLE)},
    "年份": {"expr": "substr(日期, 1, 4)", "tables": (BUSINESS_TABLE, PROCESS_TABLE)},
    "金额分箱": {
        "expr": (
            "CASE WHEN 期初金额 < 50000 THEN '小金额' "
            "WHEN 期初金额 < 150000 THEN '中金额' ELSE '大金额' END"
        ),
        "tables": (BUSINESS_TABLE,),
    },
}

# 跨表查询只允许按这些共享维度对齐，避免两表行粒度不同造成扇出
CROSS_TABLE_KEYS = ("工号", "日期", "月份", "年份")

FILTER_FIELDS = {
    "年份": {
        "expr": "substr(日期, 1, 4)",
        "type": "int",
        "tables": (BUSINESS_TABLE, PROCESS_TABLE),
    },
    "月份": {
        "expr": "substr(日期, 1, 7)",
        "type": "month",
        "tables": (BUSINESS_TABLE, PROCESS_TABLE),
    },
    "日期": {
        "expr": "substr(日期, 1, 10)",
        "type": "date",
        "tables": (BUSINESS_TABLE, PROCESS_TABLE),
    },
    "工号": {
        "expr": "工号",
        "type": "text",
        "tables": (BUSINESS_TABLE, PROCESS_TABLE),
    },
    "是否回收": {
        "expr": "是否回收",
        "type": "choice",
        "values": ("是", "否"),
        "tables": (BUSINESS_TABLE,),
    },
}

# 表级固定过滤：过程数据必须排除三列同时为空的行
TABLE_FILTERS = {
    PROCESS_TABLE: "(触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)",
}

ALLOWED_OPS = ("=", "!=", "in", "between", ">=", "<=", ">", "<")
# spec 校验失败后最多重试 2 次（首次之外）
MAX_SPEC_ATTEMPTS = 2
SPEC_SHAPE = (
    '{"metrics": ["指标key"], "dimensions": ["维度名"], '
    '"filters": [{"field": "字段", "op": "操作符", "value": "值"}], '
    '"order_by": {"field": "字段", "desc": true}, "limit": 200}'
)

# ---------------------------------------------------------------- 示例 spec

EXAMPLE_SPECS = [
    {
        "metrics": ["recovery_amount", "recovery_rate"],
        "dimensions": ["月份"],
        "filters": [{"field": "年份", "op": "=", "value": 2026}],
        "order_by": {"field": "月份", "desc": False},
        "limit": 200,
    },
    {
        "metrics": ["recovery_amount"],
        "dimensions": ["工号"],
        "filters": [],
        "order_by": {"field": "recovery_amount", "desc": True},
        "limit": 5,
    },
    {
        "metrics": ["recovery_rate", "case_recovery_rate"],
        "dimensions": [],
        "filters": [],
        "order_by": None,
        "limit": 200,
    },
    {
        "metrics": ["touch_rate", "penetration_rate", "phone_code"],
        "dimensions": ["月份"],
        "filters": [],
        "order_by": {"field": "月份", "desc": False},
        "limit": 200,
    },
    {
        "metrics": ["touch_rate", "recovery_rate"],
        "dimensions": ["工号"],
        "filters": [],
        "order_by": {"field": "touch_rate", "desc": True},
        "limit": 200,
    },
    {
        "metrics": ["touch_rate", "recovery_rate"],
        "dimensions": ["工号"],
        "filters": [{"field": "touch_rate", "op": ">", "value": 0.8}],
        "order_by": {"field": "touch_rate", "desc": True},
        "limit": 200,
    },
    {
        "metrics": ["case_count", "recovery_rate"],
        "dimensions": ["金额分箱"],
        "filters": [],
        "order_by": None,
        "limit": 200,
    },
    {
        "metrics": ["monthly_recovery_amount"],
        "dimensions": [],
        "filters": [{"field": "年份", "op": "=", "value": 2025}],
        "order_by": None,
        "limit": 200,
    },
    {
        "metrics": ["employee_count", "case_count", "recovery_amount"],
        "dimensions": [],
        "filters": [{"field": "年份", "op": "=", "value": 2025}],
        "order_by": None,
        "limit": 200,
    },
]

# 关键词 -> 示例 spec 下标（0 起），命中多条规则时按规则顺序去重，最多带 3 条
EXAMPLE_SPEC_RULES = (
    (("整体月均", "总计月均", "汇总月均"), (7,)),
    (("多少员工", "多少案件", "员工数", "员工人数", "员工数量"), (8,)),
    (("月度", "趋势", "每月", "按月", "各月", "月均"), (0, 3)),
    (("排名", "前"), (1,)),
    (("回收率",), (2, 5)),
    (("过程", "触碰", "渗透", "电话"), (3, 4)),
    (("分箱",), (6,)),
)
MAX_EXAMPLE_SPECS = 3


def select_example_specs(question):
    """按问题关键词挑选示例 spec；没有命中时用前三条通用示例"""
    text = question or ""
    picked = []
    for keywords, indexes in EXAMPLE_SPEC_RULES:
        if not any(word in text for word in keywords):
            continue
        for index in indexes:
            if index not in picked:
                picked.append(index)
    if not picked:
        picked = [0, 1, 2]
    return [EXAMPLE_SPECS[index] for index in picked[:MAX_EXAMPLE_SPECS]]


def _registry_text():
    """提示词里的可选清单：只列 key、中文名与所属表，不下发聚合公式"""
    lines = ["指标 key -> 中文名（所属表）："]
    for key, meta in METRICS.items():
        lines.append(f"- {key} -> {meta['alias']}（{meta['table']}）")
    lines.append("维度（dimensions）：" + "、".join(DIMENSIONS))
    lines.append("跨表共享维度（指标来自两张表时只能用这些维度）：" + "、".join(CROSS_TABLE_KEYS))
    lines.append("过滤字段（filters.field）：")
    for name, meta in FILTER_FIELDS.items():
        lines.append(f"- {name}（{meta['type']}）")
    lines.append(
        "- 过滤字段也可以是「已选指标 key」或其中文名，表示对聚合结果过滤（编译成 HAVING）"
    )
    lines.append("操作符（filters.op）：" + " / ".join(ALLOWED_OPS))
    return "\n".join(lines)


SPEC_PROMPT = """你是业绩数据分析AI助手。请把用户问题转换成 JSON 查询意图（spec），不要输出 SQL。

表结构：
{ddls}

业务口径：
{docs}

{registry}

参考 spec：
{examples}

输出要求：
- 只输出一个 JSON 对象，不要解释文字，不要 markdown 代码块；
- 结构：{shape}
- metrics 必填且只能取指标清单里的 key；同一次查询的指标通常属于同一张表；
- metrics 要覆盖问题里提到的每个指标：问「多少员工/多少人」用 employee_count，问「多少案件」用 case_count，
  问「回收金额」用 recovery_amount；一句话里出现多个指标时必须全部保留，不能只返回其中一部分；
- 指标来自两张表时表示跨表对比：dimensions 必须非空且只能使用跨表共享维度，
  两张表会各自按共享维度聚合后再 LEFT JOIN；
- dimensions、filters、order_by 都可省略；limit 省略时默认按维度决定：含「日期」维度 5000，其余 200；
- filters.field 取过滤字段名时过滤原始行；取已选指标 key 或中文名时过滤聚合结果（如「平均触碰率大于 0.8」）；
- filters 的值类型：年份为整数，月份写成 YYYY-MM，日期写成 YYYY-MM-DD，工号为字符串，是否回收只能取 是/否；
  op 为 in 或 between 时 value 用数组；
- 「整体/总计/汇总」类问题（如「整体月均回收金额」）不要加任何分组维度，只返回一行；
- 追问中的「改成按月看 / 换成按员工看」是替换分组维度，用新维度替换旧的，不要同时保留两个维度。

问题：{question}{hint}"""


def build_spec_prompt(question, ddls, hint=""):
    """拼装 spec 提示词：表结构 + 全部业务口径 + 注册表清单 + 命中的示例 spec"""
    return SPEC_PROMPT.format(
        ddls="\n\n".join(ddls),
        docs="\n\n".join(doc.strip() for doc in BUSINESS_DOCS),
        registry=_registry_text(),
        examples="\n\n".join(
            json.dumps(spec, ensure_ascii=False, indent=2)
            for spec in select_example_specs(question)
        ),
        shape=SPEC_SHAPE,
        question=question,
        hint=hint,
    )


def parse_spec(content):
    """从模型回复里截出 JSON spec；非 JSON 或缺 metrics 时抛 SpecError"""
    text = _strip_code_fence(content)
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise SpecError(f"模型没有返回 JSON spec：{text[:200]}；期望结构：{SPEC_SHAPE}")
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError as exc:
        raise SpecError(f"spec 不是合法 JSON：{exc}；期望结构：{SPEC_SHAPE}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("metrics"), list):
        raise SpecError(f"spec 缺少 metrics 数组；期望结构：{SPEC_SHAPE}")
    return data


def generate_spec(question, client=None, db_path=DATA_DB_PATH, hint=""):
    """让模型输出结构化意图，返回解析后的 spec；解析失败抛 SpecError"""
    prompt = build_spec_prompt(question, load_ddls(db_path), hint=hint)
    return parse_spec(chat(prompt, client=client, temperature=0))


# ---------------------------------------------------------------- spec 校验


def _metric_key(name):
    """指标 key 或中文别名统一映射到 key；未知指标抛 SpecError"""
    if name in METRICS:
        return name
    for key, meta in METRICS.items():
        if name == meta["alias"]:
            return key
    raise SpecError(f"未知指标：{name!r}；合法指标：{', '.join(METRICS)}")


def _check_filter_value(field, value):
    """按字段类型校验过滤值，报错信息带字段名与合法格式"""
    meta = FILTER_FIELDS[field]
    kind = meta["type"]
    if kind == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            raise SpecError(f"过滤字段 {field} 的值 {value!r} 不是整数，例如 2026")
        return
    if kind == "month":
        if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}", value):
            raise SpecError(f"过滤字段 {field} 的值 {value!r} 不是 YYYY-MM 字符串，例如 2026-09")
        return
    if kind == "date":
        if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise SpecError(f"过滤字段 {field} 的值 {value!r} 不是 YYYY-MM-DD 字符串")
        return
    if kind == "choice":
        if value not in meta["values"]:
            raise SpecError(
                f"过滤字段 {field} 的值 {value!r} 只能是 {' / '.join(meta['values'])}"
            )
        return
    if not isinstance(value, str) or not value.strip():
        raise SpecError(f"过滤字段 {field} 的值 {value!r} 不是非空字符串")


def _check_metric_filter_value(key, value):
    """指标过滤是数值比较，值必须是数字"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SpecError(f"指标 {key} 的过滤值 {value!r} 不是数字")


def validate_spec(spec):
    """纯函数：校验并规范化 spec，失败抛 SpecError，不触网也不读写数据库"""
    if not isinstance(spec, dict):
        raise SpecError(f"spec 必须是 JSON 对象；期望结构：{SPEC_SHAPE}")

    raw_metrics = spec.get("metrics")
    if not isinstance(raw_metrics, list) or not raw_metrics:
        raise SpecError(f"metrics 不能为空数组；合法指标：{', '.join(METRICS)}")
    metrics = []
    for name in raw_metrics:
        key = _metric_key(name)
        if key not in metrics:
            metrics.append(key)
    tables = {METRICS[key]["table"] for key in metrics}
    cross_table = len(tables) > 1

    raw_dimensions = spec.get("dimensions") or []
    if not isinstance(raw_dimensions, list):
        raise SpecError("dimensions 必须是数组")
    dimensions = []
    for name in raw_dimensions:
        if name not in DIMENSIONS:
            raise SpecError(f"未知维度：{name!r}；合法维度：{', '.join(DIMENSIONS)}")
        if cross_table and name not in CROSS_TABLE_KEYS:
            raise SpecError(
                f"跨表查询不支持维度 {name!r}；只能用共享维度：{'、'.join(CROSS_TABLE_KEYS)}"
            )
        if not tables <= set(DIMENSIONS[name]["tables"]):
            raise SpecError(f"维度 {name} 与所选指标的表不兼容")
        if name not in dimensions:
            dimensions.append(name)
    if cross_table and not dimensions:
        raise SpecError(
            f"跨表查询必须按共享维度分组（{'、'.join(CROSS_TABLE_KEYS)}），否则无法对齐两张表"
        )

    raw_filters = spec.get("filters") or []
    if not isinstance(raw_filters, list):
        raise SpecError("filters 必须是数组")
    filters = []
    for index, item in enumerate(raw_filters):
        if not isinstance(item, dict):
            raise SpecError(f"filters[{index}] 必须是对象")
        field = item.get("field")
        op = item.get("op")
        value = item.get("value")
        if op not in ALLOWED_OPS:
            raise SpecError(
                f"filters[{index}].op 非法：{op!r}；合法操作符：{' / '.join(ALLOWED_OPS)}"
            )
        if field in FILTER_FIELDS:
            if not tables & set(FILTER_FIELDS[field]["tables"]):
                raise SpecError(f"过滤字段 {field} 与所选指标的表不兼容")
            checker = lambda single, name=field: _check_filter_value(name, single)
        else:
            try:
                metric_key = _metric_key(field)
            except SpecError as exc:
                raise SpecError(
                    f"filters[{index}].field 未知：{field!r}；"
                    f"合法字段：{', '.join(FILTER_FIELDS)}，或已选指标 key"
                ) from exc
            if metric_key not in metrics:
                raise SpecError(f"filters[{index}].field 只能用已选指标或过滤字段：{field!r}")
            field = metric_key
            checker = lambda single, key=metric_key: _check_metric_filter_value(key, single)
        if op in ("in", "between"):
            if not isinstance(value, list):
                raise SpecError(f"filters[{index}].value 在 op={op} 时必须是数组")
            if op == "between" and len(value) != 2:
                raise SpecError(f"filters[{index}].value 在 op=between 时必须是两个值")
            if op == "in" and not value:
                raise SpecError(f"filters[{index}].value 在 op=in 时不能是空数组")
            for single in value:
                checker(single)
        else:
            checker(value)
        filters.append({"field": field, "op": op, "value": value})

    order_by = spec.get("order_by")
    if order_by is not None:
        if not isinstance(order_by, dict) or "field" not in order_by:
            raise SpecError(
                "order_by 必须是包含 field 的对象，例如 {\"field\": \"回收金额\", \"desc\": true}"
            )
        field = order_by["field"]
        if field in DIMENSIONS:
            resolved = field
        else:
            try:
                resolved = _metric_key(field)
            except SpecError as exc:
                raise SpecError(
                    f"order_by.field 必须是已选指标或维度，当前为 {field!r}"
                ) from exc
            if resolved not in metrics:
                raise SpecError(f"order_by.field 不是已选指标：{field!r}")
        order_by = {"field": resolved, "desc": bool(order_by.get("desc", True))}

    limit = spec.get("limit")
    if limit is None:
        # 日期维度是明细粒度，行数天然大；其余维度按分组数给默认值
        limit = 5000 if "日期" in dimensions else 200
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 10000:
        raise SpecError(f"limit 必须是 1-10000 的整数，当前为 {limit!r}")

    return {
        "metrics": metrics,
        "dimensions": dimensions,
        "filters": filters,
        "order_by": order_by,
        "limit": limit,
    }


# ---------------------------------------------------------------- SQL 拼装


# 生成后自检只允许注册表里的业务表
ALLOWED_TABLES = {meta["table"] for meta in METRICS.values()}


def _check_sql(sql):
    """生成后自检：单语句、无分号、只引用白名单表、只允许白名单表之间的 LEFT JOIN"""
    if ";" in sql:
        raise RetrievalError("生成的 SQL 含分号，拒绝执行", sql=sql)
    if not re.match(r"^SELECT\b", sql, re.I):
        raise RetrievalError("生成的 SQL 不是 SELECT", sql=sql)
    if re.search(
        r"\b(INSERT|UPDATE|DELETE|ATTACH|PRAGMA|UNION|DROP|ALTER|CREATE|VACUUM)\b",
        sql,
        re.I,
    ):
        raise RetrievalError("生成的 SQL 含不允许的关键字", sql=sql)
    if re.search(r"\b(RIGHT|FULL|CROSS|OUTER)\s+JOIN\b", sql, re.I):
        raise RetrievalError("生成的 SQL 只允许 LEFT JOIN", sql=sql)
    for match in re.finditer(r"\bJOIN\b", sql, re.I):
        if not sql[: match.start()].rstrip().upper().endswith("LEFT"):
            raise RetrievalError("生成的 SQL 只允许 LEFT JOIN", sql=sql)
    for name in re.findall(r"\b(?:FROM|JOIN)\s+([^\s(),]+)", sql, re.I):
        if name.strip('"`[]') not in ALLOWED_TABLES:
            raise RetrievalError(f"生成的 SQL 引用了非白名单表：{name}", sql=sql)


def _metric_alias(key, dimensions):
    """过程指标按日期分组时是当天均值，别名不带「平均」"""
    alias = METRICS[key]["alias"]
    if key in PROCESS_METRIC_KEYS and tuple(dimensions) == ("日期",):
        return alias[2:] if alias.startswith("平均") else alias
    return alias


def _bound_condition(expr, op, value, cast=str):
    """把过滤条件编译成占位符表达式，值全部走参数绑定"""
    if op == "in":
        placeholders = ", ".join("?" for _ in value)
        return f"{expr} IN ({placeholders})", [cast(item) for item in value]
    if op == "between":
        return f"{expr} BETWEEN ? AND ?", [cast(item) for item in value]
    return f"{expr} {op} ?", [cast(value)]


def _select_block(metrics, dimensions, table, filters):
    """拼一张表的聚合查询（不含 ORDER BY / LIMIT），供单表查询与跨表子查询复用"""
    selections = [
        (DIMENSIONS[name]["expr"], name) for name in dimensions
    ] + [(METRICS[key]["expr"], _metric_alias(key, dimensions)) for key in metrics]

    where_parts = []
    where_params = []
    table_filter = TABLE_FILTERS.get(table)
    if table_filter:
        where_parts.append(table_filter)
    for item in filters:
        field = item["field"]
        # 指标过滤是聚合结果过滤，放到 HAVING；这里只处理原始行过滤
        if field in METRICS:
            continue
        if table not in FILTER_FIELDS[field]["tables"]:
            continue
        text, params = _bound_condition(
            FILTER_FIELDS[field]["expr"], item["op"], item["value"]
        )
        where_parts.append(text)
        where_params.extend(params)

    having_parts = []
    having_params = []
    for item in filters:
        field = item["field"]
        if field not in METRICS or METRICS[field]["table"] != table:
            continue
        text, params = _bound_condition(
            _metric_alias(field, dimensions),
            item["op"],
            item["value"],
            cast=lambda value: value,
        )
        having_parts.append(text)
        having_params.extend(params)

    lines = ["SELECT"]
    lines.append(
        ",\n".join(f"    {expr} AS {alias}" for expr, alias in selections)
    )
    lines.append(f"FROM {table}")
    if where_parts:
        lines.append("WHERE " + " AND ".join(where_parts))
    if dimensions:
        lines.append(
            "GROUP BY " + ", ".join(DIMENSIONS[name]["expr"] for name in dimensions)
        )
    if having_parts:
        lines.append("HAVING " + " AND ".join(having_parts))
    return "\n".join(lines), where_params + having_params


def _indent(text, level=1):
    """整体缩进，用于把子查询嵌进 FROM / LEFT JOIN"""
    pad = "    " * level
    return "\n".join(pad + line for line in text.splitlines())


def _order_limit(lines, order_by, alias_of, params, limit):
    """统一追加 ORDER BY 与参数化 LIMIT"""
    if order_by is not None:
        direction = "DESC" if order_by["desc"] else "ASC"
        lines.append(f"ORDER BY {alias_of(order_by['field'])} {direction}")
    lines.append("LIMIT ?")
    params.append(limit)
    return "\n".join(lines), params


def build_sql(spec):
    """按注册表拼接参数化 SQL，返回 (sql, params)

    聚合口径全部来自注册表；过滤值与 limit 全走 ? 绑定，不做字符串插值。
    """
    spec = validate_spec(spec)
    metrics = spec["metrics"]
    dimensions = spec["dimensions"]
    filters = spec["filters"]

    tables = []
    for key in metrics:
        table = METRICS[key]["table"]
        if table not in tables:
            tables.append(table)

    if len(tables) == 1:
        table = tables[0]
        metric_filters = [item for item in filters if item["field"] in METRICS]
        row_filters = [item for item in filters if item["field"] not in METRICS]
        if dimensions or not metric_filters:
            block, params = _select_block(metrics, dimensions, table, filters)
            lines = block.splitlines()
        else:
            # 无维度时聚合只有一行，指标过滤放到外层子查询
            inner, params = _select_block(metrics, dimensions, table, row_filters)
            outer_parts = []
            for item in metric_filters:
                text, extra = _bound_condition(
                    _metric_alias(item["field"], dimensions),
                    item["op"],
                    item["value"],
                    cast=lambda value: value,
                )
                outer_parts.append(text)
                params.extend(extra)
            lines = ["SELECT"]
            lines.append(",\n".join(f"    {_metric_alias(key, dimensions)}" for key in metrics))
            lines.append("FROM (")
            lines.append(_indent(inner))
            lines.append(") AS t")
            lines.append("WHERE " + " AND ".join(outer_parts))

        def alias_of(field):
            return field if field in DIMENSIONS else _metric_alias(field, dimensions)

        sql, params = _order_limit(lines, spec["order_by"], alias_of, params, spec["limit"])
        _check_sql(sql)
        return sql, params

    # 跨表：两表各按共享维度聚合，再 LEFT JOIN；左表优先放过程表，与业务直觉一致
    table_metrics = {
        table: [key for key in metrics if METRICS[key]["table"] == table]
        for table in tables
    }
    left_table = PROCESS_TABLE if PROCESS_TABLE in table_metrics else tables[0]
    right_table = next(table for table in tables if table != left_table)
    aliases = {PROCESS_TABLE: "p", BUSINESS_TABLE: "r"}
    left_alias = aliases[left_table]
    right_alias = aliases[right_table]

    left_block, params = _select_block(
        table_metrics[left_table], dimensions, left_table, filters
    )
    right_block, right_params = _select_block(
        table_metrics[right_table], dimensions, right_table, filters
    )
    params.extend(right_params)

    lines = ["SELECT"]
    outer_items = [f"    {left_alias}.{name} AS {name}" for name in dimensions]
    for key in metrics:
        alias = _metric_alias(key, dimensions)
        prefix = aliases[METRICS[key]["table"]]
        outer_items.append(f"    {prefix}.{alias} AS {alias}")
    lines.append(",\n".join(outer_items))
    lines.append("FROM (")
    lines.append(_indent(left_block))
    lines.append(f") AS {left_alias}")
    lines.append("LEFT JOIN (")
    lines.append(_indent(right_block))
    lines.append(f") AS {right_alias} ON " + " AND ".join(
        f"{left_alias}.{name} = {right_alias}.{name}" for name in dimensions
    ))

    def alias_of(field):
        if field in DIMENSIONS:
            return f"{left_alias}.{field}"
        table = METRICS[field]["table"]
        return f"{aliases[table]}.{_metric_alias(field, dimensions)}"

    sql, params = _order_limit(lines, spec["order_by"], alias_of, params, spec["limit"])
    _check_sql(sql)
    return sql, params


# ---------------------------------------------------------------- 关键词规则 spec

# P5：常见固定形态直接构造 spec，跳过模型
SUMMARY_WORDS = ("整体", "总计", "合计", "一共", "总共")
EMPLOYEE_GROUP_WORDS = ("各员工", "每个员工", "按员工", "每位员工", "各位员工")
MONTHLY_WORDS = ("月度", "每月", "按月", "各月", "月均")
DAILY_WORDS = ("每日", "按日", "每天", "日均")
# 规则只能表达整年/整月过滤，这些周期形态交回模型，避免静默丢掉时间范围
UNSUPPORTED_PERIOD_WORDS = ("季度", "半年", "截至")
RELATIVE_PERIOD = re.compile(r"今年|去年|上年|上月|本月|下月")
RANGE_PERIOD = re.compile(r"\d{4}年\s*\d{1,2}月?\s*(?:至|到)\s*\d{4}年")
BARE_MONTH = re.compile(r"(?<!\d年)(?:[一二三四五六七八九十]{1,3}|\d{1,2})月")
PROCESS_WORDS = ("过程", "触碰", "渗透", "电话")
AMOUNT_WORDS = ("金额", "回收", "期初", "出催")
METRIC_KEYWORDS = (
    ("月均回收金额", "monthly_recovery_amount"),
    ("案件回收率", "case_recovery_rate"),
    ("金额回收率", "recovery_rate"),
    ("回收率", "recovery_rate"),
    ("回收金额", "recovery_amount"),
    ("出催金额", "collection_amount"),
    ("期初金额", "opening_amount"),
    ("员工数", "employee_count"),
    ("员工人数", "employee_count"),
    ("员工数量", "employee_count"),
    ("多少员工", "employee_count"),
    ("多少名员工", "employee_count"),
    ("多少位员工", "employee_count"),
    ("几名员工", "employee_count"),
    ("几位员工", "employee_count"),
    ("人数", "employee_count"),
    ("案件数", "case_count"),
    ("案件", "case_count"),
    ("触碰率", "touch_rate"),
    ("渗透率", "penetration_rate"),
    ("电话码", "phone_code"),
)


def _matched_metrics(question):
    """按关键词命中指标；复合词优先，避免「案件回收率」再带出一条「回收率」"""
    metrics = []
    for keyword, key in METRIC_KEYWORDS:
        if keyword == "回收金额" and "月均回收金额" in question:
            continue
        if keyword in ("回收率", "案件") and "案件回收率" in question:
            continue
        if keyword in question and key not in metrics:
            metrics.append(key)
    return metrics


def _time_filters(question):
    """从问题里抽年份或月份过滤；同时出现时以更具体的月份为准"""
    month = re.search(r"(\d{4})年(\d{1,2})月", question)
    if month:
        value = f"{int(month.group(1))}-{int(month.group(2)):02d}"
        return [{"field": "月份", "op": "=", "value": value}]
    year = re.search(r"(\d{4})年", question)
    if year:
        return [{"field": "年份", "op": "=", "value": int(year.group(1))}]
    return []


def _unsupported_period(text):
    """规则无法表达的时间形态返回 True：季度、半年、区间、相对时间与不带年份的月份"""
    if any(word in text for word in UNSUPPORTED_PERIOD_WORDS):
        return True
    if RELATIVE_PERIOD.search(text) or RANGE_PERIOD.search(text):
        return True
    return bool(BARE_MONTH.search(text))


def rule_spec(question):
    """月度趋势 / 员工排名 / 汇总三类固定形态直接构造 spec；其余返回 None 交给模型

    follow_up 会把「上一轮问题：…\\n当前问题：…」拼进来，规则只解析当前问题，
    否则上一轮的「前5」会被当成本轮限制。
    """
    text = (question or "").strip()
    if "当前问题" in text:
        text = re.split(r"当前问题[:：]", text)[-1].strip()
    if not text:
        return None
    # 季度/区间等规则表达不了的周期，交给模型，避免返回缺少时间过滤的错误数据
    if _unsupported_period(text):
        return None
    # 个人明细需要从上下文提取工号，规则不覆盖，交给模型
    if re.search(r"N\d{4,}", text) or "他的" in text or "她的" in text:
        return None
    has_process = any(word in text for word in PROCESS_WORDS)
    has_amount = any(word in text for word in AMOUNT_WORDS)
    # 过程指标 + 金额指标需要跨表，规则不覆盖
    if has_process and has_amount:
        return None

    is_group = any(word in text for word in EMPLOYEE_GROUP_WORDS)
    is_rank = bool(re.search(r"前\s*\d+", text)) or (
        "排名" in text and ("员工" in text or "工号" in text)
    )
    is_monthly = any(word in text for word in MONTHLY_WORDS)
    is_daily = any(word in text for word in DAILY_WORDS)
    is_summary = any(word in text for word in SUMMARY_WORDS)
    if not (is_group or is_rank or is_monthly or is_daily or is_summary):
        return None

    metrics = _matched_metrics(text)
    if not metrics and has_process:
        metrics = list(PROCESS_METRIC_KEYS)
    if not metrics and "回收" in text:
        metrics = ["recovery_amount", "recovery_rate"]
    if not metrics:
        return None
    if len({METRICS[key]["table"] for key in metrics}) > 1:
        return None

    filters = _time_filters(text)
    if is_group or is_rank:
        order_field = "recovery_amount" if "recovery_amount" in metrics else metrics[0]
        match = re.search(r"前\s*(\d+)", text)
        return {
            "metrics": metrics,
            "dimensions": ["工号"],
            "filters": filters,
            "order_by": {"field": order_field, "desc": True},
            "limit": int(match.group(1)) if match else 200,
        }
    # 「整体月均」这类汇总优先于月度分组，否则会退化成逐月多行
    if is_summary:
        return {
            "metrics": metrics,
            "dimensions": [],
            "filters": filters,
            "order_by": None,
            "limit": 200,
        }
    if is_monthly:
        return {
            "metrics": metrics,
            "dimensions": ["月份"],
            "filters": filters,
            "order_by": {"field": "月份", "desc": False},
            "limit": 200,
        }
    if is_daily:
        return {
            "metrics": metrics,
            "dimensions": ["日期"],
            "filters": filters,
            "order_by": {"field": "日期", "desc": False},
            "limit": 5000,
        }
    return {
        "metrics": metrics,
        "dimensions": [],
        "filters": filters,
        "order_by": None,
        "limit": 200,
    }


# ---------------------------------------------------------------- 执行与缓存


def run_sql(sql, params=None, db_path=DATA_DB_PATH):
    """执行查询并返回 DataFrame；每次新建只读连接，避免跨线程共享"""
    conn = _connect(db_path)
    try:
        return pd.read_sql_query(sql, conn, params=params or [])
    finally:
        conn.close()


# 相似问题直接复用上次的 spec 与结果：进程内 LRU，服务重启即失效
SQL_CACHE_SIZE = 64
QUESTION_PUNCT = re.compile(r"[\s，。！？、；：,.!?;:…·（）()【】\[\]{}“”‘’\"']+")
_SPEC_CACHE = OrderedDict()
_CACHE_LOCK = threading.Lock()


def _normalize_question(question):
    """去掉空白与标点，让「多少案件」和「多少案件？」命中同一个缓存"""
    return QUESTION_PUNCT.sub("", question or "")


def _cache_get(key):
    with _CACHE_LOCK:
        result = _SPEC_CACHE.get(key)
        if result is None:
            return None
        _SPEC_CACHE.move_to_end(key)
        return result


def _cache_put(key, result):
    with _CACHE_LOCK:
        _SPEC_CACHE[key] = result
        _SPEC_CACHE.move_to_end(key)
        while len(_SPEC_CACHE) > SQL_CACHE_SIZE:
            _SPEC_CACHE.popitem(last=False)


def _spec_for(question, client, db_path):
    """先看固定形态规则，再让模型出 spec；校验失败带错误原文重试"""
    ruled = rule_spec(question)
    if ruled is not None:
        return validate_spec(ruled)

    hint = ""
    last_error = None
    for _ in range(MAX_SPEC_ATTEMPTS + 1):
        try:
            spec = generate_spec(question, client=client, db_path=db_path, hint=hint)
            return validate_spec(spec)
        except SpecError as exc:
            last_error = exc
            hint = f"\n\n上一次输出未通过校验：{exc}\n请只输出修正后的 JSON spec。"
    raise last_error


def retrieve(question, client=None, db_path=DATA_DB_PATH):
    """取数主流程，返回 (spec, sql, df)；供 REPL 打印 spec，也供 ask 复用"""
    key = _normalize_question(question)
    cached = _cache_get(key)
    if cached is not None:
        spec, _, df = cached
        # 命中缓存仍用 build_sql 生成 SQL，保证口径始终来自注册表
        sql, _ = build_sql(spec)
        return spec, sql, df

    spec = _spec_for(question, client, db_path)
    sql, params = build_sql(spec)
    try:
        df = run_sql(sql, params=params, db_path=db_path)
    except Exception as exc:
        # SQL 由代码生成，执行失败只可能是注册表或数据问题，不重试
        raise RetrievalError(str(exc), sql=sql) from exc
    _cache_put(key, (spec, sql, df))
    return spec, sql, df


def ask(question, client=None, db_path=DATA_DB_PATH):
    """对外保持 (sql, DataFrame) 的返回结构，调用方无需改动"""
    _, sql, df = retrieve(question, client=client, db_path=db_path)
    return sql, df


# ---------------------------------------------------------------- 取数摘要


def _format_summary_number(value, column, amount_in_wan=False):
    """摘要里的数字统一格式：比率百分比、金额万元、计数整数"""
    if value is None or pd.isna(value):
        return "—"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    name = str(column)
    if "率" in name:
        return f"{number * 100:.1f}%"
    if "电话码" in name:
        rounded = Decimal(str(number)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        return f"{int(rounded)}"
    if "金额" in name:
        if amount_in_wan:
            return f"{number:.1f} 万"
        if abs(number) >= 10000:
            return f"{number / 10000:.1f} 万"
        return f"{number:.0f}"
    if float(number).is_integer():
        return f"{int(number)}"
    return f"{number:.2f}"


def _scope_text(spec):
    """把时间/工号过滤拼成中文范围前缀"""
    if not spec:
        return ""
    parts = []
    for item in spec.get("filters", []):
        field = item.get("field")
        value = item.get("value")
        if field == "年份" and item.get("op") == "=":
            parts.append(f"{value} 年")
        elif field == "月份" and item.get("op") == "=":
            year, _, month = str(value).partition("-")
            parts.append(f"{year} 年 {int(month)} 月" if month else str(value))
        elif field == "日期" and item.get("op") == "=":
            parts.append(str(value))
        elif field == "工号" and item.get("op") == "=":
            parts.append(f"工号 {value}")
    return "".join(parts)


def _infer_dimensions(spec, df):
    """摘要用的维度：优先取 spec，缺省时按结果列名推断"""
    if spec and spec.get("dimensions"):
        return list(spec["dimensions"])
    return [str(col) for col in df.columns if str(col) in DIMENSIONS]


def summarize_result(spec, df, amount_in_wan=False):
    """按结果形态生成一段中文说明，不调用模型，数字全部由 df 计算

    amount_in_wan=True 表示传入的 DataFrame 金额列已经被上层换算成万元。
    """
    if df is None or len(df) == 0:
        return "查询未返回数据。"

    dimensions = _infer_dimensions(spec, df)
    value_columns = [
        str(col)
        for col in df.columns
        if str(col) not in dimensions and pd.api.types.is_numeric_dtype(df[col])
    ]
    scope = _scope_text(spec)

    if len(df) == 1 and not dimensions:
        items = [
            f"{col}为 {_format_summary_number(df.iloc[0][col], col, amount_in_wan)}"
            for col in value_columns[:5]
        ]
        if not items:
            return f"{scope or '当前范围'}查询返回 1 行结果。"
        return f"{scope or '当前范围'}整体：" + "，".join(items) + "。"

    if "日期" in dimensions:
        metric = value_columns[0] if value_columns else None
        involved = "、".join(dimensions + value_columns[:3])
        if metric is None:
            return f"共 {len(df)} 行，涉及 {involved}。"
        series = pd.to_numeric(df[metric], errors="coerce").dropna()
        low = _format_summary_number(series.min(), metric, amount_in_wan)
        high = _format_summary_number(series.max(), metric, amount_in_wan)
        mean = _format_summary_number(series.mean(), metric, amount_in_wan)
        return f"共 {len(df)} 行，涉及 {involved}；{metric}范围 {low}~{high}，均值 {mean}。"

    if "月份" in dimensions or "年份" in dimensions:
        time_column = "月份" if "月份" in dimensions else "年份"
        metric = value_columns[0] if value_columns else None
        if metric is None:
            return f"覆盖 {len(df)} 期。"
        ordered = df.sort_values(time_column)
        first, last = ordered.iloc[0], ordered.iloc[-1]
        peak = ordered.loc[ordered[metric].idxmax()]
        trough = ordered.loc[ordered[metric].idxmin()]
        first_value = _format_summary_number(first[metric], metric, amount_in_wan)
        last_value = _format_summary_number(last[metric], metric, amount_in_wan)
        if float(last[metric]) > float(first[metric]):
            verb = "上升到"
        elif float(last[metric]) < float(first[metric]):
            verb = "下降到"
        else:
            verb = "持平于"
        return (
            f"覆盖 {len(df)} 期，从 {first[time_column]} 的 {first_value} {verb} "
            f"{last[time_column]} 的 {last_value}，"
            f"峰值在 {peak[time_column]}（{_format_summary_number(peak[metric], metric, amount_in_wan)}），"
            f"谷值在 {trough[time_column]}（{_format_summary_number(trough[metric], metric, amount_in_wan)}）。"
        )

    label = dimensions[0] if dimensions else None
    metric = value_columns[0] if value_columns else None
    if label is None or metric is None:
        return f"共 {len(df)} 行结果。"
    ordered = df.sort_values(metric)
    top = ordered.iloc[-1]
    bottom = ordered.iloc[0]
    median = _format_summary_number(df[metric].median(), metric, amount_in_wan)
    return (
        f"共 {len(df)} 组，{metric}最高为{label} {top[label]}"
        f"（{_format_summary_number(top[metric], metric, amount_in_wan)}），"
        f"最低为{label} {bottom[label]}"
        f"（{_format_summary_number(bottom[metric], metric, amount_in_wan)}），"
        f"中位数 {median}。"
    )


def interactive(client=None, first_question=None):
    """循环问答：命令行问题作为首问，之后从控制台读取；空行或 exit/quit 退出"""
    question = first_question
    while True:
        if question is None:
            try:
                question = input("问题（回车退出）：").strip()
            except EOFError:
                break
            if not question or question.lower() in ("exit", "quit"):
                break

        try:
            spec, sql, df = retrieve(question, client=client)
        except SpecError as exc:
            # spec 解析或校验失败时不打印表格，直接给出可修正的错误
            print(f"spec 校验失败：{exc}")
        except Exception as exc:  # 单次失败不退出，继续下一问
            print(f"执行失败：{exc}")
        else:
            print(f"问题：{question}")
            print("Spec：")
            print(json.dumps(spec, ensure_ascii=False, indent=2))
            print(f"SQL：\n{sql}")
            print("结果：")
            print(df.to_string(index=False))
            print(f"摘要：{summarize_result(spec, df)}")
        print()
        question = None


def main():
    # Windows 控制台默认不是 UTF-8，中文输出容易乱码
    if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
        sys.stdout.reconfigure(encoding="utf-8")

    ensure_indexes(DATA_DB_PATH)
    interactive(create_client(), " ".join(sys.argv[1:]) or None)


if __name__ == "__main__":
    main()
