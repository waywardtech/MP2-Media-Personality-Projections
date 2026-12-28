"""Materializing the same object from two attempts at once.

A retry of one analysis run overlapped the start of another over the same 18 GB master.
Both resolved to the same content-addressed cache path, both wrote the same shared
`.partial` file, and their writes interleaved into a file of exactly the right length and
entirely the wrong bytes. The only reason it was caught is that the transfer is hash
checked; without that the pipeline would have measured corrupt video and reported numbers.

These tests pin the two properties that make the cache safe under concurrency: the scratch
file is private to each writer, and nothing is published to the cache path until its
contents have been verified.
"""

from __future__ import annotations

import hashlib
import io
import threading
from pathlib import Path

import pytest

from mp2_orchestrator.runtime import materialize

PAYLOAD = bytes(range(256)) * 4096          # 1 MiB of non-uniform bytes
DIGEST = hashlib.sha256(PAYLOAD).hexdigest()


class SlowStore:
    """Serves the payload in small chunks, yielding between them.

    The yield is what makes the race reproducible: without it a writer usually finishes
    inside one scheduler slice and the interleaving never happens.
    """

    def __init__(self, payload: bytes = PAYLOAD, chunk: int = 4096):
        self.payload = payload
        self.chunk = chunk
        self.opens = 0

    def open(self, bucket: str, key: str):
        self.opens += 1
        return _YieldingReader(self.payload, self.chunk)

    def put_file(self, bucket, key, source): raise NotImplementedError
    def exists(self, bucket, key): return True


class _YieldingReader(io.RawIOBase):
    def __init__(self, payload: bytes, chunk: int):
        self._payload = payload
        self._chunk = chunk
        self._pos = 0

    def readable(self) -> bool:
        return True

    def read(self, size: int = -1) -> bytes:  # type: ignore[override]
        if self._pos >= len(self._payload):
            return b""
        end = min(self._pos + self._chunk, len(self._payload))
        out = self._payload[self._pos:end]
        self._pos = end
        threading.Event().wait(0.001)
        return out

    def __enter__(self): return self
    def __exit__(self, *exc): return False


class CorruptingStore(SlowStore):
    """Returns bytes that do not match the advertised hash."""

    def open(self, bucket: str, key: str):
        return _YieldingReader(b"\x00" * len(self.payload), self.chunk)


def test_concurrent_writers_produce_an_intact_file(tmp_path: Path) -> None:
    """The original failure: same length, wrong bytes. Rename is atomic; writing is not."""
    store = SlowStore()
    target = tmp_path / "cache" / f"{DIGEST}.bin"
    errors: list[BaseException] = []

    def run() -> None:
        try:
            materialize(store, "bucket", "key", target, DIGEST)
        except BaseException as exc:  # noqa: BLE001 - surfaced by the assertion below
            errors.append(exc)

    threads = [threading.Thread(target=run) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == [], f"concurrent materialize raised: {errors!r}"
    assert target.read_bytes() == PAYLOAD
    assert hashlib.sha256(target.read_bytes()).hexdigest() == DIGEST


def test_no_scratch_files_survive(tmp_path: Path) -> None:
    store = SlowStore()
    target = tmp_path / "cache" / f"{DIGEST}.bin"

    threads = [threading.Thread(
        target=materialize, args=(store, "bucket", "key", target, DIGEST)) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    leftovers = [p.name for p in target.parent.iterdir() if ".partial" in p.name]
    assert leftovers == [], f"scratch files left behind: {leftovers}"


def test_a_bad_transfer_never_becomes_the_cached_copy(tmp_path: Path) -> None:
    """Publishing first and verifying after left a corrupt file the next attempt trusted."""
    store = CorruptingStore()
    target = tmp_path / "cache" / f"{DIGEST}.bin"

    with pytest.raises(ValueError, match="hash mismatch"):
        materialize(store, "bucket", "key", target, DIGEST)

    assert not target.exists(), "a failed transfer must not leave a cached file"
    assert list(target.parent.iterdir()) == []


def test_a_verified_cache_hit_is_not_downloaded_again(tmp_path: Path) -> None:
    store = SlowStore()
    target = tmp_path / "cache" / f"{DIGEST}.bin"

    materialize(store, "bucket", "key", target, DIGEST)
    materialize(store, "bucket", "key", target, DIGEST)

    assert store.opens == 1


def test_a_cached_file_with_the_wrong_contents_is_refetched(tmp_path: Path) -> None:
    """Size alone is not identity - the corrupt copy was exactly the right length."""
    store = SlowStore()
    target = tmp_path / "cache" / f"{DIGEST}.bin"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"\xff" * len(PAYLOAD))

    materialize(store, "bucket", "key", target, DIGEST)

    assert store.opens == 1
    assert target.read_bytes() == PAYLOAD

@pytest.mark.parametrize(
    ("matches", "expected"), [(True, DIGEST), (False, DIGEST), (True, None)]
)
def test_locked_destination_requires_verified_winner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, matches: bool, expected: str | None
) -> None:
    target = tmp_path / "cache" / "take.bin"
    store = SlowStore(chunk=len(PAYLOAD))

    def competing_writer(src: Path, dest: Path) -> None:
        # Another Windows reader can hold the winner open without delete sharing.
        dest.write_bytes(PAYLOAD if matches else bytes(len(PAYLOAD)))
        raise PermissionError("destination in use")

    monkeypatch.setattr(Path, "replace", competing_writer)
    if matches and expected is not None:
        assert materialize(store, "bucket", "key", target, expected) == target
    else:
        with pytest.raises(PermissionError, match="destination in use"):
            materialize(store, "bucket", "key", target, expected)
    assert list(target.parent.iterdir()) == [target]
