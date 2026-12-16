# -*- coding: utf-8 -*-
"""
股票量化监控系统（GitHub Actions 自动执行版）
================================================
- 多数据源实时行情：新浪财经 -> 腾讯财经 -> 东方财富（自动容错）
- 监控规则：
    1. 压力位 / 支撑位状态变化（突破、跌破、回归区间）
    2. 单日涨跌幅阈值提醒（可选，按股票配置）
    3. 每日收盘量化简报（可选）
- 推送：Bark（iOS）+ PushPlus（微信，可选）
- 状态持久化到 state.json（本地文件 / Actions 缓存），跨运行去重，避免重复推送

用法：
    python monitor.py            # 正常模式（非交易时段自动跳过）
    python monitor.py --force    # 强制运行（本地测试用）
"""

import os
import sys

import requests

from common import (
    BASE_DIR,
    CONFIG_PATH,
    load_config,
    STATE_PATH,
    is_report_time,
    is_trading_window,
    load_json,
    save_json,
    shanghai_now,
)
from notify import BARK_KEY, PUSHPLUS_TOKEN, notify
from indicators import compute_metrics
from margin import fetch_margin_market, fetch_margin_stock

# 兼容 Windows GBK 控制台：emoji 日志用 UTF-8 输出，避免 UnicodeEncodeError
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

UA = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    )
}
TIMEOUT = 8

STATUS_LABELS = {
    "above_pressure": "突破压力位",
    "below_support": "跌破支撑位",
    "zone": "位于攻防区间内",
}


# ================= 1. 行情数据源 =================

def fetch_sina(code, market):
    """新浪财经实时行情。"""
    symbol = f"{market}{code}"
    url = f"http://hq.sinajs.cn/list={symbol}"
    headers = {**UA, "Referer": "http://finance.sina.com.cn"}
    resp = requests.get(
        url, headers=headers, timeout=TIMEOUT, proxies={"http": None, "https": None}
    )
    resp.encoding = "gbk"
    content = resp.text.split('="', 1)[1].split('";', 1)[0]
    fields = content.split(",")
    if len(fields) < 30:
        raise ValueError("新浪接口数据格式异常")
    prev_close = float(fields[2])
    current = float(fields[3])
    return {
        "name": fields[0],
        "current": current,
        "prev_close": prev_close,
        "open": float(fields[1]),
        "high": float(fields[4]),
        "low": float(fields[5]),
        "volume_hands": round(float(fields[8] or 0) / 100, 2),
        "amount_yi": round(float(fields[9] or 0) / 1e8, 2),
        "change_amount": round(current - prev_close, 2),
        "change_pct": round((current - prev_close) / prev_close * 100, 2) if prev_close else 0.0,
        "source": "新浪",
    }


def fetch_tencent(code, market):
    """腾讯财经实时行情。"""
    symbol = f"{market}{code}"
    url = f"http://qt.gtimg.cn/q={symbol}"
    resp = requests.get(url, headers=UA, timeout=TIMEOUT, proxies={"http": None, "https": None})
    resp.encoding = "gbk"
    if '="' not in resp.text:
        raise ValueError("腾讯接口返回空")
    content = resp.text.split('="', 1)[1].split('";', 1)[0]
    fields = content.split("~")
    if len(fields) < 40:
        raise ValueError("腾讯接口数据格式异常")
    prev_close = float(fields[4])
    current = float(fields[3])
    return {
        "name": fields[1],
        "current": current,
        "prev_close": prev_close,
        "open": float(fields[5] or 0),
        "high": float(fields[33] or 0),
        "low": float(fields[34] or 0),
        "volume_hands": float(fields[36] or 0),
        "amount_yi": round(float(fields[37] or 0) / 10000, 2),  # 腾讯成交额单位为万元
        "change_amount": round(current - prev_close, 2),
        "change_pct": round((current - prev_close) / prev_close * 100, 2) if prev_close else 0.0,
        "source": "腾讯",
    }


