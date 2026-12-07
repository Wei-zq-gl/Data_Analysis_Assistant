"""应用库：用户、会话、消息、任务与任务事件

分析数据在只读的 data.sqlite；需要写入的应用状态单独放 app.sqlite，
避免写事务影响分析查询。每次操作新建连接，写操作都是短事务。
"""

import json
import sqlite3
import time
from datetime import datetime

from config import APP_DB_PATH

TERMINAL_STATUSES = ("done", "cancelled", "error", "interrupted")

SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS users (
      id            INTEGER PRIMARY KEY AUTOINCREMENT,
      username      TEXT NOT NULL UNIQUE,
      password_hash TEXT NOT NULL,
      is_active     INTEGER NOT NULL DEFAULT 1,
      created_at    TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS sessions (
      id          TEXT PRIMARY KEY,
      user_id     INTEGER NOT NULL REFERENCES users(id),
      title       TEXT NOT NULL DEFAULT '',
      last_job_id TEXT,
      updated_at  REAL NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS messages (
      id          INTEGER PRIMARY KEY AUTOINCREMENT,
      session_id  TEXT NOT NULL REFERENCES sessions(id),
      seq         INTEGER NOT NULL,
      query       TEXT NOT NULL,
      answer      TEXT NOT NULL,
      result_json TEXT NOT NULL,
      created_at  REAL NOT NULL,
      UNIQUE (session_id, seq)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS jobs (
      id         TEXT PRIMARY KEY,
      user_id    INTEGER NOT NULL REFERENCES users(id),
      session_id TEXT NOT NULL,
      query      TEXT NOT NULL,
      status     TEXT NOT NULL,
      cursor     INTEGER NOT NULL DEFAULT 0,
      paused     INTEGER NOT NULL DEFAULT 0,
      wait_json  TEXT,
      created_at REAL NOT NULL,
      updated_at REAL NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS job_events (
      job_id  TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
      seq     INTEGER NOT NULL,
      payload TEXT NOT NULL,
      PRIMARY KEY (job_id, seq)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS user_prefs (
      user_id    INTEGER PRIMARY KEY REFERENCES users(id),
      prefs_json TEXT NOT NULL,
      updated_at REAL NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, seq)",
    "CREATE INDEX IF NOT EXISTS idx_jobs_user ON jobs(user_id, updated_at)",
    "CREATE INDEX IF NOT EXISTS idx_jobs_session ON jobs(session_id, status)",
]


class AppStore:
    """应用库的读写入口；构造时会建表并把上次遗留的运行中任务标记为中断"""

    def __init__(self, db_path=APP_DB_PATH):
        self.db_path = db_path
        self.init()

    def connect(self):
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def init(self):
        conn = self.connect()
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            for statement in SCHEMA:
                conn.execute(statement)
            conn.execute(
                "UPDATE jobs SET status='interrupted', paused=0, updated_at=? "
                "WHERE status IN ('running', 'waiting', 'paused')",
                (time.time(),),
            )
            conn.commit()
        finally:
            conn.close()

    def _one(self, sql, params):
        conn = self.connect()
        try:
            return conn.execute(sql, params).fetchone()
        finally:
            conn.close()

    def _all(self, sql, params):
        conn = self.connect()
        try:
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()

    # ---------------------------------------------------------------- 用户

    def get_user_by_username(self, username):
        return self._one("SELECT * FROM users WHERE username = ?", (username,))

    def get_user(self, user_id):
        return self._one("SELECT * FROM users WHERE id = ?", (user_id,))

    def create_user(self, username, password_hash):
        conn = self.connect()
        try:
            cursor = conn.execute(
                "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)",
                (username, password_hash, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
            )
            conn.commit()
            return cursor.lastrowid
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"用户已存在：{username}") from exc
        finally:
            conn.close()

    def update_password(self, user_id, password_hash):
        """重置指定用户的密码哈希"""
        conn = self.connect()
        try:
            conn.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?",
                (password_hash, user_id),
            )
            conn.commit()
        finally:
            conn.close()

    # ---------------------------------------------------------------- 会话

    def ensure_session(self, session_id, user_id):
        conn = self.connect()
        try:
            conn.execute(
                "INSERT OR IGNORE INTO sessions (id, user_id, title, updated_at) "
                "VALUES (?, ?, '', ?)",
                (session_id, user_id, time.time()),
            )
            conn.commit()
        finally:
            conn.close()

    def get_session(self, session_id):
        return self._one("SELECT * FROM sessions WHERE id = ?", (session_id,))

    def set_last_job(self, session_id, job_id):
        conn = self.connect()
        try:
            conn.execute(
                "UPDATE sessions SET last_job_id = ?, updated_at = ? WHERE id = ?",
                (job_id, time.time(), session_id),
            )
            conn.commit()
        finally:
            conn.close()

    def list_sessions(self, user_id):
        rows = self._all(
            "SELECT s.id, s.title, s.updated_at, COUNT(m.id) AS message_count "
            "FROM sessions s LEFT JOIN messages m ON m.session_id = s.id "
            "WHERE s.user_id = ? GROUP BY s.id HAVING COUNT(m.id) > 0 "
            "ORDER BY s.updated_at DESC",
            (user_id,),
        )
        return [dict(row) for row in rows]

    def detail(self, session_id):
        session = self.get_session(session_id)
        if session is None:
            return None
        messages = self.messages(session_id)
        if not messages and not session["last_job_id"]:
            return None
        return {
            "id": session["id"],
            "title": session["title"],
            "messages": messages,
            "last_job_id": session["last_job_id"] or "",
        }

    def history(self, session_id, limit=10):
        """取最近几轮问答，按时间正序返回；附带上一轮 SQL 与结果列"""
        rows = self._all(
            "SELECT query, answer, result_json FROM messages WHERE session_id = ? "
            "ORDER BY seq DESC LIMIT ?",
            (session_id, limit),
        )
        items = []
        for row in reversed(rows):
            result = json.loads(row["result_json"] or "{}")
            table = result.get("table") or {}
            items.append(
                {
                    "query": row["query"],
                    "answer": row["answer"],
                    "sql": result.get("sql") or "",
                    "columns": table.get("columns") or [],
                }
            )
        return items

    def messages(self, session_id):
        rows = self._all(
            "SELECT query, result_json FROM messages WHERE session_id = ? ORDER BY seq",
            (session_id,),
        )
        return [
            {"query": row["query"], "result": json.loads(row["result_json"])}
            for row in rows
        ]

    def append_message(self, session_id, query, answer, result, title=""):
        payload = json.dumps(result, ensure_ascii=False)
        now = time.time()
        conn = self.connect()
        try:
            # 先拿写锁再读最大序号，避免并发时撞 UNIQUE(session_id, seq)
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) + 1 FROM messages WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            conn.execute(
                "INSERT INTO messages (session_id, seq, query, answer, result_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (session_id, row[0], query, answer, payload, now),
            )
            conn.execute(
                "UPDATE sessions SET "
                "title = CASE WHEN title = '' THEN ? ELSE title END, "
                "updated_at = ? WHERE id = ?",
                (title, now, session_id),
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # ---------------------------------------------------------------- 用户偏好

    def get_prefs(self, user_id):
        row = self._one(
            "SELECT prefs_json FROM user_prefs WHERE user_id = ?", (user_id,)
        )
        return json.loads(row["prefs_json"]) if row is not None else {}

    def save_prefs(self, user_id, prefs):
        conn = self.connect()
        try:
            conn.execute(
                "INSERT INTO user_prefs (user_id, prefs_json, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET "
                "prefs_json = excluded.prefs_json, updated_at = excluded.updated_at",
                (user_id, json.dumps(prefs, ensure_ascii=False), time.time()),
            )
            conn.commit()
        finally:
            conn.close()

    # ---------------------------------------------------------------- 任务与事件

    def create_job(self, job_id, user_id, session_id, query):
        now = time.time()
        conn = self.connect()
        try:
            conn.execute(
                "INSERT INTO jobs "
                "(id, user_id, session_id, query, status, cursor, paused, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 'running', 0, 0, ?, ?)",
                (job_id, user_id, session_id, query, now, now),
            )
            conn.commit()
        finally:
            conn.close()

    def get_job(self, job_id):
        return self._one("SELECT * FROM jobs WHERE id = ?", (job_id,))

    def active_job(self, session_id):
        """同会话最近一个未结束的任务；新提问前用它取消旧任务"""
        return self._one(
            "SELECT * FROM jobs WHERE session_id = ? "
            "AND status IN ('running', 'waiting', 'paused') "
            "ORDER BY created_at DESC LIMIT 1",
            (session_id,),
        )

    def update_job(self, job_id, status=None, cursor=None, paused=None, wait=None):
        fields = ["updated_at = ?"]
        params = [time.time()]
        if status is not None:
            fields.append("status = ?")
            params.append(status)
        if cursor is not None:
            fields.append("cursor = ?")
            params.append(int(cursor))
        if paused is not None:
            fields.append("paused = ?")
            params.append(1 if paused else 0)
        if wait is not None or status in ("running", "done", "cancelled", "error"):
            fields.append("wait_json = ?")
            params.append(
                json.dumps(wait, ensure_ascii=False) if wait is not None else None
            )
        params.append(job_id)
        conn = self.connect()
        try:
            conn.execute(f"UPDATE jobs SET {', '.join(fields)} WHERE id = ?", params)
            conn.commit()
        finally:
            conn.close()

    def append_event(self, job_id, payload):
        conn = self.connect()
        try:
            conn.execute(
                "INSERT INTO job_events (job_id, seq, payload) "
                "SELECT ?, COALESCE(MAX(seq), 0) + 1, ? FROM job_events WHERE job_id = ?",
                (job_id, json.dumps(payload, ensure_ascii=False), job_id),
            )
            conn.commit()
        finally:
            conn.close()

    def events(self, job_id, cursor=0):
        rows = self._all(
            "SELECT payload FROM job_events WHERE job_id = ? AND seq > ? ORDER BY seq",
            (job_id, cursor),
        )
        return [json.loads(row["payload"]) for row in rows]
