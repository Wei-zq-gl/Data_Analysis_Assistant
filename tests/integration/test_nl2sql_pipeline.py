"""L2：NL2SQL 从提问到执行的完整链路

用假客户端与临时库验证重试、缓存与只读连接。
"""

import pandas as pd
import pytest

import nl2sql
from tests.conftest import FakeClient


def test_load_ddls_reads_only_tables(db_path):
    """只带业务表建表语句，索引 DDL 对写 SQL 没有参考价值"""
    ddls = nl2sql.load_ddls(db_path)

    assert len(ddls) == 2
    assert any("CREATE TABLE 过程数据_员工过程" in ddl for ddl in ddls)
    assert any("CREATE TABLE 结果指标汇总_员工业绩" in ddl for ddl in ddls)
    assert not any("CREATE INDEX" in ddl for ddl in ddls)


def test_build_spec_prompt_lists_registry_without_formulas(db_path):
    """提示词包含表结构、业务口径与注册表清单，但不下发聚合公式"""
    prompt = nl2sql.build_spec_prompt("各员工回收金额排名前5", nl2sql.load_ddls(db_path))

    assert "CREATE TABLE 过程数据_员工过程" in prompt
    assert all(doc.strip() in prompt for doc in nl2sql.BUSINESS_DOCS)
    assert "recovery_rate" in prompt and "案件回收率" in prompt
    assert "金额分箱" in prompt and "是否回收" in prompt
    assert "SUM(出催金额) * 1.0 / NULLIF" not in prompt
    assert "NULLIF(COUNT(DISTINCT substr(日期, 1, 7)), 0)" not in prompt
    assert "各员工回收金额排名前5" in prompt


def test_generate_spec_parses_json(db_path):
    """模型返回 JSON spec 时按原样解析"""
    client = FakeClient(
        '{"metrics": ["recovery_amount"], "dimensions": ["工号"], '
        '"order_by": {"field": "recovery_amount", "desc": true}, "limit": 5}'
    )

    spec = nl2sql.generate_spec("各员工回收金额", client=client, db_path=db_path)

    assert spec["metrics"] == ["recovery_amount"]
    assert spec["dimensions"] == ["工号"]
    assert spec["limit"] == 5


def test_generate_spec_strips_markdown_code_fence(db_path):
    """模型用代码块包 JSON 时，去掉围栏再解析"""
    client = FakeClient('```json\n{"metrics": ["case_count"], "limit": 10}\n```')

    spec = nl2sql.generate_spec("多少案件", client=client, db_path=db_path)

    assert spec == {"metrics": ["case_count"], "limit": 10}


def test_generate_spec_rejects_non_json(db_path):
    """模型返回的不是 JSON 时不能进入后续拼装"""
    client = FakeClient("无法生成：需要基期数据才能做对比")

    with pytest.raises(nl2sql.SpecError) as caught:
        nl2sql.generate_spec("画对比图", client=client, db_path=db_path)

    assert "JSON spec" in str(caught.value)


def test_generate_spec_request_disables_thinking(db_path):
    """请求固定温度 0 并关闭思考模式，保证同一问题问出同一份 spec"""
    client = FakeClient('{"metrics": ["case_count"]}')

    nl2sql.generate_spec("多少案件", client=client, db_path=db_path)

    request = client.requests[0]
    assert request["model"] == nl2sql.DEFAULT_MODEL
    assert request["temperature"] == 0
    assert request["extra_body"] == nl2sql.THINKING_DISABLED


def test_ask_returns_sql_and_dataframe(db_path):
    """提问先生成 spec 与 SQL，再用同一句 SQL 查库"""
    client = FakeClient('{"metrics": ["case_count"]}')

    sql, df = nl2sql.ask("有多少案件", client=client, db_path=db_path)

    assert "COUNT(*) AS 案件数" in sql
    assert df.to_dict("records") == [{"案件数": 2}]
    assert len(client.requests) == 1