def fetch_eastmoney(code, market):
    """东方财富实时行情（push2 接口）。"""
    secid = f"{'0' if market == 'sz' else '1'}.{code}"
    url = "https://push2.eastmoney.com/api/qt/stock/get"
    params = {"secid": secid, "fields": "f43,f44,f45,f46,f47,f48,f57,f58,f59,f60"}
    resp = requests.get(
        url, params=params, headers=UA, timeout=TIMEOUT, proxies={"http": None, "https": None}
    )
    data = resp.json().get("data")
    if not data:
        raise ValueError("东财接口返回空")
    scale = 10 ** int(data.get("f59") or 2)

    def price(v):
        if v in (None, "-", ""):
            return 0.0
        return round(float(v) / scale, 4)

    current = price(data.get("f43"))
    prev_close = price(data.get("f60"))
    return {
        "name": data.get("f58") or "",
        "current": current,
        "prev_close": prev_close,
        "open": price(data.get("f46")),
        "high": price(data.get("f44")),
        "low": price(data.get("f45")),
        "volume_hands": float(data.get("f47") or 0),
        "amount_yi": round(float(data.get("f48") or 0) / 1e8, 2),
        "change_amount": round(current - prev_close, 2),
        "change_pct": round((current - prev_close) / prev_close * 100, 2) if prev_close else 0.0,
        "source": "东方财富",
    }


FETCHERS = (fetch_sina, fetch_tencent, fetch_eastmoney)


def fetch_realtime(code, market, name):
    """按顺序尝试多个数据源，全部失败才抛异常。"""
    errors = []
    for fetcher in FETCHERS:
        try:
            data = fetcher(code, market)
            if data["current"] > 0:
                data["name"] = name or data["name"] or code
                print(
                    f"[{name}({code})] 行情获取成功（{data['source']}）："
                    f"{data['current']:.2f} 元，涨跌 {data['change_pct']:+.2f}%"
                )
                return data
        except Exception as e:
            errors.append(f"{fetcher.__name__}: {e}")
    raise RuntimeError("所有行情源均失败：" + " | ".join(errors))


# ================= 2. K线数据源与技术指标 =================

INDICATOR_DEFAULTS = {
    "periods": [5, 10, 20, 60],
    "rsi_period": 14,
    "rsi_oversold": 30,
    "rsi_overbought": 70,
    "volume_surge": 1.5,
    "atr_multiplier": 2.0,
    "margin_stock_threshold": 0.5,
    "margin_market_bull": 0.3,
    "margin_market_bear": 0.3,
    "score_add": 3.0,
    "score_hold_high": 1.0,
    "score_hold_low": -1.0,
    "score_cut": -3.0,
}


def fetch_kline_tencent(code, market, limit=120):
    """腾讯财经日 K 线（前复权）。"""
    symbol = f"{market}{code}"
    url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={symbol},day,,,{limit},qfq"
    resp = requests.get(
        url,
        headers={**UA, "Referer": "https://gu.qq.com/"},
        timeout=TIMEOUT,
        proxies={"http": None, "https": None},
    )
    data = resp.json().get("data", {}).get(symbol, {})
    rows = data.get("qfqday") or data.get("day") or []
    if not rows:
        raise ValueError("腾讯K线返回空")
    klines = []
    for row in rows:
        if len(row) < 6:
            continue
        klines.append(
            {
                "date": row[0],
                "open": float(row[1]),
                "close": float(row[2]),
                "high": float(row[3]),
                "low": float(row[4]),
                "volume": float(row[5]),
            }
        )
    return klines


def fetch_kline_eastmoney(code, market, limit=120):
    """东方财富日 K 线（前复权）。"""
    secid = f"{'0' if market == 'sz' else '1'}.{code}"
    url = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
    params = {
        "secid": secid,
        "klt": 101,
        "fqt": 1,
        "lmt": limit,
        "end": "20500101",
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58",
    }
    resp = requests.get(
        url,
        params=params,
        headers=UA,
        timeout=TIMEOUT,
        proxies={"http": None, "https": None},
    )
    data = resp.json().get("data") or {}
    rows = data.get("klines") or []
    if not rows:
        raise ValueError("东财K线返回空")
    klines = []
    for row in rows:
        p = row.split(",")
        if len(p) < 6:
            continue
        klines.append(
            {
                "date": p[0],
                "open": float(p[1]),
                "close": float(p[2]),
                "high": float(p[3]),
                "low": float(p[4]),
                "volume": float(p[5]),
            }
        )
    return klines


