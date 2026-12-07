"""L4 端到端冒烟：真实模型 + 真实 data.sqlite + Web 任务链路

默认跳过，避免日常回归产生模型费用；开启方式（PowerShell）：
  $env:AGICTO_API_KEY="..."
  $env:L4_SMOKE="1"
  python -m pytest tests/smoke -q

冒烟只验证「链路能通、能交付结果」，不比对具体数值；
数值正确性由 L3 黄金集回放负责。
"""

import os
import time

import pytest

pytestmark = [
    pytest.mark.smoke,
    pytest.mark.skipif(
        os.getenv("L4_SMOKE") != "1" or not os.getenv("AGICTO_API_KEY"),
        reason="L4 冒烟依赖真实模型，需设置 AGICTO_API_KEY 与 L4_SMOKE=1",
    ),
]

SMOKE_TIMEOUT = int(os.getenv("L4_SMOKE_TIMEOUT", "180"))


def _model_client():
    import nl2sql

    return nl2sql.create_client()


def test_smoke_core_cross_table_chain(tmp_path):
    """核心链路：模型生成跨表 spec -> 拼 SQL -> 查库 -> 返回数据"""
    import assistant_core as core
    import nl2sql

    client = _model_client()
    llm = lambda prompt: nl2sql.chat(prompt, client=client)
    ask = lambda question: nl2sql.ask(question, client=client)

    job = core.Job(
        {"query": "2025年9月各员工触碰率和回收率", "history": []},
        report_dir=str(tmp_path),
    )
    core.run_until_block(job, llm, ask)
    state = job.state

    assert not state.get("error"), state.get("error")
    assert state.get("df") is not None and len(state["df"]) > 0
    assert state["sql"].strip().upper().startswith("SELECT")
    assert "LEFT JOIN" in state["sql"], state["sql"]
    assert "共返回" in state["answer"]


def test_smoke_web_job_chain(tmp_path, monkeypatch):
    """Web 链路：登录 -> 提问 -> 事件流 -> 结果落库"""
    import performance_assistant_web as web
    from app_db import AppStore
    from werkzeug.security import generate_password_hash
    import nl2sql

    monkeypatch.setenv("SECRET_KEY", "smoke-secret")
    db_path = str(tmp_path / "app.sqlite")
    store = AppStore(db_path)
    store.create_user("smoke", generate_password_hash("smoke"))
    client = _model_client()
    app = web.create_web_app(
        llm=lambda prompt: nl2sql.chat(prompt, client=client),
        ask_fn=lambda question: nl2sql.ask(question, client=client),
        db_path=db_path,
        report_dir=str(tmp_path / "reports"),
    )
    app.config.update(TESTING=True)

    with app.test_client() as test_client:
        assert test_client.post(
            "/api/login", json={"username": "smoke", "password": "smoke"}
        ).status_code == 200
        payload = test_client.post(
            "/api/ask", json={"query": "2025年9月各员工回收金额排名前5", "session_id": ""}
        ).get_json()
        job_id = payload["job_id"]

        events, cursor = [], 0
        deadline = time.time() + SMOKE_TIMEOUT
        while time.time() < deadline:
            status = test_client.get(f"/api/jobs/{job_id}?cursor={cursor}").get_json()
            events += status["events"]
            cursor += len(status["events"])
            if status["done"]:
                break
            time.sleep(0.2)
        else:
            pytest.fail(f"冒烟任务 {SMOKE_TIMEOUT} 秒内未结束")

        sessions = test_client.get("/api/sessions").get_json()["sessions"]

    result = next((event for event in events if event["type"] == "result"), None)
    assert result is not None, f"未收到结果事件：{events[-3:]}"
    assert "共返回" in result["answer"]
    assert result["table"]["columns"]
    assert sessions and sessions[0]["message_count"] == 1
