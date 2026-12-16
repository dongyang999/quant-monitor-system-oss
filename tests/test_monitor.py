# -*- coding: utf-8 -*-
"""离线冒烟测试：模拟行情数据，验证解析与事件去重逻辑（无需网络）。"""

import datetime as dt
import unittest
from unittest import mock

import monitor
import indicators
from notify import _mask, normalize_bark_key
from common import load_config
import os
from indicators import atr, compute_metrics, rsi, sma, volume_ratio
from margin import fetch_margin_market, fetch_margin_stock


class FakeResp:
    def __init__(self, text=None, payload=None):
        self._text = text
        self._payload = payload
        self.encoding = None

    @property
    def text(self):
        return self._text

    def json(self):
        return self._payload


class TestIndicators(unittest.TestCase):
    def test_sma(self):
        self.assertAlmostEqual(sma([1, 2, 3, 4], 3), 3.0)
        self.assertIsNone(sma([1, 2], 3))

    def test_rsi_wilder(self):
        closes = [
            44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42,
            45.84, 46.08, 45.89, 46.03, 45.61, 46.28, 46.28,
        ]
        self.assertAlmostEqual(rsi(closes, 14), 70.46, delta=0.6)

    def test_volume_ratio(self):
        self.assertAlmostEqual(volume_ratio([100, 100, 100, 100, 100, 200]), 2.0)

    def test_atr(self):
        klines = [
            {"open": 10.0, "close": 10.0, "high": 10.3, "low": 9.8, "volume": 100}
            for i in range(30)
        ]
        self.assertAlmostEqual(atr(klines, 14), 0.5, delta=0.01)

    def test_compute_metrics(self):
        klines = [
            {"open": 10.0, "close": 10 + i * 0.1, "high": 10.3, "low": 9.8, "volume": 100}
            for i in range(60)
        ]
        m = compute_metrics(klines)
        self.assertIsNotNone(m["ma20"])
        self.assertIsNotNone(m["ma60"])
        self.assertIsNotNone(m["rsi14"])
        self.assertIsNotNone(m["macd_diff"])
        self.assertIsNotNone(m["vol_ratio"])
        self.assertIsNotNone(m["atr14"])
        self.assertIsNotNone(m["pressure_auto"])
        self.assertIsNotNone(m["support_auto"])


class TestSuggestion(unittest.TestCase):
    def _info(self):
        return {
            "code": "000001", "name": "示例股份", "market": "sz",
            "pressure": 84.7, "support": 59.06,
        }

    def _data(self, current=70.0, change_pct=1.0):
        return {
            "current": current, "change_pct": change_pct, "change_amount": 0.7,
            "open": 69.0, "prev_close": 69.3, "high": 71.0, "low": 68.5, "amount_yi": 5.0,
        }

    def test_bullish(self):
        metrics = {
            "ma5": 71.5, "ma10": 70.5, "ma20": 69.0, "rsi14": 55.0,
            "macd_diff": 0.5, "macd_dea": 0.2, "vol_ratio": 1.2,
        }
        s = monitor.build_suggestion(
            self._info(), self._data(70.5), metrics, monitor.INDICATOR_DEFAULTS
        )
        self.assertIn("加仓", s["action"])
        self.assertGreaterEqual(s["score"], 3)

    def test_bearish(self):
        metrics = {
            "ma5": 66.0, "ma10": 67.0, "ma20": 68.0, "rsi14": 45.0,
            "macd_diff": -0.3, "macd_dea": 0.0, "vol_ratio": 1.0,
        }
        s = monitor.build_suggestion(
            self._info(), self._data(66.5, -2.0), metrics, monitor.INDICATOR_DEFAULTS
        )
        self.assertIn("减仓", s["action"])
        self.assertLessEqual(s["score"], -3)

    def test_below_support_override(self):
        s = monitor.build_suggestion(self._info(), self._data(58.0), {}, monitor.INDICATOR_DEFAULTS)
        self.assertIn("风险", s["action"])

    def test_margin_in_suggestion(self):
        metrics = {
            "ma5": 71.5, "ma10": 70.5, "ma20": 69.0, "rsi14": 55.0,
            "macd_diff": 0.5, "macd_dea": 0.2, "vol_ratio": 1.2,
        }
        margin = {"change_pct": 2.0}
        s = monitor.build_suggestion(
            self._info(), self._data(70.5), metrics, monitor.INDICATOR_DEFAULTS, margin
        )
        self.assertIn("融资余额", "".join(s["reasons"]))
        self.assertGreaterEqual(s["score"], 4)


