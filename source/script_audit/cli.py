# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
# ruff: noqa: T201, PLR0913, PLR0917 - CLI entry point with many params
"""CLI entry point for the audit script."""
import argparse
import json
import logging
import sys
lazy from pathlib import Path

from source.script_audit.cache import (
    compute_repo_hash,
    default_cache_path,
    load_cache,
    save_cache,
)
from source.script_audit.checks import (
    check_anti_cheese,
    check_bandit,
    check_basedpyright,
    check_mypy,
    check_pytest_cov,
    check_radon,
    check_repo_invariants,
    check_ruff,
)
lazy from source.script_audit.types import CheckResult

logger = logging.getLogger(__name__)


class AuditConfig:
    """Configuration for the audit run."""

    def __init__(
        self,
        repo: Path,
        min_cov: float,
        max_file_noqa: int,
        max_inline_noqa: int,
        max_any: int,
        cache_path: Path | None,
        *,
        no_cache: bool,
    ) -> None:
        """Initialize audit configuration."""
        self.repo = repo
        self.min_cov = min_cov
        self.max_file_noqa = max_file_noqa
        self.max_inline_noqa = max_inline_noqa
        self.max_any = max_any
        self.cache_path = cache_path
        self.no_cache = no_cache


def run_audit(config: AuditConfig) -> list[CheckResult]:
    """Execute all audit checks and return results."""
    config_salt: dict[str, object] = {
        "py": sys.version.split()[0],
        "min_cov": config.min_cov,
        "max_file_noqa": config.max_file_noqa,
        "max_inline_noqa": config.max_inline_noqa,
        "max_any": config.max_any,
    }
    repo_hash = compute_repo_hash(config.repo, config_salt)
    cache_file = config.cache_path or default_cache_path(config.repo)

    results: list[CheckResult] | None = None
    if not config.no_cache:
        results = load_cache(cache_file, repo_hash)

    if results is not None:
        logger.info(
            "Auditing %s with Python %s [CACHE HIT blake2b=%s]",
            config.repo,
            sys.version.split()[0],
            repo_hash[:12],
        )
    else:
        logger.info(
            "Auditing %s with Python %s [FRESH blake2b=%s]",
            config.repo,
            sys.version.split()[0],
            repo_hash[:12],
        )
        results = [
            check_anti_cheese(
                config.repo,
                config.max_file_noqa,
                config.max_inline_noqa,
                config.max_any,
            ),
            check_repo_invariants(config.repo),
            check_ruff(config.repo, isolated=False),
            check_ruff(config.repo, isolated=True),
            check_mypy(config.repo, ultra_strict=False),
            check_mypy(config.repo, ultra_strict=True),
            check_basedpyright(config.repo),
            check_bandit(config.repo),
            check_radon(config.repo),
            check_pytest_cov(config.repo, config.min_cov),
        ]
        if not config.no_cache:
            save_cache(cache_file, repo_hash, results)

    return results


def print_results(results: list[CheckResult]) -> int:
    """Print audit results and return exit code."""
    width = max(len(r.name) for r in results) + 2
    for r in results:
        print(f"[{r.status:4s}] {r.name:<{width}} {r.summary}")
        for line in r.details:
            print(f"       - {line}")

    passed = sum(1 for r in results if r.status == "PASS")
    failed = sum(1 for r in results if r.status == "FAIL")
    skipped = sum(1 for r in results if r.status == "SKIP")
    print(
        f"\nSummary: {passed} PASS, {failed} FAIL, "
        f"{skipped} SKIP (total {len(results)})",
    )
    return 1 if failed > 0 else 0


def main() -> int:
    """Run the audit script."""
    parser = argparse.ArgumentParser(
        description=(
            "Strict audit & anti-cheese checker for PNMnasa/ForFuture."
        ),
    )
    parser.add_argument(
        "--repo", type=Path, default=Path(), help="Path to repo root (default: cwd)",
    )
    parser.add_argument(
        "--min-cov",
        type=float,
        default=70.0,
        help="Minimum branch coverage percent (default: 70)",
    )
    parser.add_argument(
        "--max-file-noqa",
        type=int,
        default=0,
        help="Max allowed file-level `# ruff: noqa` (default: 0)",
    )
    parser.add_argument(
        "--max-inline-noqa",
        type=int,
        default=20,
        help="Max allowed inline `# noqa` (default: 20)",
    )
    parser.add_argument(
        "--max-any",
        type=int,
        default=20,
        help="Max allowed `Any` occurrences (default: 20)",
    )
    parser.add_argument(
        "--cache-file",
        type=Path,
        default=None,
        help="Custom hash cache file path (default: OS temp dir)",
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Ignore hash cache and force a fresh run",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Optional path to save JSON report",
    )
    args = parser.parse_args()

    repo = args.repo.resolve()
    if not (repo / "pyproject.toml").is_file():
        print(f"[ERROR] pyproject.toml not found in {repo}", file=sys.stderr)
        return 2

    config = AuditConfig(
        repo=repo,
        min_cov=args.min_cov,
        max_file_noqa=args.max_file_noqa,
        max_inline_noqa=args.max_inline_noqa,
        max_any=args.max_any,
        cache_path=args.cache_file,
        no_cache=args.no_cache,
    )

    results = run_audit(config)

    exit_code = print_results(results)

    if args.json_out is not None:
        config_salt: dict[str, object] = {
            "py": sys.version.split()[0],
            "min_cov": args.min_cov,
            "max_file_noqa": args.max_file_noqa,
            "max_inline_noqa": args.max_inline_noqa,
            "max_any": args.max_any,
        }
        repo_hash = compute_repo_hash(repo, config_salt)
        args.json_out.write_text(
            json.dumps(
                {
                    "hash": repo_hash,
                    "results": [
                        {
                            "name": r.name,
                            "status": r.status,
                            "summary": r.summary,
                            "details": r.details,
                        }
                        for r in results
                    ],
                },
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        print(f"JSON report written to {args.json_out}")

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
