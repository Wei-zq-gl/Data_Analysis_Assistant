"""项目公共配置：目录路径、模型接口与 Web 服务参数

各入口与核心层统一从这里读取，避免同一项配置在多个文件里各写一份。
"""

import os

from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# 本地运行时加载项目根目录的 .env；已存在的环境变量优先，容器注入的变量不会被覆盖
load_dotenv(os.path.join(BASE_DIR, ".env"))

# 数据文件与结果目录；容器部署时用环境变量把应用库与报告指到挂载目录
DATA_DB_PATH = os.path.join(BASE_DIR, "data.sqlite")
APP_DB_PATH = os.getenv("APP_DB_PATH") or os.path.join(BASE_DIR, "app.sqlite")
REPORT_DIR = os.getenv("REPORT_DIR") or os.path.join(BASE_DIR, "reports")

# Agicto 的 OpenAI 兼容接口
LLM_BASE_URL = "https://api.agicto.cn/v1"
LLM_API_KEY_ENV = "AGICTO_API_KEY"
DEFAULT_MODEL = "cs-deepseek-v4.1-flash-1017"
# 关闭深度思考：不再先输出大段推理内容，响应更快也更省 token
THINKING_DISABLED = {"thinking": {"type": "disabled"}}


def llm_api_key():
    """读取模型接口的 Key，缺失时直接报错"""
    api_key = os.getenv(LLM_API_KEY_ENV)
    if not api_key:
        raise RuntimeError(f"未设置 {LLM_API_KEY_ENV} 环境变量")
    return api_key

# Web 服务；容器内需要监听 0.0.0.0 才能被端口映射访问
WEB_HOST = os.getenv("WEB_HOST", "127.0.0.1")
WEB_PORT = int(os.getenv("WEB_PORT", "5000"))
SECRET_KEY_ENV = "SECRET_KEY"


def secret_key():
    """读取 Flask 会话签名密钥，缺失时直接报错"""
    key = os.getenv(SECRET_KEY_ENV)
    if not key:
        raise RuntimeError(f"未设置 {SECRET_KEY_ENV} 环境变量")
    return key
