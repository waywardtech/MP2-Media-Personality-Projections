import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

from mp2_orchestrator import activities


def test_legacy_partial_wav_is_rebuilt_instead_of_reused(tmp_path, monkeypatch):
    source = tmp_path / "source.mov"
    target = tmp_path / "normalized-audio.wav"
    target.write_bytes(b"legacy partial WAV")
    state = {"analysis_run_id": str(uuid.uuid4()), "source_asset_id": str(uuid.uuid4()),
             "has_audio": True}
    asset = SimpleNamespace(object_key="source.mov", sha256="0" * 64)
    store = Mock()
    store.put_file.return_value = SimpleNamespace(size_bytes=123, sha256="1" * 64)

    @contextmanager
    def scope():
        yield Mock()

    normalize = Mock()
    monkeypatch.setattr(activities, "session_scope", scope)
    monkeypatch.setattr(activities, "_load_asset", lambda *args: asset)
    monkeypatch.setattr(activities, "object_store", lambda: store)
    monkeypatch.setattr(activities, "_source_path", lambda *args: source)
    monkeypatch.setattr(activities, "materialize", lambda *args: source)
    monkeypatch.setattr(activities, "_normalized_path", lambda *args: target)
    monkeypatch.setattr(activities, "normalize_audio", normalize)
    monkeypatch.setattr(activities, "upsert_measurement", Mock())
    result = activities.normalize_asset(state)
    normalize.assert_called_once_with(source, target, activities.FFMPEG_NORMALIZE_AUDIO)
    assert result["normalized_key"].endswith("/normalized-audio.wav")
