# Contributing to Instagram MCP Server

Thank you for your interest in contributing to **ig-mcp**, an open-source
Model Context Protocol (MCP) server for the Instagram Graph API.

By participating, you agree to follow our
[Code of Conduct](CODE_OF_CONDUCT.md).

## Ways to contribute

- Report bugs and propose features via
  [GitHub Issues](https://github.com/jlbadano/ig-mcp/issues)
- Improve documentation (README, guides, examples)
- Fix bugs or add tools/resources that map cleanly to supported Instagram Graph
  API capabilities
- Improve tests, CI, packaging, or developer ergonomics

## Before you start

1. Search [existing issues](https://github.com/jlbadano/ig-mcp/issues) and pull
   requests to avoid duplicates.
2. For larger changes, open an issue first so maintainers can discuss scope.
3. Use the official Instagram / Meta Graph API only within documented,
   authorized use for accounts and apps you control or are permitted to access.
4. Do **not** include access tokens, app secrets, or other credentials in issues,
   pull requests, commits, logs, or examples. Use placeholders such as
   `YOUR_ACCESS_TOKEN`.

## Development setup

### Prerequisites

- Python 3.10+
- Node.js 18+ (optional; needed for the npm/`npx` launcher)
- A Meta Developer app and Instagram professional account if you need live API
  calls (many unit tests can run without credentials)

### Local install

```bash
git clone https://github.com/jlbadano/ig-mcp.git
cd ig-mcp
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pip install -e .
cp env.example .env        # fill in local values; never commit .env
```

### Tests and quality checks

```bash
python -m pytest tests/
python -m pytest tests/ --cov=src/

# Optional local checks (also covered in CI where configured)
isort --check-only .
black --check .
pylint src/
mypy src/
```

Prefer small, focused commits. Keep formatting consistent with the project’s
existing tooling (Black / isort / pylint / mypy as used in CI).

## Pull request process

1. Fork the repository (or create a branch if you have write access).
2. Create a feature branch from `main`:
   `git checkout -b feature/short-description`
3. Make your changes with tests when behavior changes.
4. Ensure the test suite passes locally for the areas you touch.
5. Open a pull request against `main` and fill out the PR template.
6. Keep the PR focused: one concern per PR when practical.
7. Respond to review feedback promptly.

### What maintainers look for

- Clear problem statement and approach
- Compatibility with both auth modes where applicable (`facebook_login` and
  `instagram_login`)
- Safe defaults for HTTP transport and credential handling
- Documentation updates for user-facing behavior
- No secrets in the diff

## Scope guidance

Good fits:

- Graph API tools/resources already supported by Meta for Business/Creator
  accounts
- Bug fixes, validation, clearer errors, and docs
- Packaging, CI, and developer experience improvements

Usually out of scope without prior discussion:

- Scraping or unofficial Instagram endpoints
- Features that require elevated access you cannot document how to obtain
  legitimately
- Breaking public tool/resource contracts without a migration note

## Security issues

Do not open a public issue for vulnerabilities. See
[SECURITY.md](SECURITY.md).

## License

Contributions are accepted under the project’s [MIT License](LICENSE). By
submitting a contribution, you agree that it may be distributed under that
license.
