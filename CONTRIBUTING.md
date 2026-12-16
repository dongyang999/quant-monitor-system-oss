# Contributing

Thanks for your interest in improving Quant Monitor System.

## Development setup

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m unittest discover -s tests -v
```

## Guidelines

- Keep the project dependency-light (standard library + `requests`).
- Never commit personal watchlists, API keys, tokens, runtime state, or logs.
  Use `config.example.json`, `.env.example`, and GitHub Secrets instead.
- Add or update offline tests for parsing, indicator, and alert-rule changes.
  Tests must not call live market-data or notification services.
- Describe data-source changes clearly: endpoint, fields used, and fallback order.

## Pull requests

1. Fork the repository and create a feature branch.
2. Make the smallest change that solves the problem.
3. Run the full test suite.
4. Open a pull request explaining the motivation and test results.
