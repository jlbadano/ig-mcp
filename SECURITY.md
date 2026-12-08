# Security Policy

## Supported versions

Security fixes are prioritized for the latest release on the default branch
(`main`). Older tagged releases may receive fixes at maintainer discretion.

| Version | Supported |
| ------- | --------- |
| Latest release / `main` | Yes |
| Older releases | Best effort |

## Reporting a vulnerability

Please **do not** report security vulnerabilities through public GitHub issues,
discussions, or pull requests.

Prefer one of these private channels:

1. **GitHub Security Advisories** (preferred): use
   [Report a vulnerability](https://github.com/jlbadano/ig-mcp/security/advisories/new)
   on this repository.
2. If private reporting is unavailable, contact the repository owner via their
   GitHub profile contact options and mark the message as a security report.

Include as much of the following as you can:

- Description of the issue and its impact
- Steps to reproduce or a proof of concept
- Affected versions / commit SHA
- Any suggested remediation

### What to expect

- We will acknowledge receipt when we can and keep you informed of progress.
- We may ask for clarification or additional details.
- Once a fix is available, we may coordinate a disclosure timeline with you.

## Safe disclosure guidelines for this project

This server handles Instagram Graph API credentials and may bind an optional
HTTP transport. When reporting issues, please:

- Redact access tokens, app secrets, page tokens, and personal data
- Avoid publishing working exploits against third-party accounts or apps
- Focus on the MCP server, its packaging, and local/deployment configuration

## Security practices for users

- Store tokens in environment variables or a secret manager; never commit them
- Prefer long-lived tokens only where necessary, and rotate compromised tokens
- Keep `MCP_HTTP_ALLOW_REMOTE` disabled unless you set `MCP_HTTP_AUTH_TOKEN`
  and terminate TLS at a reverse proxy you control
- Prefer `MCP_TRANSPORT=stdio` for local agents; if using Streamable HTTP,
  set `MCP_HTTP_AUTH_TOKEN` and send `Authorization: Bearer …`
- Never commit access tokens or app secrets; rotate if they appear in logs/chat
- Run the latest release when possible and review
  [AUTHENTICATION_GUIDE.md](AUTHENTICATION_GUIDE.md) for auth setup

Thank you for helping keep ig-mcp and its users safe.
