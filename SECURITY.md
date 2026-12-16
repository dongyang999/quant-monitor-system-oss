# Security Policy

## Secrets and personal data

- Bark keys and PushPlus tokens must only be stored in local `.env` files or
  GitHub Actions Secrets. Never commit them to code, tests, issues, or logs.
- Personal watchlists belong in a local `config.json` (git-ignored) or the
  `QUANT_MONITOR_CONFIG_JSON` Actions Secret.
- Runtime files (`state.json`, `debug.log`) are git-ignored and must not be
  committed.

## Reporting a vulnerability

Please open a private security advisory on GitHub, or open an issue that
describes the problem without including any real key, token, or personal data.
If a key was ever exposed, rotate it in the provider app first, then update
your Secrets.