KLINE_FETCHERS = (fetch_kline_tencent, fetch_kline_eastmoney)


def fetch_klines(code, market):
    """按顺序尝试多个 K 线源；全部失败返回空列表（指标建议降级为仅价格/涨跌）。"""
    errors = []
    for fetcher in KLINE_FETCHERS:
        try:
            klines = fetcher(code, market)
            if len(klines) >= 20:
                print(f"[{code}] K线获取成功：{len(klines)} 根")
                return klines
        except Exception as e:
            errors.append(f"{fetcher.__name__}: {e}")
    print(f"[{code}] K线获取失败：{' | '.join(errors)}（指标建议降级）")
    return []


def build_suggestion(info, data, metrics, cfg, margin=None):
    """基于趋势/动能/量能/关键位的规则评分，给出加仓或减仓参考。"""
    score = 0.0
    reasons = []
    cur = data["current"]
    change_pct = data["change_pct"]

    ma5 = metrics.get("ma5")
    ma10 = metrics.get("ma10")
    ma20 = metrics.get("ma20")
    rsi14 = metrics.get("rsi14")
    diff = metrics.get("macd_diff")
    dea = metrics.get("macd_dea")
    vol_ratio = metrics.get("vol_ratio")

    if ma20 is not None:
        if cur >= ma20:
            score += 2.0
            reasons.append("价格在MA20上方")
        else:
            score -= 2.0
            reasons.append("价格在MA20下方")
    if None not in (ma5, ma10, ma20):
        if ma5 > ma10 > ma20:
            score += 1.0
            reasons.append("均线多头排列")
        elif ma5 < ma10 < ma20:
            score -= 1.0
            reasons.append("均线空头排列")
    if rsi14 is not None:
        if rsi14 < cfg["rsi_oversold"]:
            score += 1.0
            reasons.append(f"RSI超卖({rsi14:.0f})")
        elif rsi14 > cfg["rsi_overbought"]:
            score -= 1.0
            reasons.append(f"RSI超买({rsi14:.0f})")
    if diff is not None and dea is not None:
        if diff > dea:
            score += 1.0
            reasons.append("MACD多头")
        else:
            score -= 1.0
            reasons.append("MACD空头")
    if vol_ratio is not None and vol_ratio >= cfg["volume_surge"]:
        if change_pct >= 0:
            score += 0.5
            reasons.append(f"放量上涨({vol_ratio:.1f}倍)")
        else:
            score -= 0.5
            reasons.append(f"放量下跌({vol_ratio:.1f}倍)")
    if margin and margin.get("change_pct") is not None:
        mchg = margin["change_pct"]
        if mchg >= cfg["margin_stock_threshold"]:
            score += 0.5
            reasons.append(f"融资余额+{mchg:.1f}%")
        elif mchg <= -cfg["margin_stock_threshold"]:
            score -= 0.5
            reasons.append(f"融资余额{mchg:.1f}%")
    if change_pct >= 5:
        score += 0.5
        reasons.append("单日大涨")
    elif change_pct <= -5:
        score -= 0.5
        reasons.append("单日大跌")

    pressure = info.get("pressure")
    support = info.get("support")
    if pressure is not None and cur >= pressure:
        score += 1.0
        reasons.append("突破压力位")
    if support is not None and cur <= support:
        score -= 1.0
        reasons.append("跌破支撑位")

    score = round(score, 1)
    if support is not None and cur <= support:
        action = "风险（已跌破支撑位）"
    elif pressure is not None and cur >= pressure:
        action = "突破压力位（偏多）" if score >= 2 else "压力位附近（观察）"
    elif score >= cfg["score_add"]:
        action = "可加仓"
    elif score >= cfg["score_hold_high"]:
        action = "持有（偏多）"
    elif score > cfg["score_hold_low"]:
        action = "持有/观望"
    elif score > cfg["score_cut"]:
        action = "持有（偏弱）"
    else:
        action = "建议减仓"
    return {"action": action, "score": score, "reasons": reasons}


