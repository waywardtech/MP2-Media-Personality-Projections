import asyncio
from unittest.mock import AsyncMock

import pytest

from mp2_orchestrator import workflow as module


@pytest.mark.asyncio
async def test_deployed_activity_order_is_preserved_and_m4_is_terminal(monkeypatch):
    monkeypatch.setattr(module.workflow, "patched", lambda _: False)
    calls = []

    async def execute(name, state, **kwargs):
        assert kwargs["heartbeat_timeout"].total_seconds() == 60
        calls.append(name)
        return {**state, "publication_status": "superseded"}

    monkeypatch.setattr(module.workflow, "execute_activity", AsyncMock(side_effect=execute))
    result = await module.AnalyzeMediaWorkflow().run(
        module.AnalyzeMediaInput("run", "asset", 1))
    assert calls == [
        "ValidateSource", "ProbeAndHash", "NormalizeAsset", "BuildAnalysisMezzanine",
        "SegmentShots", "ExtractVisual", "ExtractAudio", "Transcribe", "BuildScenePackets",
        "InterpretSemantics", "AssembleEvidence",
    ]
    assert result["status"] == "superseded"

@pytest.mark.asyncio
@pytest.mark.parametrize("fail", [False, True])
async def test_independent_readers_overlap_and_join_before_next_stage(monkeypatch, fail):
    monkeypatch.setattr(module.workflow, "patched", lambda _: True)
    audio_started = asyncio.Event()
    finished = []
    calls = []

    async def execute(name, state, **kwargs):
        calls.append(name)
        if name == "ExtractVisual":
            await asyncio.wait_for(audio_started.wait(), timeout=2)
            if fail:
                raise RuntimeError("visual failed")
        if name == "ExtractAudio":
            audio_started.set()
            await asyncio.sleep(0)
            finished.append(name)
        if name == "MarkRunFailed":
            assert finished == ["ExtractAudio"]
        if name in ("ExtractVisual", "ExtractAudio"):
            key = "visual_segments" if name == "ExtractVisual" else "audio_segments"
            return {**state, key: 4, "warnings": ["common", name],
                    "completed": [name], "activity_timings_ms": {name: 3}}
        if name == "Transcribe":
            assert state["visual_segments"] == state["audio_segments"] == 4
            assert state["completed"] == ["ExtractVisual", "ExtractAudio"]
            assert state["warnings"] == ["common", "ExtractVisual", "ExtractAudio"]
            assert state["activity_timings_ms"] == {"ExtractVisual": 3, "ExtractAudio": 3}
        return state

    monkeypatch.setattr(module.workflow, "execute_activity", execute)
    run = module.AnalyzeMediaWorkflow().run(module.AnalyzeMediaInput("run", "asset", 1))
    if fail:
        with pytest.raises(RuntimeError, match="visual failed"):
            await run
        assert calls[-1] == "MarkRunFailed"
        assert "Transcribe" not in calls
    else:
        assert (await run)["status"] == "evidence_ready"
        assert calls.count("Transcribe") == 1
        assert calls[-1] == "AssembleEvidence"
