"""The local media store must never expose an unfinished copy."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from mp2_storage import LocalObjectStore, sha256_file


@pytest.mark.parametrize("existing", [True, False])
@pytest.mark.parametrize("fault", ["interrupted", "short", "different"])
def test_failed_copy_preserves_previous_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, existing: bool, fault: str
) -> None:
    source = tmp_path / "incoming"
    source.write_bytes(b"new media")
    target = tmp_path / "store" / "raw" / "take"
    target.parent.mkdir(parents=True)
    if existing:
        target.write_bytes(b"old media")

    def damaged_copy(src: Path, dest: Path) -> None:
        Path(dest).write_bytes(b"bad media" if fault == "different" else b"new")
        if fault == "interrupted":
            raise OSError("interrupted")

    monkeypatch.setattr("mp2_storage.object_store.shutil.copyfile", damaged_copy)
    with pytest.raises(OSError):
        LocalObjectStore(tmp_path / "store").put_file("raw", "take", source)
    assert list(target.parent.iterdir()) == ([target] if existing else [])
    if existing:
        assert target.read_bytes() == b"old media"


def test_concurrent_publication_uses_separate_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = LocalObjectStore(tmp_path / "store")
    barrier = Barrier(2)
    sources = [tmp_path / "a", tmp_path / "b"]
    for source in sources:
        source.write_bytes(source.name.encode() * 4096)

    def overlap(src: Path, dest: Path) -> None:
        dest.write_bytes(src.read_bytes())
        assert not store.exists("raw", "take")
        barrier.wait(timeout=5)

    monkeypatch.setattr("mp2_storage.object_store.shutil.copyfile", overlap)
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(store.put_file, "raw", "take", src) for src in sources]
        assert [job.result().sha256 for job in jobs] == [sha256_file(src) for src in sources]
    target = tmp_path / "store" / "raw" / "take"
    assert target.read_bytes() in [src.read_bytes() for src in sources]
    assert list(target.parent.iterdir()) == [target]


def test_identical_media_does_not_need_a_second_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = LocalObjectStore(tmp_path / "store")
    source = tmp_path / "a"
    source.write_bytes(b"media")
    first = store.put_file("raw", "take", source)
    monkeypatch.setattr("mp2_storage.object_store.shutil.copyfile", pytest.fail)
    assert store.put_file("raw", "take", source) == first


def test_transient_lock_retries_the_same_staged_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = LocalObjectStore(tmp_path / "store")
    source = tmp_path / "input"
    source.write_bytes(b"new")
    replace = Path.replace
    attempts = []

    def busy_once(src: Path, dest: Path) -> Path:
        attempts.append(src)
        if len(attempts) == 1:
            error = PermissionError("busy")
            error.winerror = 32
            raise error
        return replace(src, dest)

    monkeypatch.setattr(Path, "replace", busy_once)
    store.put_file("raw", "key", source)
    assert len(attempts) == 2 and attempts[0] == attempts[1]
    assert (tmp_path / "store/raw/key").read_bytes() == b"new"