# ================= 3. 监控规则与事件生成 =================

def make_event(info, data, status_label, suggestion=None):
    """生成一条推送事件（Bark 纯文本版 + PushPlus HTML 版）。"""
    code = info["code"]
    name = info["name"]
    pressure = info.get("pressure")
    support = info.get("support")
    dist_pressure = dist_support = None
    if pressure is not None:
        dist_pressure = (pressure - data["current"]) / data["current"] * 100
    if support is not None:
        dist_support = (data["current"] - support) / data["current"] * 100

    title = f"📈【盘口量化报告】{name}({code}) {status_label}"
    lines = [
        f"最新价：{data['current']:.2f} 元（{data['change_pct']:+.2f}% / "
        f"{data['change_amount']:+.2f} 元）",
        f"状态评估：{status_label}",
        "---------------------",
        "📊 盘口数据：",
        f"· 今开 {data['open']:.2f} | 昨收 {data['prev_close']:.2f}",
        f"· 最高 {data['high']:.2f} | 最低 {data['low']:.2f}",
        f"· 成交额 {data['amount_yi']} 亿元",
        "---------------------",
    ]
    if dist_pressure is not None:
        lines.append(f"🛡️ 压力位（天花板）：{pressure:.2f} 元（距 {dist_pressure:+.2f}%）")
    if dist_support is not None:
        lines.append(f"🛡️ 支撑位（地板）：{support:.2f} 元（距 {dist_support:+.2f}%）")
    if suggestion:
        lines.append("---------------------")
        lines.append(f"💡 操作建议：{suggestion['action']}（评分 {suggestion['score']:+.1f}）")
        if suggestion["reasons"]:
            lines.append("依据：" + "；".join(suggestion["reasons"]))
    text = "\n".join(lines)

    color = "red" if data["change_pct"] >= 0 else "green"
    html = f"<h3>{name} ({code}) 盘口量化评估</h3>"
    html += (
        f"<p><b>最新价格：</b><font color=\"{color}\">{data['current']:.2f} 元"
        f"（{data['change_pct']:+.2f}% / {data['change_amount']:+.2f} 元）</font></p>"
    )
    html += f"<p><b>系统评级：</b>{status_label}</p><hr>"
    html += (
        "<p><b>📊 行情动态：</b><br>"
        f"· 今开：{data['open']:.2f} | 昨收：{data['prev_close']:.2f}<br>"
        f"· 最高：{data['high']:.2f} | 最低：{data['low']:.2f}<br>"
        f"· 成交总额：<b>{data['amount_yi']} 亿元</b></p><hr>"
    )
    html += "<p><b>🛡️ 关键卡位监控：</b><br>"
    if dist_pressure is not None:
        html += f"· 压力位（天花板）：<b>{pressure:.2f} 元</b>（距 {dist_pressure:+.2f}%）<br>"
    if dist_support is not None:
        html += f"· 支撑位（地板）：<b>{support:.2f} 元</b>（距 {dist_support:+.2f}%）<br>"
    html += "</p>"
    if suggestion:
        act = suggestion["action"]
        if any(k in act for k in ("加仓", "偏多", "突破")):
            act_color = "#c00"
        elif any(k in act for k in ("减仓", "风险", "偏弱")):
            act_color = "#0a0"
        else:
            act_color = "#888"
        html += (
            f"<p><b>💡 操作建议：</b><font color=\"{act_color}\">{act}</font>"
            f"（评分 {suggestion['score']:+.1f}）</p>"
        )
        if suggestion["reasons"]:
            html += (
                '<p style="font-size:12px;color:#666">依据：'
                + "；".join(suggestion["reasons"])
                + "</p>"
            )

    return {"title": title, "text": text, "html": html}


