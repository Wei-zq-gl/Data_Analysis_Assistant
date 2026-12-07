"""测试公共设施：假模型、假取数、任务运行器与临时库

L1 纯函数测试与 L2 流程测试共用同一套替身，避免每个文件重复定义。
"""

import sqlite3
import tempfile
import time

import pandas as pd
import pytest

DF = pd.DataFrame({"工号": ["N020101", "N020102"], "回收金额": [1536895, 800000]})
HISTORY = [{"query": "各员工回收金额排名", "answer": "SQL：SELECT ... 共 28 行数据"}]

ANALYSIS_STEP_NAMES = [
    "看数据",
    "找异常和差异",
    "提假设",
    "拆指标",
    "选模型验证",
    "解释结论",
    "写建议报告",
]


class FakeLLM:
    """按提示词关键词返回预设内容，未命中时返回不可解析的通用输出"""

    def __init__(self, replies=None):
        self.replies = replies or {}
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        hits = [key for key in self.replies if key in prompt]
        if len(hits) > 1:
            raise AssertionError(f"提示词同时命中多个关键词，用例存在歧义：{hits}")
        if hits:
            return self.replies[hits[0]]
        return f"通用输出{len(self.prompts)}"


class FakeAsk:
    """假取数函数，记录问题并返回固定结果"""

    def __init__(self, df=DF):
        self.df = df
        self.questions = []

    def __call__(self, question):
        self.questions.append(question)
        return "SELECT 工号, SUM(出催金额) AS 回收金额 FROM t GROUP BY 工号", self.df.copy()


class GroupedLLM:
    """按提示词里的步骤列表返回带【步骤名】标记的分组结论"""

    def __init__(self):
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        if "候选目标" in prompt:
            return '{"options": ["量化差异"]}'
        names = [name for name in ANALYSIS_STEP_NAMES if f"- {name}：" in prompt]
        return "\n".join(
            f"【{name}】{name}完整结论\n{name}细节" + "补充" * 30 for name in names
        )


def run_job(llm, ask, state, ask_user=None, **kwargs):
    """用步骤状态机跑任务；ask_user 提供时依次回答每个等待点

    返回 Job，便于断言游标、暂停与等待状态；只关心结果时用 run_state。
    """
    import assistant_core as core

    job = core.Job(
        state,
        question_fn=kwargs.get("question_fn"),
        report_dir=kwargs.get("report_dir") or tempfile.mkdtemp(),
        should_stop=kwargs.get("should_stop"),
        notify=kwargs.get("notify"),
        on_wait=(lambda wait: None) if ask_user is not None else None,
        on_token=kwargs.get("on_token"),
        llm_stream=kwargs.get("llm_stream"),
    )
    core.run_until_block(job, llm, ask)
    while ask_user is not None and job.wait is not None:
        job.wait["answer"] = ask_user(job.wait["prompt"], job.wait["options"])
        core.run_until_block(job, llm, ask)
    return job


def run_state(llm, ask, state, ask_user=None, **kwargs):
    return run_job(llm, ask, state, ask_user=ask_user, **kwargs).state


# ---------------------------------------------------------------- nl2sql 假客户端


class _Message:
    def __init__(self, content):
        self.content = content


class _Choice:
    def __init__(self, message):
        self.message = message


class _Response:
    def __init__(self, content):
        self.choices = [_Choice(_Message(content))]


class _Completions:
    def __init__(self, owner):
        self.owner = owner

    def create(self, **kwargs):
        self.owner.requests.append(kwargs)
        if self.owner.failures:
            self.owner.failures -= 1
            raise self.owner.error
        return _Response(self.owner.content)


class _Chat:
    def __init__(self, owner):
        self.completions = _Completions(owner)


class FakeClient:
    """只记录请求并返回固定内容的假 OpenAI 客户端，可按次数抛出预设异常"""

    def __init__(self, content, failures=0, error=None):
        self.content = content
        self.failures = failures
        self.error = error
        self.requests = []
        self.chat = _Chat(self)


# ---------------------------------------------------------------- Web 测试设施


def create_app(tmp_path, monkeypatch, llm=None, ask_fn=None):
    """构造测试用 Flask 应用：临时应用库、登录用户与假模型"""
    import performance_assistant_web as web
    from app_db import AppStore
    from werkzeug.security import generate_password_hash

    monkeypatch.setenv("SECRET_KEY", "test-secret")
    db_path = str(tmp_path / "app.sqlite")
    store = AppStore(db_path)
    store.create_user("tester", generate_password_hash("pass"))
    app = web.create_web_app(
        llm=llm or FakeLLM({"分流器": '{"intents": ["取数"]}'}),
        ask_fn=ask_fn or FakeAsk(),
        db_path=db_path,
        report_dir=str(tmp_path / "reports"),
    )
    app.config.update(TESTING=True)
    return app


