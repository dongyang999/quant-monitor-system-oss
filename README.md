# Quant Monitor System

[![CI](https://github.com/dongyang999/quant-monitor-system-oss/actions/workflows/ci.yml/badge.svg)](https://github.com/dongyang999/quant-monitor-system-oss/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue.svg)](https://www.python.org/)

**Open-source A-share quantitative monitoring system** with technical indicators,
margin-financing signals, scheduled checks, and Bark/PushPlus alerts — running
entirely on GitHub Actions, with no server to maintain.

It watches a personal watchlist during A-share trading hours, detects
support/resistance breakouts and large intraday moves, scores each stock with a
transparent rule engine, and sends one combined notification instead of a stream
of noisy alerts. Watchlists and notification keys stay in GitHub Secrets, never
in the repository.

> 中文简介：面向 A 股自选股的开源量化监控系统，定时抓取实时行情，计算
> MA/RSI/MACD/量比/ATR 动态支撑压力位，结合两市及个股融资余额信号综合评分，
> 通过 Bark（iOS）与 PushPlus（微信）合并推送提醒。整套系统托管在
> GitHub Actions 上，无需自备服务器；自选股与密钥只存 Secrets，不进仓库。

## Features

- **Multi-source quotes with automatic fallback**: Sina Finance → Tencent
  Finance → Eastmoney, so a single endpoint outage does not stop monitoring.
- **Technical indicators**: MA5/10/20/60, RSI(14), MACD, volume ratio, and
  ATR(14)-based dynamic support/resistance levels that update every run.
- **Margin-financing signals**: whole-market margin balance (market leverage
  sentiment) plus per-stock margin-balance changes, both fed into scoring.
- **Transparent rule-based scoring**: every point is explained in the
  notification (trend, RSI zone, MACD, volume, breakout, margin flow),
  producing add / hold / reduce reference suggestions.
- **Event de-duplication**: state persists across runs (local file or Actions
  cache); the same breakout or threshold event is pushed only once.
- **Combined notifications**: watchlist status + market margin sentiment in a
  single Bark (iOS, time-sensitive) and optional PushPlus (WeChat) message.
- **Daily close report**: one quantitative summary after 15:00 Beijing time.
- **Privacy-first by design**: personal watchlist, state, and logs are
  git-ignored; keys live only in `.env` or Actions Secrets.
- **Offline tests + CI**: parsing, indicators, scoring, and de-duplication are
  covered by unit tests that never touch the network.

## How it works

```text
GitHub Actions (every 5 min, Mon-Fri Beijing daytime)
        │
        ▼
monitor.py ──► quotes (Sina → Tencent → Eastmoney)
        │      K-lines ──► indicators.py (MA / RSI / MACD / ATR / volume)
        │      margin.py ──► Eastmoney datacenter (market + per-stock margin)
        ▼
rule scoring + event de-duplication (state.json / Actions cache)
        │
        ▼
notify.py ──► Bark (iOS) + PushPlus (WeChat, optional)
```

| File | Responsibility |
| --- | --- |
| `monitor.py` | Main flow: quote fetching, rules, report building |
| `indicators.py` | MA / RSI / MACD / ATR / volume-ratio calculations |
| `margin.py` | Margin-financing data (Eastmoney datacenter API) |
| `notify.py` | Bark / PushPlus notification delivery |
| `common.py` | Timezone, trading-window, config and state helpers |
| `config.example.json` | Example watchlist and indicator parameters |
| `tests/test_monitor.py` | Offline unit tests (no network, no push) |

## Quick start (local)

```bash
git clone https://github.com/dongyang999/quant-monitor-system-oss.git
cd quant-monitor-system-oss
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp config.example.json config.json   # edit with your own watchlist
cp .env.example .env                 # fill in BARK_KEY

python monitor.py --test   # verify the notification channel
python monitor.py --force  # run once immediately, ignoring trading hours
```

`config.json`, `.env`, `state.json`, and `debug.log` are git-ignored, so your
watchlist and keys cannot be committed by accident.

## Deploy on GitHub Actions

1. Fork this repository (a private fork is recommended if you prefer to keep
   deployment details out of sight; the code itself contains no personal data).
2. Add Actions Secrets under **Settings → Secrets and variables → Actions**:
   - `BARK_KEY` — your Bark key (required). In the Bark iOS app you will see an
     address like `https://api.day.app/YOUR_BARK_KEY`; store only the key part.
   - `QUANT_MONITOR_CONFIG_JSON` — your watchlist as one JSON document, using
     the same schema as `config.example.json` (required for scheduled runs).
   - `PUSHPLUS_TOKEN` — optional, for WeChat notifications via PushPlus.
3. Open **Actions → Quant Monitor → Run workflow** and enable
   *Send a test notification only* to verify delivery.
4. Scheduled runs then execute every 5 minutes on weekday Beijing daytime;
   the program re-checks the trading window and skips off-hours runs.
   If the secrets above are not configured, scheduled runs skip gracefully
   with a notice instead of failing.

State is persisted through the Actions cache, so nothing is committed back to
the repository and your watchlist never appears in git history.

## Configuration

Each entry in `stocks`:

| Field | Required | Description |
| --- | --- | --- |
| `code` | yes | Stock code, e.g. `000001` |
| `name` | no | Display name |
| `market` | no | `sz` / `sh`; inferred from the code prefix when omitted |
| `pressure` | no | Resistance level; `null` = ATR-dynamic level |
| `support` | no | Support level; `null` = ATR-dynamic level |
| `alert_change_pct` | no | Intraday move threshold in percent, e.g. `3` |

Global options: `daily_report` (close report on/off) and `indicator`
(MA periods, RSI thresholds, volume-surge ratio, ATR multiplier, and
margin-signal thresholds). See `config.example.json` for defaults.

## Scoring rules (summary)

| Signal | Points |
| --- | --- |
| Price above / below MA20 | +2 / −2 |
| Moving averages in bullish / bearish alignment | +1 / −1 |
| RSI oversold / overbought | +1 / −1 |
| MACD bullish / bearish | +1 / −1 |
| Volume surge with up / down move | +0.5 / −0.5 |
| Intraday move ≥ +5% / ≤ −5% | +0.5 / −0.5 |
| Resistance breakout / support breakdown | +1 / −1 |
| Stock margin balance change ≥ +0.5% / ≤ −0.5% | +0.5 / −0.5 |

Score ≥ 3 → consider adding; 1–3 → hold (positive); −1–1 → hold/watch;
−3–−1 → hold (weak); ≤ −3 → consider reducing. A support breakdown always
raises a risk warning. Market margin sentiment is reported alongside.

> **Disclaimer**: suggestions are produced by fixed rules for monitoring
> reference only and do not constitute investment advice.

## Data sources

- Realtime quotes and K-lines: Sina Finance, Tencent Finance, Eastmoney
  (public endpoints, tried in that order).
- Margin-financing balances: Eastmoney datacenter API (T-1 disclosure;
  market total aggregated daily and cached).

Endpoints are unofficial public interfaces and may change; the fallback chain
and offline parser tests are maintained to absorb such changes.

## Tests

```bash
python -m unittest discover -s tests -v
```

All tests run offline with mocked responses — no network, no notifications.

## Security & privacy

- Keys and tokens: `.env` locally, Actions Secrets in deployment. Never in code.
- Watchlist: local `config.json` (git-ignored) or `QUANT_MONITOR_CONFIG_JSON` secret.
- Logs never print key material; see [SECURITY.md](SECURITY.md).

## Roadmap

- Additional alert channels and per-stock quiet hours.
- More indicator families (Bollinger Bands, KDJ) behind the same scoring interface.
- Pluggable data-source adapters with health metrics.
- Optional web dashboard for watchlist status.

## Maintainer

Maintained by [@dongyang999](https://github.com/dongyang999) — feature
development, data-source adaptation, alert channels, tests, and releases.
Contributions are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md).

## 中文说明

- **定位**：A 股自选股量化监控 + 合并推送，GitHub Actions 定时运行，无需服务器。
- **本地运行**：复制 `config.example.json` 为 `config.json` 并改成自己的自选股；
  复制 `.env.example` 为 `.env` 并填入 Bark Key；`python monitor.py --test`
  验证推送，`python monitor.py --force` 立即运行一次。
- **云端部署**：Fork 后在 Actions Secrets 配置 `BARK_KEY` 与
  `QUANT_MONITOR_CONFIG_JSON`（自选股 JSON），可选 `PUSHPLUS_TOKEN`；
  状态通过 Actions 缓存跨运行保存，不再提交回仓库。
- **隐私**：自选股、状态、日志均被 `.gitignore` 忽略；密钥只存 Secrets，
  日志不打印密钥内容。
- **免责声明**：所有建议由固定规则自动计算，仅作盯盘参考，不构成投资建议。

## License

[MIT](LICENSE)
