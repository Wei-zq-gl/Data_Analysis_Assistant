"""业绩数据分析AI助手（Web 交互版）

核心流程在 assistant_core 中，这里只负责 Flask 路由、登录、后台任务与应用库存储。

用法：python performance_assistant_web.py，浏览器访问 http://127.0.0.1:5000
预置账号：python performance_assistant_web.py --create-user <name>
"""

import argparse
import getpass
import json
import os
import re
import sys
import threading
import time
import uuid
import webbrowser
from datetime import timedelta

from flask import (
    Flask,
    Response,
    jsonify,
    render_template,
    request,
    send_from_directory,
    session,
)
from werkzeug.security import check_password_hash, generate_password_hash

import nl2sql
from app_db import TERMINAL_STATUSES, AppStore
from config import (
    APP_DB_PATH,
    DATA_DB_PATH,
    REPORT_DIR,
    WEB_HOST,
    WEB_PORT,
    secret_key,
)
from assistant_core import (
    PREF_AMOUNT_UNITS,
    PREF_FIELDS,
    PREF_GRANULARITIES,
    Job,
    TaskCancelled,
    format_elapsed,
    format_rate_display,
    long_task_notice,
    prepare_plan,
    run_until_block,
)

# SSE 空闲时发注释行心跳，避免代理或浏览器断开长连接
SSE_HEARTBEAT_SECONDS = 15

# 每个打开的页面会占用一个 SSE 线程，容器部署时调大线程数并关闭自动开浏览器
WEB_THREADS = int(os.getenv("WEB_THREADS", "16"))
AUTO_OPEN_BROWSER = os.getenv("WEB_AUTO_OPEN", "1") == "1"

INTRO = """业绩数据分析AI助手（Web 版）
能做的事：
1. 取数：用自然语言查询员工绩效与过程数据，自动生成 SQL 并返回结果或明细；
2. 分析：按「定目标 → 看数据 → 找异常和差异 → 提假设 → 拆指标 → 选模型验证 → 解释结论 → 写建议报告」输出诊断报告；
3. 图表：把取数结果用 echarts 在页面中画成柱状图或折线图；
4. 报告：按指定日期生成周报或月报，直接输出 PPTX 与 PDF 下载。
示例问题：
- 2026年6月回收金额排名前5的员工
- 分析2026年6月各员工回收率差异的原因
- 画2026年6月各员工回收率前 10 的柱状图
- 生成 2026-06-15 的周报
支持连续追问，同一浏览器会保持同一会话。"""


# ---------------------------------------------------------------- Web 服务

SESSION_TITLE_LIMIT = 24


def short_title(query):
    """侧边栏标题：合并空白后截断，避免过长撑破布局"""
    text = re.sub(r"\s+", " ", query or "").strip()
    return text[:SESSION_TITLE_LIMIT]


def user_report_dir(base_dir, user_id):
    """每个用户一个报告目录，下载接口只允许访问本人目录"""
    directory = os.path.join(base_dir, str(user_id))
    os.makedirs(directory, exist_ok=True)
    return directory


def full_table(df):
    """页面展示用完整表格：比率列转百分比文本，空值转 null，不再截断行"""
    if df is None:
        return {"columns": [], "data": []}
    payload = json.loads(
        format_rate_display(df).to_json(orient="split", force_ascii=False)
    )
    return {"columns": [str(col) for col in payload["columns"]], "data": payload["data"]}


def result_payload(result):
    """把图执行结果整理成前端需要的载荷"""
    report_path = result.get("report_path")
    df = result.get("df")
    return {
        "answer": result["answer"],
        "sql": result.get("sql"),
        "tasks": result.get("tasks", []),
        "error": result.get("error"),
        "steps": result.get("steps", []),
        "confidence": result.get("confidence"),
        "report_name": os.path.basename(report_path) if report_path else None,
        "chart_options": result.get("chart_options", []),
        "deck_files": result.get("deck_files", []),
        "table": full_table(df),
        # 取数摘要由结果 DataFrame 规则生成，不额外调用模型
        "summary": nl2sql.summarize_result(None, df, amount_in_wan=True),
    }