TENCENT_KLINE_RAW = {
    "code": 0,
    "data": {
        "sh600000": {
            "qfqday": [
                ["2026-08-01", "10.0", "10.2", "10.3", "9.9", "1000.0"],
                ["2026-08-02", "10.2", "10.5", "10.6", "10.1", "1500.0"],
            ]
        }
    },
}

EASTMONEY_KLINE_RAW = {
    "data": {
        "code": "600000",
        "name": "示例股份",
        "klines": [
            "2026-08-01,10.0,10.2,10.3,9.9,1000,1000000.0,1.0",
            "2026-08-02,10.2,10.5,10.6,10.1,1500,1500000.0,1.2",
        ],
    }
}


class TestKline(unittest.TestCase):
    @mock.patch("monitor.requests.get", return_value=FakeResp(payload=TENCENT_KLINE_RAW))
    def test_tencent_kline(self, _mock_get):
        kl = monitor.fetch_kline_tencent("600000", "sh")
        self.assertEqual(len(kl), 2)
        self.assertEqual(kl[-1]["close"], 10.5)
        self.assertEqual(kl[-1]["volume"], 1500.0)

    @mock.patch("monitor.requests.get", return_value=FakeResp(payload=EASTMONEY_KLINE_RAW))
    def test_eastmoney_kline(self, _mock_get):
        kl = monitor.fetch_kline_eastmoney("600000", "sh")
        self.assertEqual(kl[-1]["close"], 10.5)


class TestBarkKey(unittest.TestCase):
    def test_mask(self):
        self.assertEqual(_mask("EXAMPLE_BARK_KEY_12345"), "EXAMP***")
        self.assertEqual(_mask("abc"), "a***")
        self.assertEqual(_mask(""), "(空)")

    def test_normalize_bark_key(self):
        self.assertEqual(normalize_bark_key("EXAMPLE_BARK_KEY_12345"), "EXAMPLE_BARK_KEY_12345")
        self.assertEqual(
            normalize_bark_key("https://api.day.app/EXAMPLE_BARK_KEY_12345/"),
            "EXAMPLE_BARK_KEY_12345",
        )
        self.assertEqual(
            normalize_bark_key("http://api.day.app/EXAMPLE_BARK_KEY_12345"),
            "EXAMPLE_BARK_KEY_12345",
        )
        self.assertEqual(
            normalize_bark_key("  EXAMPLE_BARK_KEY_12345  "),
            "EXAMPLE_BARK_KEY_12345",
        )


SINA_RAW = (
    'var hq_str_sz000001="示例股份,73.00,72.50,73.20,73.88,72.01,73.19,73.20,'
    "12345600,903456789.00,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,"
    '2026-08-05,15:00:00,00";'
)


def tencent_raw():
    f = ["1", "示例股份", "000001", "73.20", "72.50", "73.00", "123456", "73123", "50233"]
    buy = [("73.19", "73"), ("72.50", "7"), ("73.20", "15"), ("73.21", "8"), ("73.22", "6")]
    sell = [("73.23", "9"), ("73.24", "10"), ("73.25", "11"), ("73.26", "12"), ("73.27", "13")]
    for price, qty in buy + sell:
        f += [price, qty]
    f += [
        "73.19",                 # 29 最近逐笔成交
        "20260805150000",        # 30 时间
        "0.70",                  # 31 涨跌
        "0.97",                  # 32 涨跌%
        "73.88",                 # 33 最高
        "72.01",                 # 34 最低
        "73.20/123456/903456789",  # 35 价格/成交量/成交额
        "123456",                # 36 成交量（手）
        "90345.68",              # 37 成交额（万）
        "1.22", "45.6", "",
        "73.88", "72.01", "2.58", "1234567890", "2345678901", "2.35", "79.75", "65.25",
    ]
    return 'v_sz000001="' + "~".join(f) + '";'


EASTMONEY_PAYLOAD = {
    "data": {
        "f43": 7320, "f44": 7388, "f45": 7201, "f46": 7300,
        "f47": 123456, "f48": 903456789, "f57": "000001", "f58": "示例股份",
        "f59": 2, "f60": 7250,
    }
}


def fake_get(url, **kwargs):
    if "hq.sinajs.cn" in url:
        return FakeResp(text=SINA_RAW)
    if "qt.gtimg.cn" in url:
        return FakeResp(text=tencent_raw())
    if "push2.eastmoney.com" in url:
        return FakeResp(payload=EASTMONEY_PAYLOAD)
    raise AssertionError(f"未知 URL: {url}")


