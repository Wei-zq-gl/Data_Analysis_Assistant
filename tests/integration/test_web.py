"""L2：Web 入口的接口、事件流与任务生命周期

全部离线：假模型与假取数函数注入，不触网。
"""

from tests.conftest import (
    DF,
    FakeAsk,
    FakeLLM,
    ask_api,
    collect_events,
    create_app,
    unit_job,
    wait_event,
    wait_for,
    wait_until,
)


def _default_llm():
    """大部分接口用例只需要一个「取数」分流结果"""
    return FakeLLM({"分流器": '{"intents": ["取数"]}'})


# ---------------------------------------------------------------- 任务生命周期


def test_cancel_waiting_job_records_cancelled_event(tmp_path):
    """停在确认点的任务被取消后直接结束，不再等待答案"""
    job = unit_job(
        tmp_path,
        "分析回收金额差异",
        FakeLLM({"分流器": '{"intents": ["分析"]}'}),
        FakeAsk(),
    )
    job.start()
    assert wait_for(job, lambda item: item.job.wait is not None)

    job.cancel()
    assert wait_for(job, lambda item: item.done)

    events, done, _ = job.snapshot(0)
    assert done is True
    assert any(event["type"] == "cancelled" for event in events)


def test_cancelled_job_emits_cancelled_event(tmp_path):
    """未开始的任务取消后直接结束，并给前端留一条取消事件"""
    job = unit_job(tmp_path, "分析回收金额差异", _default_llm(), FakeAsk())
    job.cancel()

    events, done, _ = job.snapshot(0)
    assert done is True
    assert any(event["type"] == "cancelled" for event in events)


def test_pause_and_resume_keeps_completed_step(tmp_path):
    """暂停后工作线程退出，恢复时已完成的取数不重跑"""
    import threading

    release = threading.Event()
    entered = threading.Event()
    calls = []

    def slow_ask(question):
        calls.append(question)
        entered.set()
        release.wait(2)
        return "SELECT 1", DF.copy()

    job = unit_job(tmp_path, "各员工回收金额", _default_llm(), slow_ask)
    job.start()
    assert entered.wait(2)
    job.pause()
    release.set()
    assert wait_for(job, lambda item: not item.running)

    _, done, _ = job.snapshot(0)
    assert done is False
    assert job.job.cursor == 1

    job.resume()
    assert wait_for(job, lambda item: item.done)

    events, _, _ = job.snapshot(0)
    assert any(event["type"] == "result" for event in events)
    assert calls == ["各员工回收金额"]


def test_goal_answer_resumes_job_without_blocking(tmp_path, monkeypatch):
    """确认点不占用线程：任务停在 waiting，提交答案后继续并产出结果"""
    app = create_app(
        tmp_path, monkeypatch, llm=FakeLLM({"分流器": '{"intents": ["分析"]}'})
    )
    with app.test_client() as test_client:
        test_client.post("/api/login", json={"username": "tester", "password": "pass"})
        data = test_client.post(
            "/api/ask", json={"query": "分析各员工回收金额差异", "session_id": ""}
        ).get_json()
        job_id = data["job_id"]

        _, status = wait_event(test_client, job_id, "goal")
        assert status["done"] is False
        assert status["wait"]["kind"] == "goal"

        test_client.post(f"/api/jobs/{job_id}/goal", json={"answer": ""})
        events = collect_events(test_client, job_id)

        assert any(event["type"] == "result" for event in events)


def test_new_ask_cancels_active_job_in_same_session(tmp_path, monkeypatch):
    """同一会话继续提问时先取消上一个活跃任务，避免并发串历史"""
    app = create_app(
        tmp_path, monkeypatch, llm=FakeLLM({"分流器": '{"intents": ["分析"]}'})
    )
    with app.test_client() as test_client:
        test_client.post("/api/login", json={"username": "tester", "password": "pass"})
        first = test_client.post(
            "/api/ask", json={"query": "分析回收金额差异", "session_id": ""}
        ).get_json()
        _, status = wait_event(test_client, first["job_id"], "goal")
        assert status["done"] is False

        test_client.post(
            "/api/ask",
            json={"query": "再分析一次", "session_id": first["session_id"]},
        )

        assert wait_until(
            lambda: test_client.get(f"/api/jobs/{first['job_id']}?cursor=0").get_json()["done"]
        )

        payload = test_client.get(f"/api/jobs/{first['job_id']}?cursor=0").get_json()
        assert payload["done"] is True
        assert any(event["type"] == "cancelled" for event in payload["events"])


