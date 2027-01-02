# Security Policy

## Supported Versions

Security fixes are applied only to the latest state of the repository on the default branch.

| Version         | Supported          |
| -------         | ---------          |
| `main` (latest) | :white_check_mark: |
| Older commits   | :x:                |

This project targets Python **3.15**; please make sure you are running a currently supported Python version with up-to-date dependencies.

## Reporting a Vulnerability

Please **do not** report security vulnerabilities through public GitHub issues, discussions, or pull requests.

Instead, submit a private report using GitHub's Security Advisories:

- **Private report link:** https://github.com/PNMnasa/ForFuture/security/advisories/new

To help diagnose and fix the issue quickly, include:

- A clear description of the vulnerability and its potential impact.
- The affected file(s), integration, or component (e.g., within `dova/client/`, `dova/manager/`, or other `dova/` packages).
- Please do not attach real `.env`, `.keysound/`, or `models/` contents.
- Steps to reproduce or a minimal proof of concept.
- Your environment details (operating system and Python version).

Please remove any real API keys, tokens, or personal credentials from logs and screenshots before submitting.

## What to Expect

- **Acknowledgment:** You can generally expect an initial response within **7 days**.
- **Investigation & Updates:** Once confirmed, I will share updates through the private advisory thread while working on a fix.
- **Resolution:** After a fix is merged, the advisory may be published to credit the report (if you prefer) or closed with an explanation if declined or out of scope.
- **Scope:** Out-of-scope reports typically include issues requiring local modification of your own environment, feature requests, or bugs in upstream libraries unrelated to how this project uses them.
