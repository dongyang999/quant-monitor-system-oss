# -*- coding: utf-8 -*-
"""通知推送：Bark（iOS）+ PushPlus（微信），密钥一律从环境变量读取。"""

import os

import requests

from common import load_dotenv

load_dotenv()


def normalize_bark_key(value):
    """兼容误填完整 Bark 地址的情况（https://api.day.app/YOUR_BARK_KEY/），只保留 Key 本身。"""
    key = (value or "").strip()
    if "api.day.app/" in key:
        key = key.split("api.day.app/", 1)[1]
    key = key.split("?", 1)[0].strip("/").strip()
    return key


_RAW_BARK_KEY = os.environ.get("BARK_KEY", "").strip()
BARK_KEY = normalize_bark_key(_RAW_BARK_KEY)
PUSHPLUS_TOKEN = os.environ.get("PUSHPLUS_TOKEN", "").strip()

BARK_GROUP = "股票量化监控"
BARK_ICON = "https://img.icons8.com/color/96/000000/line-chart.png"


def _mask(value, prefix_len=5):
    """脱敏显示：只打印前几位，用于验证环境变量已正确加载。"""
    value = value or ""
    if not value:
        return "(空)"
    if len(value) <= prefix_len:
        return value[:1] + "***"
    return value[:prefix_len] + "***"


def send_bark_message(title, content):
    """通过 Bark 推送（POST JSON，支持换行排版）。"""
    if not BARK_KEY:
        print("[Bark] 未配置 BARK_KEY，跳过推送（Bark 为必选通道，步骤将判定为失败）")
        return False
    if "api.day.app/" in _RAW_BARK_KEY:
        print("[Bark] 提示：BARK_KEY 填的是完整地址，已自动提取 Key；建议改为只填 Key")
    try:
        url = f"https://api.day.app/{BARK_KEY}/"
        payload = {
            "title": title,
            "body": content,
            "sound": "alarm",
            "group": BARK_GROUP,
            "level": "timeSensitive",
            "icon": BARK_ICON,
        }
        resp = requests.post(url, json=payload, timeout=10)
        print(f"[Bark] HTTP 状态码 = {resp.status_code}")
        data = resp.json()
        ok = resp.status_code == 200 and data.get("code") == 200
        print(f"[Bark] {'推送成功' if ok else '推送失败'} - {data.get('message')}")
        return ok
    except Exception as e:
        print(f"ERROR: Bark 请求异常: {e}")
        return False


def send_pushplus_message(title, html_content):
    """通过 PushPlus 推送微信（可选）。"""
    if not PUSHPLUS_TOKEN:
        print("[PushPlus] 未配置 PUSHPLUS_TOKEN，跳过推送（可选通道，不影响运行结果）")
        return True
    try:
        url = "http://www.pushplus.plus/send"
        resp = requests.post(
            url,
            json={
                "token": PUSHPLUS_TOKEN,
                "title": title,
                "content": html_content,
                "template": "html",
            },
            timeout=10,
            proxies={"http": None, "https": None},
        )
        print(f"[PushPlus] HTTP 状态码 = {resp.status_code}")
        data = resp.json()
        ok = resp.status_code == 200 and data.get("code") == 200
        print(f"[PushPlus] {'推送成功' if ok else '推送失败'} - {data.get('msg')}")
        return ok
    except Exception as e:
        print(f"ERROR: PushPlus 请求异常: {e}")
        return False


def notify(title, text_content, html_content):
    """同时推送 Bark 与 PushPlus。"""
    bark_ok = send_bark_message(title, text_content)
    wx_ok = send_pushplus_message(title, html_content)
    return bark_ok and wx_ok
