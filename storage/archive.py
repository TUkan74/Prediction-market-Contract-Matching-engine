"""Immutable decoded response bodies. This module needs only the standard library."""

import hashlib
import os
import re
import stat
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import BinaryIO


def validate_digest(digest: str) -> str:
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("Invalid SHA-256 digest")
    return digest


def _sync(directory: Path) -> None:
    if os.name == "posix":
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _directory(path: Path) -> None:
    if path.is_symlink():
        raise ValueError(f"Unexpected symlink at {path}")
    if not path.exists():
        _directory(path.parent)
        path.mkdir(exist_ok=True)
        _sync(path.parent)


def open_regular(path: Path) -> BinaryIO:
    """Reject links, directories and special files such as blocking pipes."""
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f"Expected a regular file at {path}")
    return path.open("rb")


def _verify(path: Path, digest: str, length: int) -> None:
    with open_regular(path) as file:
        if os.fstat(file.fileno()).st_size != length:
            raise ValueError(f"Length mismatch for {digest}")
        if hashlib.file_digest(file, "sha256").hexdigest() != digest:
            raise ValueError(f"Digest mismatch for {digest}")


@dataclass(frozen=True)
class Object:
    sha256: str
    byte_length: int


@dataclass(frozen=True)
class Archive:
    root: Path

    def path(self, digest: str) -> Path:
        validate_digest(digest)
        base = self.root / "sha256"
        shard = base / digest[:2]
        path = shard / digest
        if base.is_symlink() or shard.is_symlink() or path.is_symlink():
            raise ValueError(f"Unexpected symlink for {digest}")
        return path

    def put(self, source: BinaryIO, expected: str | None = None) -> Object:
        return _publish(source, self.root / "staging", expected, self)

    def verify(self, obj: Object) -> None:
        _verify(self.path(obj.sha256), obj.sha256, obj.byte_length)

    def read(self, digest: str, length: int | None = None) -> bytes:
        path = self.path(digest)
        with open_regular(path) as file:
            if length is not None and os.fstat(file.fileno()).st_size != length:
                raise ValueError(f"Length mismatch for {digest}")
            body = file.read()
        if hashlib.sha256(body).hexdigest() != digest:
            raise ValueError(f"Digest mismatch for {digest}")
        return body


def save_capture(directory: Path, body: bytearray, digest: str) -> None:
    """Use the same publication protocol with Phase 1's flat filenames."""
    _publish(BytesIO(body), directory, digest, None)


def _publish(
    source: BinaryIO, staging: Path, expected: str | None, archive: Archive | None
) -> Object:
    if expected is not None:
        validate_digest(expected)
    _directory(staging)
    hasher = hashlib.sha256()
    with TemporaryDirectory(dir=staging) as directory:
        temporary = Path(directory) / "body"
        with temporary.open("xb") as file:
            while chunk := source.read(1024 * 1024):
                hasher.update(chunk)
                file.write(chunk)
            digest = hasher.hexdigest()
            if expected is not None and digest != expected:
                raise ValueError(f"Digest mismatch for {expected}")
            length = file.tell()
            file.flush()
            os.fsync(file.fileno())

        _verify(temporary, digest, length)
        destination = archive.path(digest) if archive else staging / digest
        _directory(destination.parent)
        try:
            # A hard link creates a complete file exclusively, even across processes.
            os.link(temporary, destination)
        except FileExistsError:
            _verify(destination, digest, length)
        _sync(destination.parent)
        return Object(digest, length)
