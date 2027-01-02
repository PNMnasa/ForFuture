# Lint testing

Linting is static analysis: it catches import-order problems, unused names, typing
mistakes and suspicious patterns **without launching the app or its models**.
The project uses [Ruff](https://docs.astral.sh/ruff/). Lint rule selection, ignores
and per-file exceptions live in `[tool.ruff.lint]` in `pyproject.toml` - pin the tool
version to keep results reproducible across machines and CI (see
`[dependency-groups]` in `pyproject.toml`).

## 1. Install the linter (once)

Ruff is a dev-only tool, so it is in the PEP 735 `dev` dependency group rather than
`[project].dependencies`:

```bash
python -m pip install --group dev
ruff --version   # should report 0.17.8
```

## 2. Run the check

Always run from the repository root so the paths in the output match the repository
layout:

```bash
ruff check .                  # every Python file (app + tests)
ruff check dova/ typings/     # only the application
```

A clean run prints `All checks passed!` and exits **0**. Findings exit non-zero,
which is what makes the command usable as a CI gate or a pre-commit hook.

Useful variants:

```bash
ruff check . --statistics               # counts per rule, no long error listings
ruff check . --output-format json       # machine-readable report
ruff check . --select I,F               # limit to specific rule families
```

## 3. Read the findings

Each finding is `CODE file:line:col: message`. The rules seen in this codebase are:

| Code | Name | What it flags | Fix approach |
|---|---|---|---|
| `I001` | unsorted-imports | Import block not sorted/grouped | autofix (`--fix`) |
| `F401` | unused-import | Imported but never used | autofix (`--fix`), or remove manually |
| `UP012` | unnecessary-encode-utf8 | `.encode("utf-8")` can be `.encode()` | autofix (`--fix`) |
| `RUF012` | mutable-class-default | Mutable class attribute (dict/list/set) | annotate with `typing.ClassVar` or move into `__init__` |
| `RUF013` | implicit-optional | `x: str = None` instead of `str \| None` | unsafe autofix (`--fix --unsafe-fixes`), review |
| `BLE001` | catch-exception-or-base-exception | `except Exception:` swallows everything | catch specific exceptions, or add a targeted `# noqa: BLE001` with a reason |
| `S110` | try-except-pass | Failed call silently ignored | log the exception, or add a targeted `# noqa: S110` with a reason |
| `SIM102` | collapsible-if | Nested `if`s that can be joined with `and` | manual refactor |
| `SIM117` | multiple-with-statements | Nested `with` statements | combine into one `with` |

## 4. Fix findings

Autofix in two passes so the risky changes stay visible in the diff:

```bash
ruff check --fix .                    # safe fixes only: imports, unused names, .encode
git diff                              # review what changed
ruff check --fix --unsafe-fixes .     # also rewrites implicit Optionals
git diff                              # review again - these can change typing behavior
```

The remaining findings (`BLE001`, `S110`, `RUF012`, `SIM102`, `SIM117`) need manual
edits. When a broad catch or silent failure is intentional, suppress it narrowly and
explain why, e.g. `except Exception:  # noqa: BLE001 - bridge must never crash the app`.
Never add a bare `# noqa` or disable a rule globally.

## 5. Definition of done

Before committing:

1. `ruff check .` exits 0.
2. Every suppression is rule-specific (`# noqa: CODE`) and has a reason.
3. The autofix diff has been reviewed - no exception handling was made stricter or
   looser by accident.
4. New files were included in the check (running `ruff check .`, not a single path,
   guarantees this).

The current tree has a pre-existing lint baseline (mostly missing docstrings,
magic numbers, `assert` in tests, and broad exception catches). Before a cleanup
pass, record a fresh baseline with `ruff check . --statistics` so you can tell
whether the count is going down.
