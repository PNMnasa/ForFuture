# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
"""Cache management for the audit script."""
import hashlib
import json
import tempfile
lazy from pathlib import Path

from source.script_audit.discovery import iter_watched_files
from source.script_audit.types import CheckResult

_CACHE_VERSION = 1


def compute_repo_hash(repo: Path, config_salt: dict[str, object]) -> str:
    """Compute a read-only BLAKE2b content hash of watched files + check thresholds."""
    h = hashlib.blake2b(digest_size=16)
    h.update(json.dumps(config_salt, sort_keys=True).encode())
    for path in iter_watched_files(repo):
        rel = path.relative_to(repo).as_posix().encode()
        h.update(b"\0FILE\0" + rel + b"\0")
        with path.open("rb") as fp:
            while chunk := fp.read(65536):
                h.update(chunk)
    return h.hexdigest()


def default_cache_path(repo: Path) -> Path:
    """Get the default cache file path for the repo."""
    repo_id = hashlib.blake2b(str(repo).encode(), digest_size=8).hexdigest()
    return Path(tempfile.gettempdir()) / f"forfuture_audit_cache_{repo_id}.json"


def load_cache(cache_path: Path, expected_hash: str) -> list[CheckResult] | None:
    """Load cached results if hash matches."""
    if not cache_path.is_file():
        return None
    try:
        payload: dict[str, object] = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    version = payload.get("version")
    if version != _CACHE_VERSION:
        return None
    if payload.get("hash") != expected_hash:
        return None
    results_raw = payload.get("results", [])
    if not isinstance(results_raw, list):
        results_raw = []
    results_list: list[object] = results_raw
    try:
        results: list[CheckResult] = []
        for idx in range(len(results_list)):
            item_obj: object = results_list[idx]
            if not isinstance(item_obj, dict):
                continue
            item_dict: dict[str, object] = item_obj
            details_obj = item_dict.get("details")
            details: list[str] = []
            if isinstance(details_obj, list):
                details = [str(d) for d in details_obj]
            results.append(
                CheckResult(
                    name=str(item_dict.get("name", "")),
                    status=str(item_dict.get("status", "")),
                    summary=str(item_dict.get("summary", "")),
                    details=tuple(details),
                ),
            )
        return results  # noqa: TRY300 - return in try is intentional for this pattern
    except (TypeError, KeyError):
        return None


def save_cache(cache_path: Path, repo_hash: str, results: list[CheckResult]) -> None:
    """Save results to cache file."""
    payload = {
        "version": _CACHE_VERSION,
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
    }
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8",
    )
