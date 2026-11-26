"""Shared, checksum-first fetch logic for the external corpora."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn
from urllib.request import Request, urlopen

REPO_ROOT = Path(__file__).resolve().parents[3]
REGISTRY_PATH = Path(__file__).with_name("sources.json")
RAW_ROOT = REPO_ROOT / "data" / "raw"
_CHUNK_SIZE = 1024 * 1024


class FetchError(RuntimeError):
    """Raised when a source cannot be downloaded or verified."""


@dataclass(frozen=True)
class FetchResult:
    """One verified artifact."""

    source_id: str
    path: Path
    size_bytes: int
    sha256: str
    reused: bool


def _die(message: str) -> NoReturn:
    raise FetchError(message)


def _load_registry() -> dict[str, dict[str, object]]:
    value = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        _die("sources.json must contain an object")
    registry: dict[str, dict[str, object]] = {}
    for source_id, source in value.items():
        if not isinstance(source_id, str) or not isinstance(source, dict):
            _die("sources.json has an invalid source entry")
        registry[source_id] = source
    return registry


def _string(mapping: dict[str, object], key: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str):
        _die(f"sources.json field {key!r} must be a string")
    return value


def _artifacts(source: dict[str, object]) -> list[dict[str, str]]:
    raw = source.get("artifacts")
    if not isinstance(raw, list) or not raw:
        _die("every source needs at least one artifact")
    result: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            _die("artifact entries must be objects")
        result.append({key: _string(item, key) for key in ("path", "url", "sha256")})
    return result


def sha256_file(path: Path) -> str:
    """Return the SHA-256 digest of a file without loading it all at once."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _download(url: str, destination: Path) -> None:
    request = Request(url, headers={"User-Agent": "rippleback-d01-corpus-fetch/1"})
    try:
        with urlopen(request, timeout=120) as response, destination.open("wb") as output:
            shutil.copyfileobj(response, output, length=_CHUNK_SIZE)
    except OSError as exc:
        destination.unlink(missing_ok=True)
        raise FetchError(f"download failed for {url}: {exc}") from exc


def _update_checksum(source_id: str, artifact_path: str, digest: str) -> None:
    registry = _load_registry()
    source = registry[source_id]
    raw_artifacts = source.get("artifacts")
    if not isinstance(raw_artifacts, list):
        _die(f"source {source_id!r} has no artifact list")
    for artifact in raw_artifacts:
        if isinstance(artifact, dict) and artifact.get("path") == artifact_path:
            artifact["sha256"] = digest
            break
    else:
        _die(f"artifact {artifact_path!r} disappeared from registry")
    REGISTRY_PATH.write_text(json.dumps(registry, indent=2) + "\n", encoding="utf-8")


def fetch_source(
    source_id: str, *, force: bool = False, update_checksum: bool = False
) -> list[FetchResult]:
    """Fetch and verify all artifacts for one registered source."""
    registry = _load_registry()
    if source_id not in registry:
        _die(f"unknown source {source_id!r}")
    source = registry[source_id]
    source_dir = RAW_ROOT / source_id
    results: list[FetchResult] = []

    for artifact in _artifacts(source):
        expected = artifact["sha256"].lower()
        if not expected and not update_checksum:
            _die(f"{source_id}/{artifact['path']} has no pinned SHA-256")
        destination = source_dir / Path(artifact["path"])
        destination.parent.mkdir(parents=True, exist_ok=True)
        reused = destination.exists() and not force
        if reused:
            actual = sha256_file(destination)
        else:
            partial = destination.with_name(destination.name + ".part")
            partial.unlink(missing_ok=True)
            _download(artifact["url"], partial)
            actual = sha256_file(partial)
            if expected and actual != expected:
                partial.unlink(missing_ok=True)
                _die(
                    f"checksum mismatch for {source_id}/{artifact['path']}: "
                    f"expected {expected}, got {actual}"
                )
            partial.replace(destination)
        if expected and actual != expected:
            _die(
                f"checksum mismatch for existing {source_id}/{artifact['path']}: "
                f"expected {expected}, got {actual}; use --force to re-download"
            )
        if update_checksum:
            _update_checksum(source_id, artifact["path"], actual)
        result = FetchResult(source_id, destination, destination.stat().st_size, actual, reused)
        results.append(result)
        state = "reused" if reused else "downloaded"
        print(f"{source_id}: {state} {artifact['path']} ({result.size_bytes} bytes)")
        print(f"{source_id}: SHA-256 verified {result.sha256}")
    return results


def cli(source_id: str) -> int:
    """Run a fetcher command-line entry point."""
    parser = argparse.ArgumentParser(description=f"Fetch pinned {source_id} source")
    parser.add_argument("--force", action="store_true", help="redownload an existing artifact")
    parser.add_argument(
        "--update-checksum",
        action="store_true",
        help="record the downloaded digest in sources.json (maintenance only)",
    )
    args = parser.parse_args()
    try:
        fetch_source(source_id, force=args.force, update_checksum=args.update_checksum)
    except FetchError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0