class TestFetchers(unittest.TestCase):
    @mock.patch("monitor.requests.get", side_effect=fake_get)
    def test_sina(self, _mock_get):
        data = monitor.fetch_sina("000001", "sz")
        self.assertAlmostEqual(data["current"], 73.20)
        self.assertAlmostEqual(data["change_pct"], 0.97, places=2)
        self.assertAlmostEqual(data["amount_yi"], 9.03, places=2)

    @mock.patch("monitor.requests.get", side_effect=fake_get)
    def test_tencent(self, _mock_get):
        data = monitor.fetch_tencent("000001", "sz")
        self.assertAlmostEqual(data["current"], 73.20)
        self.assertAlmostEqual(data["high"], 73.88)
        self.assertAlmostEqual(data["low"], 72.01)
        self.assertAlmostEqual(data["amount_yi"], 9.03, places=2)
        self.assertAlmostEqual(data["change_pct"], 0.97, places=2)

    @mock.patch("monitor.requests.get", side_effect=fake_get)
    def test_eastmoney(self, _mock_get):
        data = monitor.fetch_eastmoney("000001", "sz")
        self.assertAlmostEqual(data["current"], 73.20)
        self.assertAlmostEqual(data["prev_close"], 72.50)
        self.assertAlmostEqual(data["amount_yi"], 9.03, places=2)

    @mock.patch("monitor.requests.get", side_effect=fake_get)
    def test_fetch_realtime_fallback_order(self, _mock_get):
        data = monitor.fetch_realtime("000001", "sz", "示例股份")
        self.assertEqual(data["source"], "新浪")


class TestEvaluate(unittest.TestCase):
    def _info(self, **kwargs):
        base = {"code": "000001", "name": "示例股份", "market": "sz",
                "pressure": 84.70, "support": 59.06}
        base.update(kwargs)
        return base

    def _data(self, current=85.0, change_pct=1.0):
        return {
            "name": "示例股份", "current": current, "prev_close": 84.0,
            "open": 84.5, "high": 86.0, "low": 83.5,
            "volume_hands": 1000, "amount_yi": 5.0,
            "change_amount": current - 84.0, "change_pct": change_pct,
            "source": "测试",
        }

    def test_status_change_fires_once(self):
        info = self._info()
        state = {}
        first = monitor.evaluate_stock(info, self._data(), state)
        self.assertEqual(len(first), 1)  # 初始化监测
        second = monitor.evaluate_stock(info, self._data(), state)
        self.assertEqual(second, [])     # 状态未变，不重复推送
        self.assertEqual(state["000001"]["status"], "above_pressure")

    def test_zone_transition_fires_event(self):
        info = self._info()
        state = {"000001": {"status": "above_pressure"}}
        events = monitor.evaluate_stock(info, self._data(current=70.0), state)
        self.assertEqual(len(events), 1)
        self.assertIn("位于攻防区间内", events[0]["title"])

    def test_change_pct_threshold_and_reset(self):
        info = self._info(alert_change_pct=5.0)
        state = {}
        events = monitor.evaluate_stock(info, self._data(change_pct=5.5), state)
        self.assertEqual(len(events), 2)  # 初始化 + 涨幅提醒
        events2 = monitor.evaluate_stock(info, self._data(change_pct=3.0), state)
        self.assertEqual(events2, [])     # 回落，重置标记但不推送
        self.assertIsNone(state["000001"]["pct_alert_dir"])
        events3 = monitor.evaluate_stock(info, self._data(change_pct=-5.5), state)
        self.assertEqual(len(events3), 1)  # 再次触发（跌幅方向）
        self.assertEqual(state["000001"]["pct_alert_dir"], "down")


