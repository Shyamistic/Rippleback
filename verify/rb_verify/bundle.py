"""Read and authenticate the file manifest of an export bundle."""

from __future__ import annotations

import hashlib
import json
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import JsonObject


class BundleError(ValueError):
    """The archive is unreadable or fails its own file manifest."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class Bundle:
    path: Path
    metadata: JsonObject
    files: dict[str, bytes]

    @property
    def bundle_id(self) -> str:
        value = self.metadata.get("bundle_id")
        return value if isinstance(value, str) else "unknown"

    @classmethod
    def load(cls, path: Path) -> Bundle:
        try:
            with zipfile.ZipFile(path) as archive:
                infos = archive.infolist()
                names = [info.filename for info in infos if not info.is_dir()]
                if len(names) != len(set(names)):
                    raise BundleError("E_FILE_DIGEST", "bundle contains duplicate file names")
                for name in names:
                    _validate_archive_path(name)
                if "bundle.json" not in names:
                    raise BundleError("E_BUNDLE_READ", "bundle.json is missing")
                raw_files = {name: archive.read(name) for name in names}
        except BundleError:
            raise
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            raise BundleError("E_BUNDLE_READ", f"cannot read bundle: {exc}") from exc

        try:
            metadata_value = json.loads(raw_files["bundle.json"].decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BundleError(
                "E_BUNDLE_READ", f"bundle.json is not valid UTF-8 JSON: {exc}"
            ) from exc
        if not isinstance(metadata_value, dict):
            raise BundleError("E_BUNDLE_READ", "bundle.json must be an object")

        manifest = metadata_value.get("files")
        if not isinstance(manifest, list):
            raise BundleError("E_BUNDLE_READ", "bundle.json files must be a list")
        expected: dict[str, JsonObject] = {}
        for entry in manifest:
            if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
                raise BundleError("E_BUNDLE_READ", "bundle.json contains an invalid file entry")
            name = entry["path"]
            _validate_archive_path(name)
            if name == "bundle.json" or name in expected:
                raise BundleError("E_BUNDLE_READ", f"invalid manifest path: {name}")
            expected[name] = entry

        actual_names = set(raw_files) - {"bundle.json"}
        if set(expected) != actual_names:
            missing = sorted(set(expected) - actual_names)
            extra = sorted(actual_names - set(expected))
            raise BundleError(
                "E_FILE_DIGEST",
                f"file manifest differs from archive (missing={missing}, extra={extra})",
            )
        for name, entry in expected.items():
            digest = hashlib.sha256(raw_files[name]).hexdigest()
            if entry.get("sha256") != digest:
                raise BundleError("E_FILE_DIGEST", f"digest mismatch for {name}")
            lines = entry.get("lines")
            if lines is not None:
                actual_lines = raw_files[name].count(b"\n")
                if raw_files[name] and not raw_files[name].endswith(b"\n"):
                    actual_lines += 1
                if lines != actual_lines:
                    raise BundleError(
                        "E_FILE_DIGEST",
                        f"line count mismatch for {name}: {lines} != {actual_lines}",
                    )
        files = {name: content for name, content in raw_files.items() if name != "bundle.json"}
        return cls(path=path, metadata=metadata_value, files=files)

    def require(self, name: str) -> bytes:
        try:
            return self.files[name]
        except KeyError as exc:
            raise BundleError("E_BUNDLE_READ", f"required file is missing: {name}") from exc

    def json(self, name: str) -> JsonObject:
        try:
            value: Any = json.loads(self.require(name).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BundleError("E_BUNDLE_READ", f"invalid JSON in {name}: {exc}") from exc
        if not isinstance(value, dict):
            raise BundleError("E_BUNDLE_READ", f"{name} must contain a JSON object")
        return value

    def json_lines(self, name: str) -> list[JsonObject]:
        try:
            text = self.require(name).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise BundleError("E_BUNDLE_READ", f"{name} is not UTF-8: {exc}") from exc
        result: list[JsonObject] = []
        for line_number, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                raise BundleError("E_BUNDLE_READ", f"blank line in {name}:{line_number}")
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                raise BundleError(
                    "E_BUNDLE_READ", f"invalid JSON in {name}:{line_number}: {exc}"
                ) from exc
            if not isinstance(value, dict):
                raise BundleError("E_BUNDLE_READ", f"non-object in {name}:{line_number}")
            result.append(value)
        return result


def _validate_archive_path(name: str) -> None:
    if not name or name.startswith("/") or "\\" in name:
        raise BundleError("E_BUNDLE_READ", f"unsafe archive path: {name!r}")
    parts = name.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise BundleError("E_BUNDLE_READ", f"unsafe archive path: {name!r}")
