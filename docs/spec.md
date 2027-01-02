# AI-Powered VTuber Coder Specification

## Purpose
This document defines the plain-language rules for the AI-powered VTuber coder and its account manager. It contains no code blocks, no snippets, and no implementation code.

## General Engineering Rules
- Keep code simple, readable, and focused on the current task.
- Avoid using untyped catch-all types except at unavoidable third-party library boundaries.
- Reuse existing project conventions, paths, and standard library tools before adding new dependencies.
- Never hardcode secrets, tokens, or account credentials in source files.
- Keep all UI updates on the main window thread through the studio event queue.
- Ensure every new application module under the `dova` package is registered in the soft-reload order list.
- Confine every user-interface toolkit import to the interface layers of the two endpoints and their entry modules; core logic stays toolkit-free behind small interfaces so the UI can be replaced.
- Document any reasonable assumptions clearly when external credentials or local models are unavailable.

## Application Endpoints
- The product ships as two endpoints from one package: the Studio client, which runs the coding ASMR studio, and Dova-Manager, which manages accounts and API keys. Each endpoint has its own entry module and console script.
- Dova-Manager is both a standalone tool and a library: the studio's live bridges consume its account manager and token resolver.

## AI Rules
- GitHub CLI simulation must stay completely local and stateful. Support creating repositories, creating issues, listing issues, viewing issue details, closing issues, and showing help text. Persist state in memory and in a local gitignored JSON file. Never run the real GitHub CLI binary or call the real GitHub API from the AI workflow.
- Browser lookup must always run first as the primary source for creating content, while Context7 documentation serves only as supplemental knowledge afterward.
- Browser lookup must support visible, headed Mozilla Firefox windows for read-only searches across Stack Overflow, Python documentation, and GitHub. Never submit forms, log in, or mutate external pages.
- Display browser lookup activity, search address, results, and loaded reference text directly inside the studio GUI.
- Text-to-speech, speech-to-text, and vision must run strictly locally on the user machine. Do not call external cloud APIs and do not fall back to cloud services automatically. Speech-to-text transcribes explicit local audio files only and does not listen to or capture microphone input.
- If a required local speech or vision model or dependency is missing or fails, fail loudly with a clear local error message explaining what is missing.

## Manager Rules
- Dova-Manager ships with the product. It provides an OBS-style Connect Account sign-in flow for YouTube, Twitch, X, Kick, and GitHub as a standalone window, while keeping manual API key and stream key entry from environment variables. Manual environment credentials take precedence; stored OAuth sessions fill in when manual keys are absent.
- The user signs in once directly through each platform's own login popup or browser window and grants permission. The AI must never perform logins, type credentials, or access user passwords.
- Load OAuth application identifiers and secrets from environment variables or a gitignored local configuration file.
- Prefer official device authorization flows or official CLI sign-in where supported.
- Store resulting auth tokens and sessions locally using the operating system keyring when available, or a gitignored local session file with restricted permissions. Refresh expiring tokens automatically when a refresh token exists, and never log raw tokens.
- Keep the Manager's real GitHub connection strictly isolated from the AI's simulated GitHub CLI.

## Documentation and Specification Rules
- Keep this specification strictly in plain language with concise text-only rules and examples.
- Do not add code fences, command snippets, or implementation examples to this file.
- Verify that all automated checks, type checks, syntax checks, and unit tests pass after every change.
