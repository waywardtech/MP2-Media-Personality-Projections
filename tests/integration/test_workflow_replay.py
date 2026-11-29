"""Read-only replay of a retained workflow; no activities or media are executed."""

import os

import pytest
from temporalio.client import Client
from temporalio.worker import Replayer

from mp2_orchestrator.workflow import AnalyzeMediaWorkflow


@pytest.mark.skipif(
    not os.getenv("MP2_REPLAY_WORKFLOW_ID"), reason="no history selected for replay")
@pytest.mark.asyncio
async def test_existing_workflow_replays():
    client = await Client.connect(os.getenv("MP2_TEMPORAL_ADDRESS", "temporal:7233"))
    history = await client.get_workflow_handle(
        os.environ["MP2_REPLAY_WORKFLOW_ID"]).fetch_history()
    await Replayer(workflows=[AnalyzeMediaWorkflow]).replay_workflow(history)