def test_rule_spec_skips_model(db_path):
    """员工排名固定形态直接构造 spec，不调用模型"""
    client = FakeClient('{"metrics": ["case_count"]}')

    sql, df = nl2sql.ask("各员工回收金额排名前5", client=client, db_path=db_path)

    assert len(client.requests) == 0
    assert "GROUP BY 工号" in sql
    assert "ORDER BY 回收金额 DESC" in sql
    assert sql.rstrip().endswith("LIMIT ?")
    assert len(df) == 2


def test_ask_retries_invalid_spec_until_limit(db_path):
    """spec 校验失败时把错误回传模型，重试到上限后抛错"""
    client = FakeClient('{"metrics": ["利润"]}')

    with pytest.raises(nl2sql.SpecError):
        nl2sql.ask("非法指标问题", client=client, db_path=db_path)

    assert len(client.requests) == nl2sql.MAX_SPEC_ATTEMPTS + 1
    assert "未通过校验" in client.requests[1]["messages"][0]["content"]


def test_ask_execution_failure_does_not_retry(empty_db):
    """SQL 由代码生成，执行失败不重试，直接抛 RetrievalError 并附 SQL"""
    client = FakeClient('{"metrics": ["case_count"]}')

    with pytest.raises(nl2sql.RetrievalError) as caught:
        nl2sql.ask("空库案件数", client=client, db_path=empty_db)

    assert caught.value.sql
    assert "no such table" in str(caught.value)
    assert len(client.requests) == 1


def test_retrieve_returns_every_row(db_path):
    """retrieve 不裁剪结果，行数与 SQL 实际执行一致"""
    import sqlite3

    conn = sqlite3.connect(db_path)
    conn.executemany(
        "INSERT INTO 过程数据_员工过程 VALUES (?, ?, ?, ?, ?)",
        [("2026-09-01", f"N0299{i:02d}", 0.5 + i / 100, 2.0, 100.0) for i in range(25)],
    )
    conn.commit()
    conn.close()

    client = FakeClient('{"metrics": ["touch_rate"], "dimensions": ["工号"], "limit": 5000}')
    spec, sql, df = nl2sql.retrieve("所有员工触碰率明细", client=client, db_path=db_path)
    _, params = nl2sql.build_sql(spec)
    actual = nl2sql.run_sql(sql, params=params, db_path=db_path)

    assert len(df) > 20
    assert len(df) == len(actual)


def test_ask_caches_repeated_question(db_path):
    """同一问题（忽略空白与标点）第二次直接复用缓存，不再调模型"""
    client = FakeClient('{"metrics": ["recovery_amount"], "dimensions": ["工号"]}')

    first = nl2sql.ask("缓存用例里的员工回收金额", client=client, db_path=db_path)
    second = nl2sql.ask(" 缓存用例里的员工回收金额？ ", client=client, db_path=db_path)

    assert len(client.requests) == 1
    assert second[0] == first[0]
    assert second[1].equals(first[1])


def test_ask_keeps_different_questions_apart(db_path):
    """不同问题各自生成，不串缓存"""
    client = FakeClient('{"metrics": ["case_count"]}')

    nl2sql.ask("缓存用例一：多少案件", client=client, db_path=db_path)
    nl2sql.ask("缓存用例二：多少案件", client=client, db_path=db_path)

    assert len(client.requests) == 2


def test_ask_does_not_cache_failed_execution(db_path, empty_db):
    """执行失败的结果不进缓存，下次同问题仍重新生成"""
    bad = FakeClient('{"metrics": ["case_count"]}')
    with pytest.raises(nl2sql.RetrievalError):
        nl2sql.ask("缓存失败用例：多少案件", client=bad, db_path=empty_db)

    good = FakeClient('{"metrics": ["case_count"]}')
    _, df = nl2sql.ask("缓存失败用例：多少案件", client=good, db_path=db_path)

    assert len(bad.requests) == 1
    assert len(good.requests) == 1
    assert df.to_dict("records") == [{"案件数": 2}]


def test_create_client_without_api_key_raises(monkeypatch):
    """缺少 AGICTO_API_KEY 时应立即报错，而不是带着空 key 去调模型"""
    monkeypatch.delenv("AGICTO_API_KEY", raising=False)

    with pytest.raises(RuntimeError, match="AGICTO_API_KEY"):
        nl2sql.create_client()


