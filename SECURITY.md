# Security Policy

`vault-kit` is a public, zero-dependency toolkit designed to keep personal and organizational secrets **out** of note vaults and repositories.

## Reporting a Vulnerability or Leak

If you find a security issue in `vault_sensitive.py`, `leak_scan.py`, `vault_write_guard.py`, or any other tool — or spot sensitive data accidentally committed — please open a private security advisory on GitHub rather than a public issue.

## Repository Rules

- Never commit real vault notes, credentials, tokens, personal data, or employer/project identifiers.
- Always enable the repository pre-commit leak scan (`git config core.hooksPath .githooks`) before committing.
- Never bypass hooks with `--no-verify`.
