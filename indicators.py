# -*- coding: utf-8 -*-
"""技术指标计算：MA / RSI / MACD / 量比。纯函数，便于单元测试。"""


def sma(values, n):
    """简单移动平均（取最近 n 个收盘价的均值），数据不足返回 None。"""
    if n <= 0 or len(values) < n:
        return None
    return sum(values[-n:]) / n


def ema(values, n):
    """指数移动平均（返回序列最后一个值）。"""
    if not values or n <= 0:
        return None
    k = 2 / (n + 1)
    e = values[0]
    for v in values[1:]:
        e = v * k + e * (1 - k)
    return e


def rsi(closes, period=14):
    """相对强弱指标（Wilder 平滑），数据不足返回 None。"""
    if len(closes) < period + 1:
        return None
    gains, losses = 0.0, 0.0
    for i in range(1, period + 1):
        diff = closes[i] - closes[i - 1]
        if diff >= 0:
            gains += diff
        else:
            losses -= diff
    avg_gain, avg_loss = gains / period, losses / period
    for i in range(period + 1, len(closes)):
        diff = closes[i] - closes[i - 1]
        gain = diff if diff > 0 else 0.0
        loss = -diff if diff < 0 else 0.0
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100 - 100 / (1 + rs)


def macd(closes, fast=12, slow=26, signal=9):
    """MACD：返回 (DIF, DEA, MACD柱)。数据不足返回 (None, None, None)。"""
    if len(closes) < slow + signal:
        return None, None, None
    diffs = [ema(closes[: i + 1], fast) - ema(closes[: i + 1], slow) for i in range(len(closes))]
    dea = ema(diffs, signal)
    hist = (diffs[-1] - dea) * 2
    return diffs[-1], dea, hist


def volume_ratio(volumes, lookback=5):
    """量比：最新成交量 / 前 lookback 日均量。"""
    if len(volumes) < lookback + 1:
        return None
    avg = sum(volumes[-(lookback + 1) : -1]) / lookback
    if avg == 0:
        return None
    return volumes[-1] / avg


def atr(klines, period=14):
    """平均真实波幅（Wilder 平滑），衡量近期波动，用于动态压力/支撑位。"""
    if len(klines) < period + 1:
        return None
    trs = []
    for i, k in enumerate(klines):
        if i == 0:
            tr = k["high"] - k["low"]
        else:
            prev_close = klines[i - 1]["close"]
            tr = max(
                k["high"] - k["low"],
                abs(k["high"] - prev_close),
                abs(k["low"] - prev_close),
            )
        trs.append(tr)
    a = sum(trs[:period]) / period
    for t in trs[period:]:
        a = (a * (period - 1) + t) / period
    return a


def compute_metrics(
    klines, periods=(5, 10, 20, 60), rsi_period=14, vol_lookback=5, atr_multiplier=2.0
):
    """从 K 线列表（含 open/close/high/low/volume）计算常用指标字典。"""
    if not klines:
        return {}
    closes = [k["close"] for k in klines]
    volumes = [k["volume"] for k in klines]
    highs = [k["high"] for k in klines]
    lows = [k["low"] for k in klines]
    m = {
        "high20": round(max(highs[-20:]), 2),
        "low20": round(min(lows[-20:]), 2),
        "high60": round(max(highs[-60:]), 2),
        "low60": round(min(lows[-60:]), 2),
    }
    for n in periods:
        v = sma(closes, n)
        m[f"ma{n}"] = round(v, 2) if v is not None else None
    r = rsi(closes, rsi_period)
    m["rsi14"] = round(r, 1) if r is not None else None
    d, dea, hist = macd(closes)
    m["macd_diff"] = round(d, 3) if d is not None else None
    m["macd_dea"] = round(dea, 3) if dea is not None else None
    m["macd_hist"] = round(hist, 3) if hist is not None else None
    vr = volume_ratio(volumes, vol_lookback)
    m["vol_ratio"] = round(vr, 2) if vr is not None else None
    a = atr(klines, 14)
    m["atr14"] = round(a, 2) if a is not None else None
    last_close = closes[-1]
    if a:
        m["pressure_auto"] = round(last_close + atr_multiplier * a, 2)
        m["support_auto"] = round(max(last_close - atr_multiplier * a, 0.0), 2)
    else:
        m["pressure_auto"] = round(max(highs[-60:]), 2)
        m["support_auto"] = round(min(lows[-60:]), 2)
    return m