def test_user_prefs_merged_into_retrieval_question(tmp_path, monkeypatch):
    """用户偏好里的默认时间范围与粒度会并入取数问题"""
    from app_db import AppStore

    ask = FakeAsk()
    app = create_app(tmp_path, monkeypatch, ask_fn=ask)
    with app.test_client() as test_client:
        test_client.post("/api/login", json={"username": "tester", "password": "pass"})
        store = AppStore(str(tmp_path / "app.sqlite"))
        user = store.get_user_by_username("tester")
        store.save_prefs(user["id"], {"time_range": "2026年", "granularity": "月"})

        ask_api(test_client, "各员工回收金额")

    assert "默认时间范围：2026年" in ask.questions[0]
    assert "默认时间粒度：月" in ask.questions[0]


# ---------------------------------------------------------------- 事件流


def test_job_stays_available_after_done(client):
    """事件取完后任务不删除，断线后还能按游标重放"""
    data, _ = ask_api(client, "各员工回收金额排名")

    payload = client.get(f"/api/jobs/{data['job_id']}?cursor=0").get_json()

    assert payload["done"] is True
    assert any(event["type"] == "result" for event in payload["events"])


def test_job_stream_replays_events_and_ends(client):
    """SSE 按游标回放全部事件并以 done 结束"""
    data, _ = ask_api(client, "各员工回收金额排名")

    response = client.get(f"/api/jobs/{data['job_id']}/stream?cursor=0")
    body = response.get_data(as_text=True)

    assert response.mimetype == "text/event-stream"
    assert '"type": "plan"' in body
    assert '"type": "result"' in body
    assert "event: done" in body


def test_job_stream_resumes_from_cursor(client):
    """重连续传时只推游标之后的事件"""
    data, events = ask_api(client, "各员工回收金额排名")

    body = client.get(
        f"/api/jobs/{data['job_id']}/stream?cursor={len(events)}"
    ).get_data(as_text=True)

    assert '"type": "plan"' not in body
    assert "event: done" in body


# ---------------------------------------------------------------- 页面结构


def test_index_page_uses_sidebar_chat_layout(client):
    """参考图的界面结构：左侧会话栏、居中问候语、底部圆角输入框"""
    html = client.get("/").get_data(as_text=True)

    assert 'id="app"' in html
    assert 'id="sidebar"' in html
    assert 'id="sessions"' in html
    assert 'id="new-chat"' in html
    assert "开启新对话" in html
    assert "你好，有什么我能帮你的吗？" in html
    assert 'id="chat"' in html
    assert 'id="empty"' in html


def test_index_page_composer_has_placeholder_and_send_button(client):
    """输入框要有「发送消息」占位文案和圆形发送按钮"""
    html = client.get("/").get_data(as_text=True)

    assert 'id="query"' in html
    assert "发送消息" in html
    assert 'aria-label="发送"' in html
    assert 'id="send"' in html


def test_index_page_has_prompt_chips(client):
    """输入框内提供几个可直接套用的示例问题"""
    html = client.get("/").get_data(as_text=True)

    assert html.count("data-prompt") >= 3
    assert "取数" in html
    assert "分析" in html
    assert "图表" in html


def test_index_page_uses_event_stream(client):
    """页面用 EventSource 接收进度，不再轮询任务状态；关闭页面时暂停任务"""
    html = client.get("/").get_data(as_text=True)

    assert "new EventSource(" in html
    assert "pollJob" not in html
    assert "/pause" in html
    assert 'event.type === "token"' in html