def evaluate_stock(info, data, state, suggestion=None, triggers=None):
    """
    根据实时行情判断事件并更新持久化状态。
    只有状态真正变化（产生事件或需要重置去重标记）时才写 state，否则保持干净。
    """
    code = info["code"]
    st = state.setdefault(code, {})
    events = []
    dirty = False
    name = info["name"]

    # ---- 压力位 / 支撑位状态 ----
    current = data["current"]
    pressure = info.get("pressure")
    support = info.get("support")
    if pressure is not None and current >= pressure:
        new_status = "above_pressure"
    elif support is not None and current <= support:
        new_status = "below_support"
    else:
        new_status = "zone"

    old_status = st.get("status")
    if new_status != old_status:
        st["status"] = new_status
        dirty = True
        if not old_status:
            if triggers is not None:
                triggers.append(f"{name}({code}) 初始化监测")
            events.append(
                make_event(
                    info,
                    data,
                    f"初始化监测 - {STATUS_LABELS.get(new_status, new_status)}",
                    suggestion,
                )
            )
        else:
            if triggers is not None:
                triggers.append(f"{name}({code}) {STATUS_LABELS.get(new_status, new_status)}")
            events.append(
                make_event(info, data, STATUS_LABELS.get(new_status, new_status), suggestion)
            )

    # ---- 涨跌幅阈值提醒（按股票可选配置）----
    threshold = info.get("alert_change_pct")
    if threshold:
        if data["change_pct"] >= threshold:
            direction = "up"
        elif data["change_pct"] <= -threshold:
            direction = "down"
        else:
            direction = None
        if st.get("pct_alert_dir") != direction:
            st["pct_alert_dir"] = direction
            dirty = True
            if direction:
                tag = "📈 涨幅提醒" if direction == "up" else "📉 跌幅提醒"
                if triggers is not None:
                    triggers.append(f"{name}({code}) {tag}（±{threshold}%）")
                events.append(make_event(info, data, f"{tag}（阈值 ±{threshold}%）", suggestion))

    if dirty:
        st["last_price"] = current
        st["last_change_pct"] = data["change_pct"]
        st["last_update"] = shanghai_now().isoformat(timespec="seconds")

    return events


def compute_status_label(info, data):
    """当前状态标签（用于收盘简报展示）。"""
    current = data["current"]
    pressure = info.get("pressure")
    support = info.get("support")
    if pressure is not None and current >= pressure:
        return STATUS_LABELS["above_pressure"]
    if support is not None and current <= support:
        return STATUS_LABELS["below_support"]
    return STATUS_LABELS["zone"]


def _trend_label(metrics):
    """均线形态：多头排列 / 空头排列 / 震荡整理。"""
    ma5, ma10, ma20 = metrics.get("ma5"), metrics.get("ma10"), metrics.get("ma20")
    if None in (ma5, ma10, ma20):
        return "趋势不明"
    if ma5 > ma10 > ma20:
        return "多头排列"
    if ma5 < ma10 < ma20:
        return "空头排列"
    return "震荡整理"


def _rsi_label(rsi14, cfg):
    if rsi14 is None:
        return None
    if rsi14 < cfg["rsi_oversold"]:
        return "超卖"
    if rsi14 > cfg["rsi_overbought"]:
        return "超买"
    return "中性"


def _volume_label(vol_ratio):
    if vol_ratio is None:
        return None
    if vol_ratio >= 1.5:
        return "放量"
    if vol_ratio <= 0.7:
        return "缩量"
    return "平量"


def _action_bucket(action):
    """把建议归入 偏多/中性/偏弱 三档，用于组合概览。"""
    if any(k in action for k in ("加仓", "偏多", "突破")):
        return "偏多"
    if any(k in action for k in ("减仓", "偏弱", "风险")):
        return "偏弱"
    return "中性"