class AssistantJob:
    """一次提问对应的后台任务

    运行态（df、steps 等）只在内存；任务状态与事件写入应用库，
    页面重连时按事件序号续传，服务重启后遗留任务标记为 interrupted。
    """

    def __init__(
        self,
        job_id,
        session_id,
        user_id,
        query,
        store,
        llm,
        ask_fn,
        llm_stream=None,
        report_dir=None,
        prefs=None,
    ):
        self.id = job_id
        self.session_id = session_id
        self.user_id = user_id
        self.query = query
        self.store = store
        self.llm = llm
        self.ask_fn = ask_fn
        self.lock = threading.Condition()
        self.version = 0
        self.done = False
        self.running = False
        self.cancelled = threading.Event()
        self.started_at = time.perf_counter()
        store.create_job(job_id, user_id, session_id, query)
        self.job = Job(
            {"query": query, "history": store.history(session_id)},
            report_dir=report_dir,
            should_stop=self.cancelled.is_set,
            notify=self.notify,
            on_wait=self._on_wait,
            on_token=self._on_token,
            llm_stream=llm_stream,
            prefs=prefs,
        )

    def _sync_job(self, status=None):
        self.store.update_job(
            self.id,
            status=status,
            cursor=self.job.cursor,
            paused=self.job.paused,
            wait=self.job.wait,
        )

    def push(self, event_type, **payload):
        self.store.append_event(self.id, {"type": event_type, **payload})
        with self.lock:
            self.version += 1
            self.lock.notify_all()

    def notify(self, message):
        self.push("progress", message=message)

    def _on_wait(self, wait):
        # 报告生成后先给下载，确认环节把当前产物一并推给前端
        payload = {
            "kind": wait["kind"],
            "prompt": wait["prompt"],
            "options": wait["options"],
        }
        deck_files = self.job.state.get("deck_files")
        if deck_files:
            payload["deck_files"] = deck_files
        self.push("goal", **payload)
        self._sync_job("waiting")

    def _on_token(self, text):
        self.push("token", text=text)

    def cancel(self):
        """取消任务：运行中的线程在步骤边界退出；等待中的任务直接结束"""
        self.cancelled.set()
        if not self.running and not self.done:
            self.push("cancelled", message="任务已取消")
            self._mark_done("cancelled")

    def pause(self):
        """页面关闭时暂停：线程在步骤边界退出，保留游标与已完成步骤"""
        self.job.paused = True
        self._sync_job("paused")

    def resume(self):
        """恢复被暂停的任务，从游标处继续"""
        self.job.paused = False
        if self.job.wait is not None and self.job.wait.get("answer") is None:
            self._sync_job("waiting")
            return
        self._sync_job("running")
        self._start()

    def submit_goal(self, answer):
        """提交确认答案并继续执行，不再阻塞工作线程"""
        if self.job.wait is not None:
            self.job.wait["answer"] = answer
        self.job.paused = False
        self._sync_job("running")
        self._start()

    def start(self):
        """启动任务线程；已在运行、已结束或仍在等待答案时忽略"""
        self._start()

    def _start(self):
        with self.lock:
            if self.running or self.done or self.job.paused:
                return
            if self.job.wait is not None and self.job.wait.get("answer") is None:
                return
            self.running = True
        threading.Thread(target=self._work, daemon=True).start()

    def _work(self):
        try:
            if "tasks" not in self.job.state:
                self.notify("正在判断需求类型并规划执行步骤...")
                plan = prepare_plan(
                    self.llm, self.query, self.job.state.get("history")
                )
                self.job.state.update(plan)
                self.push(
                    "plan",
                    intents=plan["intents"],
                    tasks=plan["tasks"],
                    notice=long_task_notice(plan["tasks"]),
                )
            run_until_block(self.job, self.llm, self.ask_fn)
            if self.job.wait is None and not self.job.paused:
                self._finish()
        except TaskCancelled:
            self.push("cancelled", message="任务已取消")
            self._mark_done("cancelled")
        except Exception as exc:
            self.push("error", message=str(exc))
            self._mark_done("error")
        finally:
            with self.lock:
                self.running = False
                self.version += 1
                self.lock.notify_all()
            self.store.update_job(self.id, cursor=self.job.cursor)
            # 取消与恢复可能落在退出瞬间，这里统一收尾，避免任务停在半路
            waiting = self.job.wait is not None and self.job.wait.get("answer") is None
            if self.cancelled.is_set() and not self.done:
                self.push("cancelled", message="任务已取消")
                self._mark_done("cancelled")
            elif not self.done and not self.job.paused and not waiting:
                self._start()

    def _finish(self):
        payload = result_payload(self.job.state)
        payload["elapsed"] = format_elapsed(time.perf_counter() - self.started_at)
        self.push("result", **payload)
        self.store.append_message(
            self.session_id,
            self.query,
            payload["answer"],
            payload,
            title=short_title(self.query),
        )
        self._mark_done("done")

    def _mark_done(self, status):
        with self.lock:
            self.done = True
            self.version += 1
            self.lock.notify_all()
        self.store.update_job(
            self.id,
            status=status,
            cursor=self.job.cursor,
            paused=False,
            wait=None,
        )

    def snapshot(self, cursor):
        events = self.store.events(self.id, cursor)
        return events, self.done, cursor + len(events)

    def stream(self, cursor, heartbeat=SSE_HEARTBEAT_SECONDS):
        """按游标从应用库读事件；空闲时发注释行心跳，任务结束后发 done 并关闭"""
        position = cursor
        while True:
            events = self.store.events(self.id, position)
            with self.lock:
                done = self.done
                version = self.version
            for event in events:
                position += 1
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            if done:
                yield "event: done\ndata: {}\n\n"
                return
            with self.lock:
                changed = self.lock.wait_for(
                    lambda: self.version != version, timeout=heartbeat
                )
            if not changed:
                yield ": ping\n\n"