class _RetryableError(Exception):
    """模拟 429 限流"""

    status_code = 429


class _ClientError(Exception):
    """模拟 400 请求错误"""

    status_code = 400


def test_chat_retries_retryable_error(monkeypatch):
    """429 只重试一次就成功后，调用方感知不到失败"""
    monkeypatch.setattr(nl2sql.time, "sleep", lambda seconds: None)
    client = FakeClient("回答", failures=1, error=_RetryableError("限流"))

    assert nl2sql.chat("你好", client=client) == "回答"
    assert len(client.requests) == 2


def test_chat_gives_up_after_max_attempts(monkeypatch):
    """可重试错误连续出现时最多尝试 5 次，然后抛 LLMError"""
    monkeypatch.setattr(nl2sql.time, "sleep", lambda seconds: None)
    client = FakeClient("回答", failures=10, error=_RetryableError("限流"))

    with pytest.raises(nl2sql.LLMError):
        nl2sql.chat("你好", client=client)

    assert len(client.requests) == nl2sql.LLM_MAX_ATTEMPTS


def test_chat_does_not_retry_client_error(monkeypatch):
    """4xx（429 除外）属于请求错误，直接抛出"""
    monkeypatch.setattr(nl2sql.time, "sleep", lambda seconds: None)
    client = FakeClient("回答", failures=1, error=_ClientError("参数错误"))

    with pytest.raises(_ClientError):
        nl2sql.chat("你好", client=client)

    assert len(client.requests) == 1


def test_run_sql_is_read_only(db_path):
    """取数连接只读：查询可用，写入会被 SQLite 拒绝"""
    df = nl2sql.run_sql("SELECT COUNT(*) AS n FROM 结果指标汇总_员工业绩", db_path=db_path)

    assert df.to_dict("records") == [{"n": 2}]
    with pytest.raises(pd.errors.DatabaseError, match="readonly"):
        nl2sql.run_sql("CREATE TABLE t (id INTEGER)", db_path=db_path)


class _Delta:
    def __init__(self, content):
        self.content = content


class _StreamChoice:
    def __init__(self, content):
        self.delta = _Delta(content)


class _StreamChunk:
    def __init__(self, content):
        self.choices = [_StreamChoice(content)]


class _StreamResponse:
    """按顺序产出 chunk，结束后可抛出预设异常"""

    def __init__(self, chunks, error=None):
        self.chunks = chunks
        self.error = error

    def __iter__(self):
        for chunk in self.chunks:
            yield chunk
        if self.error is not None:
            raise self.error


class _StreamCompletions:
    def __init__(self, owner):
        self.owner = owner

    def create(self, **kwargs):
        self.owner.requests.append(kwargs)
        return _StreamResponse(self.owner.chunks, self.owner.error)


class _StreamChat:
    def __init__(self, owner):
        self.completions = _StreamCompletions(owner)


class StreamClient:
    """假流式客户端：记录请求，逐块返回，可在结尾抛错"""

    def __init__(self, texts, error=None):
        self.chunks = [_StreamChunk(text) for text in texts]
        self.error = error
        self.requests = []
        self.chat = _StreamChat(self)


def test_chat_stream_yields_chunks_in_order():
    """流式调用按顺序产出模型增量内容，并带上 stream 参数"""
    client = StreamClient(["核心", "结论"])

    assert list(nl2sql.chat_stream("写报告", client=client)) == ["核心", "结论"]
    assert client.requests[0]["stream"] is True


def test_chat_stream_does_not_retry_after_output(monkeypatch):
    """已经输出 token 后流中断，直接报错而不是重试造成重复输出"""
    monkeypatch.setattr(nl2sql.time, "sleep", lambda seconds: None)
    client = StreamClient(["核心"], error=_RetryableError("连接中断"))

    with pytest.raises(nl2sql.LLMError):
        list(nl2sql.chat_stream("写报告", client=client))

    assert len(client.requests) == 1
