"""L2：应用库的持久化行为

验证重启后数据仍在、按轮写入与历史窗口。
"""


def test_app_store_persists_to_disk(tmp_path):
    """写入应用库后，新建实例（相当于重启服务）仍能读到"""
    from app_db import AppStore
    from werkzeug.security import generate_password_hash

    path = str(tmp_path / "app.sqlite")
    first = AppStore(path)
    user_id = first.create_user("tester", generate_password_hash("pass"))
    first.ensure_session("s1", user_id)
    first.append_message(
        "s1",
        "各员工回收金额",
        "共返回 28 行数据",
        {
            "answer": "共返回 28 行数据",
            "sql": "SELECT 工号, 回收金额 FROM 业绩数据",
            "table": {"columns": ["工号", "回收金额"], "data": []},
        },
        title="各员工回收金额",
    )

    second = AppStore(path)

    assert second.history("s1") == [
        {
            "query": "各员工回收金额",
            "answer": "共返回 28 行数据",
            "sql": "SELECT 工号, 回收金额 FROM 业绩数据",
            "columns": ["工号", "回收金额"],
        }
    ]
    assert [item["id"] for item in second.list_sessions(user_id)] == ["s1"]
    assert second.detail("s1")["messages"][0]["query"] == "各员工回收金额"


def test_append_message_uses_one_row_per_turn(tmp_path):
    """会话消息按轮次逐条插入，不再整文件重写"""
    from app_db import AppStore
    from werkzeug.security import generate_password_hash

    store = AppStore(str(tmp_path / "app.sqlite"))
    user_id = store.create_user("tester", generate_password_hash("pass"))
    store.ensure_session("s1", user_id)
    store.append_message("s1", "问题一", "答案一", {"answer": "答案一"}, title="问题一")
    store.append_message("s1", "问题二", "答案二", {"answer": "答案二"}, title="问题二")

    detail = store.detail("s1")

    assert [message["query"] for message in detail["messages"]] == ["问题一", "问题二"]
    assert len(store.history("s1")) == 2


def test_history_returns_last_ten_turns(tmp_path):
    """短期记忆默认只取最近十轮，且按时间正序返回"""
    from app_db import AppStore
    from werkzeug.security import generate_password_hash

    store = AppStore(str(tmp_path / "app.sqlite"))
    user_id = store.create_user("tester", generate_password_hash("pass"))
    store.ensure_session("s1", user_id)
    for index in range(12):
        query = f"问题{index:02d}"
        store.append_message("s1", query, f"答案{index:02d}", {"answer": f"答案{index:02d}"}, title=query)

    history = store.history("s1")

    assert len(history) == 10
    assert history[0]["query"] == "问题02"
    assert history[-1]["query"] == "问题11"


def test_user_prefs_round_trip(tmp_path):
    """用户偏好按用户覆盖写入，读取时返回最新一份"""
    from app_db import AppStore
    from werkzeug.security import generate_password_hash

    store = AppStore(str(tmp_path / "app.sqlite"))
    user_id = store.create_user("tester", generate_password_hash("pass"))

    assert store.get_prefs(user_id) == {}
    store.save_prefs(user_id, {"time_range": "2026年"})
    assert store.get_prefs(user_id) == {"time_range": "2026年"}
    store.save_prefs(user_id, {"granularity": "月"})
    assert store.get_prefs(user_id) == {"granularity": "月"}