def unit_job(tmp_path, query, llm, ask_fn, llm_stream=None, session_id="s1"):
    """构造不经过 HTTP 的任务，数据库用户与会话按需预置"""
    import performance_assistant_web as web
    from app_db import AppStore
    from werkzeug.security import generate_password_hash

    store = AppStore(str(tmp_path / "app.sqlite"))
    user = store.get_user_by_username("tester")
    user_id = (
        user["id"]
        if user is not None
        else store.create_user("tester", generate_password_hash("pass"))
    )
    store.ensure_session(session_id, user_id)
    return web.AssistantJob(
        "job-" + session_id,
        session_id,
        user_id,
        query,
        store,
        llm,
        ask_fn,
        llm_stream,
        report_dir=str(tmp_path / "reports" / str(user_id)),
    )


def collect_events(client, job_id, timeout=5.0):
    """轮询任务事件直到任务结束；超时按失败处理，避免死循环"""
    events, cursor = [], 0
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        payload = client.get(f"/api/jobs/{job_id}?cursor={cursor}").get_json()
        events += payload["events"]
        cursor += len(payload["events"])
        if payload["done"]:
            return events
        time.sleep(0.02)
    raise AssertionError(f"任务 {job_id} 未在 {timeout} 秒内结束")


def ask_api(client, query, session_id=""):
    """提问并收集完整事件流"""
    response = client.post("/api/ask", json={"query": query, "session_id": session_id})
    assert response.status_code == 200
    data = response.get_json()
    return data, collect_events(client, data["job_id"])


def wait_until(predicate, timeout=5.0):
    """等待条件成立；按截止时间判断，不依赖固定轮询次数"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def wait_event(client, job_id, kind, timeout=5.0):
    """轮询任务事件直到出现指定类型或任务结束"""
    events, cursor = [], 0
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        payload = client.get(f"/api/jobs/{job_id}?cursor={cursor}").get_json()
        events += payload["events"]
        cursor += len(payload["events"])
        if any(event["type"] == kind for event in events) or payload["done"]:
            return events, payload
        time.sleep(0.02)
    raise AssertionError("未等到事件：" + kind)


def wait_for(job, predicate, timeout=5.0):
    """等待后台任务状态变化：用任务自带的 Condition 唤醒，不再 sleep 轮询"""
    with job.lock:
        return job.lock.wait_for(lambda: predicate(job), timeout=timeout)


# ---------------------------------------------------------------- fixtures


@pytest.fixture(autouse=True)
def _clear_spec_cache():
    """缓存是模块级 LRU，逐条用例清空，避免互相污染"""
    import nl2sql

    nl2sql._SPEC_CACHE.clear()


@pytest.fixture
def db_path(tmp_path):
    """与真实库列结构一致的临时库，索引 DDL 不应进入提示词"""
    path = str(tmp_path / "data.sqlite")
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE 过程数据_员工过程 ("
        "日期 TEXT, 工号 TEXT, 触碰率 REAL, 渗透率 REAL, 电话码 REAL)"
    )
    conn.execute(
        "CREATE TABLE 结果指标汇总_员工业绩 ("
        "日期 TEXT, 案件号 TEXT, 期初金额 INTEGER, 工号 TEXT, 是否回收 TEXT, "
        "出催日期 TEXT, 出催金额 INTEGER, 出催户数 INTEGER)"
    )
    conn.executemany(
        "INSERT INTO 结果指标汇总_员工业绩 VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            ("2026-09-01", "A1", 100, "N020101", "是", "2026-09-02", 100, 1),
            ("2026-09-01", "A2", 300, "N020102", "否", None, 0, 0),
        ],
    )
    conn.execute(
        "INSERT INTO 过程数据_员工过程 VALUES ('2026-09-01', 'N020101', 0.8, 2.4, 150)"
    )
    conn.execute(
        "INSERT INTO 过程数据_员工过程 VALUES ('2026-09-01', 'N020102', NULL, NULL, NULL)"
    )
    conn.execute("CREATE INDEX idx_业绩_工号 ON 结果指标汇总_员工业绩(工号)")
    conn.commit()
    conn.close()
    return path


@pytest.fixture
def empty_db(tmp_path):
    """没有任何业务表的空库，用于制造 SQL 执行失败"""
    path = str(tmp_path / "empty.sqlite")
    sqlite3.connect(path).close()
    return path


@pytest.fixture
def app(tmp_path, monkeypatch):
    return create_app(tmp_path, monkeypatch)


@pytest.fixture
def client(app):
    with app.test_client() as test_client:
        response = test_client.post(
            "/api/login", json={"username": "tester", "password": "pass"}
        )
        assert response.status_code == 200
        yield test_client
