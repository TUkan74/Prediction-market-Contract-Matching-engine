import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO

import pytest

from storage.archive import Archive, Object


def test_concurrent_publication(tmp_path):
    archive = Archive(tmp_path / "store")
    body = b"%PDF-1.7\x00\xff" * 150_000
    digest = hashlib.sha256(body).hexdigest()

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: archive.put(BytesIO(body)), range(8)))
    assert results == [Object(digest, len(body))] * 8
    path = archive.root / "sha256" / digest[:2] / digest
    assert path.read_bytes() == archive.read(digest) == body
    assert not list((archive.root / "staging").iterdir())


def test_no_overwrite_on_corruption(tmp_path):
    archive = Archive(tmp_path)
    obj = archive.put(BytesIO(b"first"))
    path = archive.path(obj.sha256)
    path.write_bytes(b"other")
    with pytest.raises(ValueError, match="Digest mismatch"):
        archive.put(BytesIO(b"first"), obj.sha256)
    with pytest.raises(ValueError, match="Digest mismatch"):
        archive.read(obj.sha256)
    assert path.read_bytes() == b"other"
    path.write_bytes(b"")
    with pytest.raises(ValueError, match="Length mismatch"):
        archive.verify(obj)


@pytest.mark.parametrize("digest", ["../outside", "A" * 64, "a" * 63, "a" * 64 + "\n"])
def test_digest_validation(tmp_path, digest):
    with pytest.raises(ValueError):
        Archive(tmp_path).path(digest)


def test_interrupted_write(tmp_path, monkeypatch):
    def fail_link(*args):
        raise OSError("interrupted")

    archive = Archive(tmp_path)
    with pytest.raises(ValueError, match="Digest mismatch"):
        archive.put(BytesIO(b"edited"), "0" * 64)
    monkeypatch.setattr(os, "link", fail_link)
    with pytest.raises(OSError, match="interrupted"):
        archive.put(BytesIO(b"complete"))
    assert not any(path.is_file() for path in tmp_path.rglob("*"))


def test_rejects_non_regular_objects(tmp_path):
    archive = Archive(tmp_path)
    digest = "0" * 64
    archive.path(digest).mkdir(parents=True)
    with pytest.raises(ValueError, match="regular file"):
        archive.read(digest)