def build_portfolio_message(results, margin_market, triggers, is_daily=False, cfg=None):
    """把全部自选股 + 两市融资余额合并成一条结构化通知。"""
    cfg = cfg or INDICATOR_DEFAULTS
    now = shanghai_now()
    title = "🌇【收盘量化简报】" if is_daily else f"📈【盘口量化报告】{now:%m-%d %H:%M}"
    lines = [f"📊 自选股量化监控 {now:%Y-%m-%d %H:%M}", "——————————————————"]
    html = f"<h3>自选股量化监控 {now:%Y-%m-%d %H:%M}</h3>"

    buckets = {"偏多": 0, "中性": 0, "偏弱": 0}
    for r in results:
        if r.get("suggestion"):
            buckets[_action_bucket(r["suggestion"].get("action", "中性"))] += 1
    lines.append(f"🏆 组合概览：偏多 {buckets['偏多']} | 中性 {buckets['中性']} | 偏弱 {buckets['偏弱']}")
    html += (
        "<p><b>🏆 组合概览：</b>"
        f"偏多 {buckets['偏多']} | 中性 {buckets['中性']} | 偏弱 {buckets['偏弱']}</p>"
    )

    if margin_market:
        mm = margin_market
        chg = mm["change_pct"]
        if chg >= cfg["margin_market_bull"]:
            adv = "杠杆资金流入，市场偏多"
        elif chg <= -cfg["margin_market_bear"]:
            adv = "杠杆资金流出，市场偏空"
        else:
            adv = "两融资金平稳"
        lines.append(
            f"💹 两市融资余额：{mm['balance_yi'] / 10000:.2f} 万亿"
            f"（较上日 {mm['change_yi']:+.0f} 亿 / {chg:+.2f}%）| {adv}"
        )
        html += (
            "<p>💹 两市融资余额："
            f"{mm['balance_yi'] / 10000:.2f} 万亿（{mm['change_yi']:+.0f} 亿 / {chg:+.2f}%）| {adv}</p>"
        )

    if triggers:
        lines.append("⚠️ 触发提醒：" + "；".join(triggers))
        html += (
            '<p><font color="#e67e22">⚠️ 触发提醒：'
            + "；".join(triggers)
            + "</font></p>"
        )
    lines.append("——————————————————")

    for i, r in enumerate(results, 1):
        name, code = r["name"], r["code"]
        if not r.get("data"):
            lines.append(f"{i}. {name}({code})：行情获取失败")
            html += f'<p>· {name}({code})：<font color="orange">行情获取失败</font></p>'
            continue
        d = r["data"]
        s = r.get("suggestion") or {}
        m = r.get("metrics") or {}
        margin = r.get("margin") or {}
        act = s.get("action", "-")
        score = s.get("score", 0.0)
        bucket = _action_bucket(act)
        dot = "🟢" if bucket == "偏多" else ("🔴" if bucket == "偏弱" else "🟡")
        lines.append(
            f"{dot} {name}({code}) {d['current']:.2f} 元（{d['change_pct']:+.2f}%）"
            f" → {act}（评分 {score:+.1f}）"
        )
        html += (
            f"<p><b>{i}. {dot} {name}({code})</b> {d['current']:.2f} 元"
            f"（{d['change_pct']:+.2f}%） → <b>{act}</b>（评分 {score:+.1f}）</p>"
        )
        reasons = s.get("reasons") or []
        if reasons:
            lines.append("   理由：" + "；".join(reasons[:3]))
            html += (
                '<p style="font-size:12px;color:#666">理由：'
                + "；".join(reasons[:3])
                + "</p>"
            )
        tech_parts = [f"趋势{_trend_label(m)}"]
        rsi_l = _rsi_label(m.get("rsi14"), cfg)
        if rsi_l:
            tech_parts.append(f"RSI {m['rsi14']:.0f}（{rsi_l}）")
        vol_l = _volume_label(m.get("vol_ratio"))
        if vol_l:
            tech_parts.append(vol_l)
        lines.append("   技术：" + " | ".join(tech_parts))

        space_parts = []
        pressure = r.get("pressure")
        support = r.get("support")
        if pressure is not None and d["current"] > 0:
            upside = (pressure - d["current"]) / d["current"] * 100
            space_parts.append(f"上行 {upside:+.1f}%（压力 {pressure:.2f}）")
        if support is not None and d["current"] > 0:
            downside = (support - d["current"]) / d["current"] * 100
            space_parts.append(f"下行 {downside:+.1f}%（支撑 {support:.2f}）")
        if margin:
            space_parts.append(f"融资 {margin['balance_yi']:.1f} 亿（{margin['change_pct']:+.2f}%）")
        if space_parts:
            lines.append("   空间：" + " | ".join(space_parts))
            html += (
                '<p style="font-size:12px;color:#666">'
                + " | ".join(space_parts)
                + "</p>"
            )
        if support is not None:
            lines.append(f"   ⚠️ 风险线：跌破 {support:.2f} 元建议减仓/止损")
            html += (
                f'<p style="font-size:12px;color:#c00">⚠️ 风险线：跌破 {support:.2f} 元建议减仓/止损</p>'
            )

    lines.append("——————————————————")
    lines.append("⚠️ 本报告由规则自动生成，仅供参考，不构成投资建议")
    return {"title": title, "text": "\n".join(lines), "html": html}


