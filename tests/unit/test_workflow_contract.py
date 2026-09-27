from unittest.mock import AsyncMock

import pytest

from mp2_orchestrator import workflow as module


@pytest.mark.asyncio
async def test_deployed_activity_order_is_preserved_and_m4_is_terminal(monkeypatch):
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
