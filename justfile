# Common developer tasks for AI Coding ASMR Studio.
# Install just: https://github.com/casey/just

set windows-shell := ["powershell.exe", "-NoLogo", "-Command"]

# List available recipes
default:
    @just --list

# Sync dev environment with uv
sync:
    uv sync --group dev

# Run ruff lint check
lint:
    ruff check .

# Auto-fix ruff lint findings and format
format:
    ruff check --fix .
    ruff format .

# Run strict mypy type check
typecheck:
    mypy --strict dova/ scripts/ tests/

# Run unit tests with branch coverage
test:
    pytest -q

# Run fast unit tests without coverage reporting
test-fast:
    pytest -q --no-cov

# Run the full repository audit script
audit:
    python scripts/clean_check.py

# Run all CI-equivalent checks locally
check: lint typecheck test
    python -m compileall -q dova/ scripts/