class EXAMPLE_BARK_KEY_12345(unittest.TestCase):
    def test_consolidated_message(self):
        results = [
            {
                "code": "000001",
                "name": "示例股份",
                "data": {
                    "current": 58.0, "change_pct": 4.32, "change_amount": 2.4,
                    "open": 55.0, "prev_close": 55.6, "high": 58.8, "low": 54.9,
                    "amount_yi": 9.0,
                },
                "metrics": {"ma20": 67.83, "rsi14": 43.0},
                "suggestion": {"action": "可加仓", "score": 3.5, "reasons": ["价格在MA20上方"]},
                "margin": {"balance_yi": 41.8, "change_pct": -1.75},
                "pressure": 71.15,
                "support": 44.85,
                "status_label": "位于攻防区间内",
            }
        ]
        mm = {"balance_yi": 18000.0, "change_yi": 85.0, "change_pct": 0.47}
        msg = monitor.build_portfolio_message(
            results, mm, ["示例股份 突破压力位"], False, monitor.INDICATOR_DEFAULTS
        )
        self.assertIn("组合概览", msg["text"])
        self.assertIn("两市融资余额", msg["text"])
        self.assertIn("1.80 万亿", msg["text"])
        self.assertIn("示例股份", msg["text"])
        self.assertIn("可加仓", msg["text"])
        self.assertIn("触发提醒", msg["text"])
        self.assertIn("风险线", msg["text"])

    def test_helpers(self):
        self.assertEqual(monitor._trend_label({"ma5": 2, "ma10": 1.5, "ma20": 1}), "多头排列")
        self.assertEqual(monitor._trend_label({"ma5": 1, "ma10": 1.5, "ma20": 2}), "空头排列")
        self.assertEqual(monitor._rsi_label(25, monitor.INDICATOR_DEFAULTS), "超卖")
        self.assertEqual(monitor._rsi_label(75, monitor.INDICATOR_DEFAULTS), "超买")
        self.assertEqual(monitor._rsi_label(50, monitor.INDICATOR_DEFAULTS), "中性")
        self.assertEqual(monitor._volume_label(2.0), "放量")
        self.assertEqual(monitor._volume_label(0.5), "缩量")
        self.assertEqual(monitor._action_bucket("可加仓"), "偏多")
        self.assertEqual(monitor._action_bucket("建议减仓"), "偏弱")
        self.assertEqual(monitor._action_bucket("持有/观望"), "中性")


class TestMargin(unittest.TestCase):
    def test_margin_stock_parse(self):
        payload = {
            "success": True,
            "result": {
                "data": [
                    {"DATE": "2026-08-05 00:00:00", "RZYE": 4178953947},
                    {"DATE": "2026-08-04 00:00:00", "RZYE": 4253513519},
                ]
            },
        }
        with mock.patch("margin.requests.get", return_value=FakeResp(payload=payload)):
            m = fetch_margin_stock("000001")
        self.assertIsNotNone(m)
        self.assertAlmostEqual(m["balance_yi"], 41.79, places=2)
        self.assertAlmostEqual(m["change_pct"], -1.75, places=2)

    def test_margin_market(self):
        def fake_get(**params):
            f = params.get("filter") or ""
            if "DATE<" in f:
                return {"data": [{"DATE": "2026-08-04 00:00:00"}]}
            if "RZYE" in params.get("columns", ""):
                return {"data": [{"RZYE": 1.0e12}], "count": 1}
            return {"data": [{"DATE": "2026-08-05 00:00:00"}]}

        with mock.patch("margin._get", side_effect=fake_get):
            m = fetch_margin_market()
        self.assertIsNotNone(m)
        self.assertEqual(m["change_pct"], 0.0)
        self.assertEqual(m["balance_yi"], 10000.0)


class TestTimeWindow(unittest.TestCase):
    def _mon(self, h, m):
        return dt.datetime(2026, 8, 3, h, m, tzinfo=monitor.shanghai_now().tzinfo)  # 周一

    def test_windows(self):
        from common import is_report_time, is_trading_window

        self.assertTrue(is_trading_window(self._mon(10, 0)))
        self.assertFalse(is_trading_window(self._mon(12, 0)))
        self.assertTrue(is_trading_window(self._mon(15, 30)))
        self.assertTrue(is_report_time(self._mon(15, 5)))
        self.assertFalse(is_report_time(self._mon(14, 59)))
        self.assertFalse(is_trading_window(dt.datetime(2026, 8, 8, 10, 0)))  # 周六


if __name__ == "__main__":
    unittest.main()


class TestLoadConfig(unittest.TestCase):
    def test_env_config(self):
        with mock.patch.dict(os.environ, {"QUANT_MONITOR_CONFIG_JSON": '{"stocks": [{"code": "000001"}]}'}):
            cfg = load_config()
        self.assertEqual(cfg["stocks"][0]["code"], "000001")

    def test_env_config_invalid(self):
        with mock.patch.dict(os.environ, {"QUANT_MONITOR_CONFIG_JSON": "not-json"}):
            cfg = load_config()
        self.assertIsInstance(cfg, dict)
