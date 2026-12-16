# -*- coding: utf-8 -*-
"""融资融券数据（东方财富 datacenter API）。

- fetch_margin_stock: 个股最新两期融资余额
- fetch_margin_market: 沪深两市最新两期融资余额合计（分页求和，结果建议按天缓存）

任一环节失败返回 None，不影响监控主流程。
"""

import requests

UA = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    )
}
BASE = "https://datacenter-web.eastmoney.com/api/data/v1/get"
PAGE_SIZE = 500
MAX_PAGES = 30


def _get(**params):
    try:
        resp = requests.get(
            BASE,
            params=params,
            headers=UA,
            timeout=15,
            proxies={"http": None, "https": None},
        )
        data = resp.json()
        if data.get("success") and data.get("result"):
            return data["result"]
    except Exception as e:
        print(f"[融资融券] 请求异常: {e}")
    return None


def _latest_dates():
    """返回 (最新披露日, 前一披露日)。"""
    res = _get(
        reportName="RPTA_WEB_RZRQ_GGMX",
        columns="DATE",
        pageSize=1,
        sortColumns="DATE",
        sortTypes="-1",
    )
    if not res or not res.get("data"):
        return None, None
    latest = str(res["data"][0]["DATE"])[:10]
    res2 = _get(
        reportName="RPTA_WEB_RZRQ_GGMX",
        columns="DATE",
        pageSize=1,
        sortColumns="DATE",
        sortTypes="-1",
        filter=f"(DATE<'{latest}')",
    )
    if not res2 or not res2.get("data"):
        return latest, None
    prev = str(res2["data"][0]["DATE"])[:10]
    return latest, prev


def _sum_by_date(date):
    """某交易日全市场融资余额合计（元），分页求和。"""
    if not date:
        return None
    total = 0.0
    page = 1
    while page <= MAX_PAGES:
        res = _get(
            reportName="RPTA_WEB_RZRQ_GGMX",
            columns="RZYE",
            pageSize=PAGE_SIZE,
            pageNumber=page,
            sortColumns="DATE",
            sortTypes="-1",
            filter=f"(DATE='{date}')",
        )
        if not res:
            return None
        rows = res.get("data") or []
        if not rows:
            break
        total += sum(float(r.get("RZYE") or 0) for r in rows)
        count = res.get("count")
        if count is not None and page * PAGE_SIZE >= int(count):
            break
        if len(rows) < PAGE_SIZE:
            break
        page += 1
    return total


def fetch_margin_market():
    """沪深两市融资余额汇总 → {date, balance_yi, prev_balance_yi, change_yi, change_pct}。"""
    latest, prev = _latest_dates()
    if not latest or not prev:
        print("[融资融券] 无法获取市场最新/前一披露日")
        return None
    cur = _sum_by_date(latest)
    old = _sum_by_date(prev)
    if not cur or not old or old <= 0:
        print("[融资融券] 市场融资余额求和失败")
        return None
    bal = round(cur / 1e8, 2)
    pbal = round(old / 1e8, 2)
    return {
        "date": latest,
        "balance_yi": bal,
        "prev_balance_yi": pbal,
        "change_yi": round(bal - pbal, 2),
        "change_pct": round((cur - old) / old * 100, 2),
    }


def fetch_margin_stock(code):
    """个股最新两期融资余额 → {date, balance_yi, prev_balance_yi, change_yi, change_pct}。"""
    res = _get(
        reportName="RPTA_WEB_RZRQ_GGMX",
        columns="DATE,RZYE",
        pageSize=2,
        sortColumns="DATE",
        sortTypes="-1",
        filter=f'(SCode="{code}")',
    )
    if not res:
        return None
    rows = res.get("data") or []
    if len(rows) < 2:
        return None
    b0 = float(rows[0].get("RZYE") or 0)
    b1 = float(rows[1].get("RZYE") or 0)
    if b1 <= 0:
        return None
    bal = round(b0 / 1e8, 2)
    pbal = round(b1 / 1e8, 2)
    return {
        "date": str(rows[0].get("DATE"))[:10],
        "balance_yi": bal,
        "prev_balance_yi": pbal,
        "change_yi": round(bal - pbal, 2),
        "change_pct": round((b0 - b1) / b1 * 100, 2),
    }
