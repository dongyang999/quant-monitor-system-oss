# -*- coding: utf-8 -*-
"""公共工具：环境变量加载、路径常量、北京时间与交易时段判断。"""

import datetime as dt
import json
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
STATE_PATH = os.path.join(BASE_DIR, "state.json")

# 北京时间固定为 UTC+8（无夏令时）
CST = dt.timezone(dt.timedelta(hours=8))


def load_dotenv(path=None):
    """加载 .env 文件（不覆盖已存在的环境变量）。"""
    path = path or os.path.join(BASE_DIR, ".env")
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def shanghai_now():
    """返回当前北京时间（带时区）。"""
    return dt.datetime.now(CST)


def is_trading_window(now=None):
    """是否处于可执行监测的时间窗（工作日，覆盖集合竞价到收盘后）。"""
    now = now or shanghai_now()
    if now.weekday() >= 5:  # 周六 / 周日
        return False
    minutes = now.hour * 60 + now.minute
    morning = 9 * 60 + 15 <= minutes <= 11 * 60 + 35
    afternoon = 12 * 60 + 55 <= minutes <= 16 * 60
    return morning or afternoon


def is_report_time(now=None):
    """收盘简报时间窗：工作日 15:00-16:00（容忍 GitHub Actions 调度延迟）。"""
    now = now or shanghai_now()
    if now.weekday() >= 5:
        return False
    minutes = now.hour * 60 + now.minute
    return 15 * 60 <= minutes <= 16 * 60


def load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except json.JSONDecodeError as e:
        print(f"[警告] 配置文件解析失败 {path}: {e}")
        return default


def save_json(path, data):
    """原子写入 JSON（先写临时文件再替换，避免写入中断损坏文件）。"""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def load_config():
    """Load monitor configuration.

    Priority: QUANT_MONITOR_CONFIG_JSON environment variable (recommended for
    GitHub Actions Secrets, so a personal watchlist never enters the repo),
    then the local config.json file (git-ignored).
    """
    raw = os.environ.get("QUANT_MONITOR_CONFIG_JSON", "").strip()
    if raw:
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                return data
            print("[警告] QUANT_MONITOR_CONFIG_JSON 不是 JSON 对象，已忽略")
        except json.JSONDecodeError as e:
            print(f"[警告] QUANT_MONITOR_CONFIG_JSON 解析失败: {e}")
    return load_json(CONFIG_PATH, {})
