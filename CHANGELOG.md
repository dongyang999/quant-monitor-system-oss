# Changelog

## v0.1.0 - 2026-12-16

First public open-source release.

- A-share realtime quotes with Sina -> Tencent -> Eastmoney fallback.
- Technical indicators: MA5/10/20/60, RSI, MACD, volume ratio, ATR-based
  dynamic support/resistance levels.
- Margin-financing signals for the whole market and individual stocks.
- Rule-based scoring with add / hold / reduce reference suggestions.
- Combined Bark (iOS) and optional PushPlus (WeChat) notifications.
- Event de-duplication with persistent state (local file / Actions cache).
- Privacy-first deployment: watchlist and keys via Secrets, no personal
  config, state, or logs in the repository.
- Offline unit tests and GitHub Actions CI.
