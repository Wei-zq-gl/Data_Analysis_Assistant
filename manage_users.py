"""按 users.csv 批量维护账号：不存在则创建，已存在则重置密码

用法：
    1. 编辑同目录下的 users.csv，每行一个账号：用户名,密码
    2. 执行 python manage_users.py

说明：
    - 以 # 开头的行和空行会被忽略；密码从第一个逗号后开始，可以包含逗号
    - 从文件中删除某行不会删除已有账号，只新增或改密
    - 执行时会初始化应用库并把运行中的任务标记为中断，请在服务空闲时执行
"""

from pathlib import Path

from werkzeug.security import generate_password_hash

from app_db import AppStore

USER_FILE = Path(__file__).resolve().parent / "users.csv"


def read_accounts():
    """解析账号文件，返回 [(用户名, 密码), ...]"""
    if not USER_FILE.exists():
        raise SystemExit(f"找不到账号文件：{USER_FILE}")
    accounts = []
    for lineno, raw in enumerate(USER_FILE.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "," not in line:
            raise SystemExit(f"第 {lineno} 行格式错误，应为 用户名,密码：{line}")
        username, password = (part.strip() for part in line.split(",", 1))
        if not username or not password:
            raise SystemExit(f"第 {lineno} 行用户名或密码为空")
        accounts.append((username, password))
    return accounts


def main():
    store = AppStore()
    seen = set()
    created = updated = 0
    for username, password in read_accounts():
        if username in seen:
            raise SystemExit(f"账号文件里用户名重复：{username}")
        seen.add(username)
        digest = generate_password_hash(password)
        user = store.get_user_by_username(username)
        if user is None:
            store.create_user(username, digest)
            created += 1
        else:
            store.update_password(user["id"], digest)
            updated += 1
    print(f"完成：新建 {created} 个，更新密码 {updated} 个")


if __name__ == "__main__":
    main()