# ---------------------------------------------------------------- 会话历史接口


def test_sessions_start_empty(client):
    """首次打开没有历史会话"""
    assert client.get("/api/sessions").get_json() == {"sessions": []}


def test_ask_records_session_with_first_query_as_title(client):
    """一轮对话结束后，会话以首个问题作为标题出现在历史里"""
    data, events = ask_api(client, "各员工回收金额排名")

    assert any(event["type"] == "result" for event in events)
    sessions = client.get("/api/sessions").get_json()["sessions"]
    assert [item["id"] for item in sessions] == [data["session_id"]]
    assert sessions[0]["title"] == "各员工回收金额排名"
    assert sessions[0]["message_count"] == 1
    assert sessions[0]["updated_at"] > 0


def test_session_detail_returns_turns_for_restore(client):
    """点开历史会话要能拿回问答内容，用于刷新后恢复"""
    data, _ = ask_api(client, "各员工回收金额排名")

    detail = client.get(f"/api/sessions/{data['session_id']}").get_json()

    assert detail["id"] == data["session_id"]
    assert detail["last_job_id"] == data["job_id"]
    assert detail["messages"][0]["query"] == "各员工回收金额排名"
    assert "共返回" in detail["messages"][0]["result"]["answer"]
    assert detail["messages"][0]["result"]["table"]["columns"] == ["工号", "回收金额"]


def test_unknown_session_detail_returns_404(client):
    """不存在的会话要明确报错，前端据此回到新对话"""
    assert client.get("/api/sessions/not-exist").status_code == 404


def test_repeated_ask_appends_to_same_session(client):
    """同一 session_id 的追问要追加到同一个会话"""
    first, _ = ask_api(client, "各员工回收金额排名")
    second, _ = ask_api(client, "再按金额排一次", first["session_id"])

    assert second["session_id"] == first["session_id"]
    detail = client.get(f"/api/sessions/{first['session_id']}").get_json()
    assert [turn["query"] for turn in detail["messages"]] == [
        "各员工回收金额排名",
        "再按金额排一次",
    ]
    sessions = client.get("/api/sessions").get_json()["sessions"]
    assert sessions[0]["message_count"] == 2


def test_ask_without_session_id_creates_isolated_sessions(client):
    """每次新对话都是独立会话，历史互不串扰"""
    first, _ = ask_api(client, "问题一")
    second, _ = ask_api(client, "问题二")

    assert first["session_id"] != second["session_id"]
    assert len(client.get("/api/sessions").get_json()["sessions"]) == 2


def test_sessions_sorted_by_latest_update(client):
    """侧边栏按最近更新倒序展示"""
    first, _ = ask_api(client, "问题一")
    second, _ = ask_api(client, "问题二")
    ask_api(client, "问题一的追问", first["session_id"])

    ids = [item["id"] for item in client.get("/api/sessions").get_json()["sessions"]]

    assert ids == [first["session_id"], second["session_id"]]


def test_long_query_title_is_shortened(client):
    """侧边栏标题过长会截断，避免撑破布局"""
    query = "请帮我详细查询各员工在2026年9月的回收金额以及案件数量明细"
    ask_api(client, query)

    title = client.get("/api/sessions").get_json()["sessions"][0]["title"]

    assert len(title) <= 24
    assert query.startswith(title)


# ---------------------------------------------------------------- 登录与归属


def test_api_requires_login(app):
    """未登录访问接口统一返回 401，页面本身仍可打开"""
    with app.test_client() as test_client:
        assert test_client.get("/api/sessions").status_code == 401
        assert test_client.post("/api/ask", json={"query": "问题"}).status_code == 401


def test_login_rejects_wrong_password(app):
    """密码错误返回 401"""
    with app.test_client() as test_client:
        response = test_client.post(
            "/api/login", json={"username": "tester", "password": "bad"}
        )

    assert response.status_code == 401


def test_logout_clears_session(client):
    """退出登录后接口重新需要认证"""
    assert client.post("/api/logout").status_code == 200
    assert client.get("/api/sessions").status_code == 401