# ================= 3. 工具函数 =================

def infer_market(code):
    """根据股票代码推断市场：6/9 开头为沪市，其余为深市。"""
    return "sh" if code.startswith(("6", "9")) else "sz"


def save_json_if_changed(state):
    """仅在状态发生变化时写回 state.json。"""
    old = load_json(STATE_PATH, None)
    if old == state:
        return False
    save_json(STATE_PATH, state)
    return True


def send_test_message():
    """立即发送一条测试推送，完全绕过监控条件，只验证 Bark/PushPlus 链路。"""
    title = "🧪 GitHub Actions 测试"
    text = "这是一条排查推送：Bark 推送链路正常 ✅"
    html = "<h3>GitHub Actions 测试</h3><p>这是一条排查推送：Bark 推送链路正常 ✅</p>"
    return notify(title, text, html)


def write_debug_log(lines):
    """把失败/异常信息追加到本地 debug.log（已 git-ignore，不会提交）。"""
    path = os.path.join(BASE_DIR, "debug.log")
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"\n===== {shanghai_now():%Y-%m-%d %H:%M:%S} =====\n")
        f.write("\n".join(lines) + "\n")


# ================= 4. 主流程 =================

def main():
    allow_off_hours = os.environ.get("ALLOW_OFF_HOURS", "").strip().lower() in ("1", "true", "yes")
    force = "--force" in sys.argv or allow_off_hours
    send_test = (
        "--test" in sys.argv
        or os.environ.get("SEND_TEST_MESSAGE", "").strip().lower() in ("1", "true", "yes")
    )
    if send_test:
        print("运行模式：测试推送（--test，跳过监控逻辑，只验证推送链路）")
    else:
        print(f"运行模式：{'强制(force)' if force else '正常'}")
    if BARK_KEY:
        print("[配置检查] BARK_KEY 已配置")
    else:
        print("[配置检查] BARK_KEY 未配置：GitHub 请到 Settings→Secrets 添加 BARK_KEY；本地请配置 .env")
    if PUSHPLUS_TOKEN:
        print("[配置检查] PUSHPLUS_TOKEN 已配置")
    else:
        print("[配置检查] PUSHPLUS_TOKEN 未配置（可忽略，仅微信推送需要）")

    log_lines = [
        f"运行模式: {'测试推送' if send_test else ('强制' if force else '正常')}",
        f"BARK_KEY: {'已配置' if BARK_KEY else '未配置'}",
        f"PUSHPLUS_TOKEN: {'已配置' if PUSHPLUS_TOKEN else '未配置'}",
    ]
    need_log = False

    if send_test:
        ok = send_test_message()
        if not ok:
            write_debug_log(log_lines + ["测试推送失败"])
        print("ERROR: 测试推送失败，退出码 1（请检查上方日志）" if not ok else "测试推送流程完成")
        sys.exit(0 if ok else 1)

    now = shanghai_now()
    if not force and not is_trading_window(now):
        print(f"非交易时段（{now:%Y-%m-%d %H:%M:%S} 北京时间），跳过本次运行")
        print("提示：本地测试用 python monitor.py --force；GitHub 手动运行时勾选“强制运行”")
        return

    config = load_config()
    if not config.get("stocks"):
        print("[错误] 未配置任何股票：请复制 config.example.json 为 config.json 并编辑，或设置 QUANT_MONITOR_CONFIG_JSON")
        return

    state = load_json(STATE_PATH, {})
    cfg_ind = {**INDICATOR_DEFAULTS, **config.get("indicator", {})}
    triggers = []
    results = []

    # 两市融资余额：数据每日收盘后更新一次，按天缓存避免重复抓取
    margin_market = state.get("_margin_market")
    today = shanghai_now().date().isoformat()
    if not margin_market or margin_market.get("fetched_date") != today:
        mm = fetch_margin_market()
        if mm:
            mm["fetched_date"] = today
            state["_margin_market"] = mm
            margin_market = mm
            print(
                f"[融资融券] 市场融资余额 {mm['balance_yi'] / 10000:.2f} 万亿"
                f"（较上日 {mm['change_pct']:+.2f}%）"
            )
        else:
            print("[融资融券] 市场融资余额获取失败（本次通知将不含市场两融信息）")

    for item in config["stocks"]:
        code = str(item.get("code", "")).strip().zfill(6)
        if code == "000000":
            print("[跳过] 股票 code 为空")
            continue
        name = (item.get("name") or code).strip()
        market = (item.get("market") or infer_market(code)).strip().lower()
        if market not in ("sh", "sz"):
            market = infer_market(code)
        info = {**item, "code": code, "name": name, "market": market}
        try:
            data = fetch_realtime(code, market, name)
            klines = fetch_klines(code, market)
            metrics = {}
            if klines:
                metrics = compute_metrics(
                    klines,
                    periods=tuple(cfg_ind.get("periods", INDICATOR_DEFAULTS["periods"])),
                    rsi_period=cfg_ind.get("rsi_period", 14),
                    atr_multiplier=cfg_ind.get("atr_multiplier", 2.0),
                )
            else:
                log_lines.append(f"[{name}({code})] K线获取失败（指标降级）")
                need_log = True
            if info.get("pressure") is None and metrics.get("pressure_auto") is not None:
                info["pressure"] = metrics["pressure_auto"]
                print(f"[{name}({code})] 量化压力位（ATR动态）：{info['pressure']:.2f} 元")
            if info.get("support") is None and metrics.get("support_auto") is not None:
                info["support"] = metrics["support_auto"]
                print(f"[{name}({code})] 量化支撑位（ATR动态）：{info['support']:.2f} 元")
            margin_stock = fetch_margin_stock(code)
            if margin_stock:
                print(
                    f"[{name}({code})] 融资余额 {margin_stock['balance_yi']:.1f} 亿"
                    f"（较上日 {margin_stock['change_pct']:+.2f}%）"
                )
            suggestion = build_suggestion(info, data, metrics, cfg_ind, margin_stock)
            results.append(
                {
                    "code": code,
                    "name": name,
                    "data": data,
                    "metrics": metrics,
                    "suggestion": suggestion,
                    "margin": margin_stock,
                    "pressure": info.get("pressure"),
                    "support": info.get("support"),
                    "status_label": compute_status_label(info, data),
                }
            )
            evaluate_stock(info, data, state, suggestion, triggers)
        except Exception as e:
            print(f"[{name}({code})] 行情获取失败：{e}")
            log_lines.append(f"[{name}({code})] 行情获取失败: {e}")
            need_log = True
            results.append(
                {"code": code, "name": name, "data": None, "status_label": "获取失败"}
            )

    is_daily = config.get("daily_report", True) and is_report_time(now)
    report = None
    if is_daily:
        if state.get("_daily_report") != today:
            state["_daily_report"] = today
            report = build_portfolio_message(results, margin_market, [], True, cfg_ind)
    elif triggers:
        report = build_portfolio_message(results, margin_market, triggers, False, cfg_ind)

    if save_json_if_changed(state):
        print("✅ 状态已更新并保存到 state.json")

    push_failed = False
    if report:
        print(f"生成 1 条合并通知（共 {len(results)} 只股票），开始推送...")
        if not notify(report["title"], report["text"], report["html"]):
            push_failed = True
    else:
        print("无新事件，无需推送")

    if push_failed:
        log_lines.append("推送失败（Bark/PushPlus）")
        need_log = True
        print("ERROR: 存在推送失败，进程以退出码 1 结束（GitHub Actions 将显示为失败）")
        sys.exit(1)

    if need_log:
        write_debug_log(log_lines)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        import traceback

        write_debug_log(["未捕获异常", traceback.format_exc()])
        sys.exit(1)