def stored_stream(store, job_id, cursor):
    """内存中已没有的任务（服务重启后的 interrupted）从库里回放完后结束"""
    for event in store.events(job_id, cursor):
        yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
    yield "event: done\ndata: {}\n\n"


def create_web_app(
    llm=None,
    ask_fn=None,
    db_path=None,
    report_dir=None,
    llm_stream=None,
):
    """初始化应用库、取数函数与模型客户端，组装 Flask 应用

    llm / ask_fn / llm_stream 可注入，测试时传入假实现即可完全离线；
    db_path 与 report_dir 可指定临时位置，测试时避免互相污染。
    """
    if ask_fn is None:
        nl2sql.ensure_indexes(DATA_DB_PATH)
        ask_fn = nl2sql.ask

    if llm is None:
        llm = nl2sql.chat
        llm_stream = llm_stream or nl2sql.chat_stream

    store = AppStore(db_path or APP_DB_PATH)
    report_base = report_dir or REPORT_DIR
    jobs = {}
    jobs_lock = threading.Lock()

    app = Flask(__name__)
    app.json.ensure_ascii = False
    app.secret_key = secret_key()
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(days=7),
    )

    @app.before_request
    def require_login():
        if not request.path.startswith("/api/"):
            return None
        if request.path in ("/api/login", "/api/logout"):
            return None
        if "user_id" not in session:
            return jsonify({"error": "请先登录"}), 401
        return None

    def owned_job(job_id):
        """任务存在且属于当前用户时返回库记录与内存任务，否则返回错误响应"""
        row = store.get_job(job_id)
        if row is None:
            return None, None, (jsonify({"error": "任务不存在"}), 404)
        if row["user_id"] != session["user_id"]:
            return None, None, (jsonify({"error": "无权访问"}), 403)
        with jobs_lock:
            return row, jobs.get(job_id), None

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.post("/api/login")
    def login():
        payload = request.get_json(silent=True) or {}
        username = str(payload.get("username", "")).strip()
        password = str(payload.get("password", ""))
        user = store.get_user_by_username(username)
        if (
            user is None
            or not user["is_active"]
            or not check_password_hash(user["password_hash"], password)
        ):
            return jsonify({"error": "用户名或密码错误"}), 401
        session.clear()
        session["user_id"] = user["id"]
        session["username"] = user["username"]
        session.permanent = True
        return jsonify({"username": user["username"]})

    @app.post("/api/logout")
    def logout():
        session.clear()
        return jsonify({"ok": True})

    @app.get("/api/me")
    def me():
        user = store.get_user(session["user_id"])
        if user is None or not user["is_active"]:
            session.clear()
            return jsonify({"error": "请先登录"}), 401
        return jsonify({"username": user["username"]})

    @app.get("/api/prefs")
    def get_prefs_api():
        return jsonify(store.get_prefs(session["user_id"]))

    @app.post("/api/prefs")
    def save_prefs_api():
        """按字段更新用户默认口径偏好；传空字符串表示清除该字段"""
        payload = request.get_json(silent=True) or {}
        prefs = store.get_prefs(session["user_id"])
        for key in PREF_FIELDS:
            if key not in payload:
                continue
            value = str(payload[key] or "").strip()
            if key == "amount_unit" and value and value not in PREF_AMOUNT_UNITS:
                return jsonify({"error": "金额单位只支持：" + "、".join(PREF_AMOUNT_UNITS)}), 400
            if key == "granularity" and value and value not in PREF_GRANULARITIES:
                return jsonify({"error": "时间粒度只支持：" + "、".join(PREF_GRANULARITIES)}), 400
            if key == "time_range" and len(value) > 20:
                return jsonify({"error": "时间范围不能超过 20 字"}), 400
            if value:
                prefs[key] = value
            else:
                prefs.pop(key, None)
        store.save_prefs(session["user_id"], prefs)
        return jsonify(prefs)

    @app.post("/api/ask")
    def ask_api():
        payload = request.get_json(silent=True) or {}
        query = str(payload.get("query", "")).strip()
        if not query:
            return jsonify({"error": "问题不能为空"}), 400
        session_id = str(payload.get("session_id", "")).strip()
        existing = store.get_session(session_id) if session_id else None
        if existing is None or existing["user_id"] != session["user_id"]:
            session_id = uuid.uuid4().hex
            store.ensure_session(session_id, session["user_id"])
        prefs = store.get_prefs(session["user_id"])
        with jobs_lock:
            # 同一会话只允许一个活跃任务，继续提问即视为放弃旧任务
            active = store.active_job(session_id)
            if active is not None:
                running = jobs.get(active["id"])
                if running is not None and not running.done:
                    running.cancel()
                else:
                    store.update_job(
                        active["id"], status="cancelled", paused=False, wait=None
                    )
            job = AssistantJob(
                uuid.uuid4().hex,
                session_id,
                session["user_id"],
                query,
                store,
                llm,
                ask_fn,
                llm_stream,
                report_dir=user_report_dir(report_base, session["user_id"]),
                prefs=prefs,
            )
            jobs[job.id] = job
        store.set_last_job(session_id, job.id)
        job.start()
        return jsonify({"job_id": job.id, "session_id": session_id})

    @app.get("/api/jobs/<job_id>")
    def job_status(job_id):
        row, job, error = owned_job(job_id)
        if error:
            return error
        cursor = request.args.get("cursor", 0, type=int)
        events = store.events(job_id, cursor)
        if job is not None:
            return jsonify(
                {
                    "events": events,
                    "done": job.done,
                    "paused": job.job.paused,
                    "wait": job.job.wait,
                    "status": row["status"],
                }
            )
        return jsonify(
            {
                "events": events,
                "done": row["status"] in TERMINAL_STATUSES,
                "paused": bool(row["paused"]),
                "wait": json.loads(row["wait_json"]) if row["wait_json"] else None,
                "status": row["status"],
            }
        )

    @app.get("/api/jobs/<job_id>/stream")
    def job_stream(job_id):
        row, job, error = owned_job(job_id)
        if error:
            return error
        cursor = request.args.get("cursor", 0, type=int)
        generator = job.stream(cursor) if job is not None else stored_stream(store, job_id, cursor)
        return Response(
            generator,
            mimetype="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/jobs/<job_id>/goal")
    def job_goal(job_id):
        _, job, error = owned_job(job_id)
        if error:
            return error
        if job is None or job.done:
            return jsonify({"error": "任务已结束"}), 409
        payload = request.get_json(silent=True) or {}
        job.submit_goal(str(payload.get("answer", "")).strip())
        return jsonify({"ok": True})

    @app.post("/api/jobs/<job_id>/pause")
    def job_pause(job_id):
        _, job, error = owned_job(job_id)
        if error:
            return error
        if job is None or job.done:
            return jsonify({"error": "任务已结束"}), 409
        job.pause()
        return jsonify({"ok": True})

    @app.post("/api/jobs/<job_id>/resume")
    def job_resume(job_id):
        _, job, error = owned_job(job_id)
        if error:
            return error
        if job is None or job.done:
            return jsonify({"error": "任务已结束"}), 409
        job.resume()
        return jsonify({"ok": True})

    @app.post("/api/jobs/<job_id>/cancel")
    def job_cancel(job_id):
        _, job, error = owned_job(job_id)
        if error:
            return error
        if job is None or job.done:
            return jsonify({"error": "任务已结束"}), 409
        job.cancel()
        return jsonify({"ok": True})

    @app.get("/api/sessions")
    def sessions_api():
        return jsonify({"sessions": store.list_sessions(session["user_id"])})

    @app.get("/api/sessions/<session_id>")
    def session_detail(session_id):
        row = store.get_session(session_id)
        if row is None:
            return jsonify({"error": "会话不存在"}), 404
        if row["user_id"] != session["user_id"]:
            return jsonify({"error": "无权访问"}), 403
        detail = store.detail(session_id)
        if detail is None:
            return jsonify({"error": "会话不存在"}), 404
        return jsonify(detail)

    @app.get("/api/reports/<path:name>")
    def download_report(name):
        directory = user_report_dir(report_base, session["user_id"])
        return send_from_directory(directory, name, as_attachment=True)

    return app


def main():
    if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
        sys.stdout.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="业绩数据分析AI助手 Web 服务")
    parser.add_argument(
        "--create-user", metavar="USERNAME", help="预置账号（密码交互输入）后退出"
    )
    args = parser.parse_args()
    if args.create_user:
        store = AppStore()
        password = getpass.getpass("密码：")
        store.create_user(args.create_user, generate_password_hash(password))
        print(f"已创建用户：{args.create_user}")
        return

    app = create_web_app()
    url = f"http://{WEB_HOST}:{WEB_PORT}"
    print(INTRO)
    print(f"\n服务地址：{url}（Ctrl+C 停止）")
    if AUTO_OPEN_BROWSER:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    from waitress import serve

    serve(app, host=WEB_HOST, port=WEB_PORT, threads=WEB_THREADS)


if __name__ == "__main__":
    main()