def test_sessions_and_jobs_are_isolated_between_users(tmp_path, monkeypatch):
    """每个用户只能看到自己的会话与任务"""
    import performance_assistant_web as web
    from app_db import AppStore
    from werkzeug.security import generate_password_hash

    monkeypatch.setenv("SECRET_KEY", "test-secret")
    db_path = str(tmp_path / "app.sqlite")
    store = AppStore(db_path)
    store.create_user("alice", generate_password_hash("pass"))
    store.create_user("bob", generate_password_hash("pass"))
    app = web.create_web_app(
        llm=_default_llm(),
        ask_fn=FakeAsk(),
        db_path=db_path,
        report_dir=str(tmp_path / "reports"),
    )
    app.config.update(TESTING=True)

    with app.test_client() as alice_client:
        alice_client.post("/api/login", json={"username": "alice", "password": "pass"})
        data, _ = ask_api(alice_client, "各员工回收金额排名")

    with app.test_client() as bob_client:
        bob_client.post("/api/login", json={"username": "bob", "password": "pass"})
        assert bob_client.get(f"/api/sessions/{data['session_id']}").status_code == 403
        assert bob_client.get(f"/api/jobs/{data['job_id']}").status_code == 403
        assert bob_client.get("/api/sessions").get_json()["sessions"] == []


def test_reports_are_isolated_between_users(tmp_path, monkeypatch):
    """报告按用户目录存放，他人无法下载"""
    import os

    import performance_assistant_web as web
    from app_db import AppStore
    from werkzeug.security import generate_password_hash

    monkeypatch.setenv("SECRET_KEY", "test-secret")
    db_path = str(tmp_path / "app.sqlite")
    report_dir = str(tmp_path / "reports")
    store = AppStore(db_path)
    alice = store.create_user("alice", generate_password_hash("pass"))
    store.create_user("bob", generate_password_hash("pass"))
    directory = web.user_report_dir(report_dir, alice)
    with open(os.path.join(directory, "r1.md"), "w", encoding="utf-8") as report:
        report.write("报告")

    app = web.create_web_app(
        llm=_default_llm(), ask_fn=FakeAsk(), db_path=db_path, report_dir=report_dir
    )
    app.config.update(TESTING=True)
    with app.test_client() as alice_client:
        alice_client.post("/api/login", json={"username": "alice", "password": "pass"})
        assert alice_client.get("/api/reports/r1.md").status_code == 200
    with app.test_client() as bob_client:
        bob_client.post("/api/login", json={"username": "bob", "password": "pass"})
        assert bob_client.get("/api/reports/r1.md").status_code == 404


def test_job_is_interrupted_after_restart(tmp_path, monkeypatch):
    """服务重启后遗留的运行中任务标记为 interrupted，已有事件仍可回放"""
    import performance_assistant_web as web
    from app_db import AppStore
    from werkzeug.security import generate_password_hash

    monkeypatch.setenv("SECRET_KEY", "test-secret")
    db_path = str(tmp_path / "app.sqlite")
    store = AppStore(db_path)
    user_id = store.create_user("tester", generate_password_hash("pass"))
    store.ensure_session("s1", user_id)
    store.create_job("j1", user_id, "s1", "各员工回收金额")
    store.append_event("j1", {"type": "progress", "message": "执行中"})

    # 再次构造等价于服务重启：运行中的任务全部中断
    AppStore(db_path)

    app = web.create_web_app(
        llm=_default_llm(),
        ask_fn=FakeAsk(),
        db_path=db_path,
        report_dir=str(tmp_path / "reports"),
    )
    app.config.update(TESTING=True)
    with app.test_client() as test_client:
        test_client.post("/api/login", json={"username": "tester", "password": "pass"})
        payload = test_client.get("/api/jobs/j1").get_json()

    assert payload["status"] == "interrupted"
    assert payload["done"] is True
    assert payload["events"][0]["message"] == "执行中"
